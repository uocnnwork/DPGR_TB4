"""Local run lifecycle and five-host log collection; SSH is management only."""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import time

from .config import Settings, ID_RE
from .telemetry import hash_file


def paths(args):
    return (args.robots_config, args.arena_config, args.runtime_config)


def settings(args):
    return Settings.read(args.robot_id, args.run_id, *paths(args))


def local_preflight(s):
    issues = []
    if s.robot.get('hostname') != socket.gethostname():
        issues.append('hostname_does_not_match_manifest')
    if not s.robot.get('serial'):
        issues.append('serial_unverified')
    else:
        try:
            observed_serial = Path('/proc/device-tree/serial-number').read_text().strip('\x00').strip()
            if observed_serial != s.robot['serial']:
                issues.append('serial_does_not_match_manifest')
        except OSError:
            issues.append('serial_unavailable')
    if (s.runtime['job']['enabled'] and
            s.runtime['job'].get('payload_mode', 'camera') == 'camera' and
            (not s.robot.get('camera_topic') or not s.robot.get('camera_type'))):
        issues.append('camera_topic_or_type_unverified')
    if s.runtime['features']['mobility'] and not s.robot.get('pose_topic'):
        issues.append('pose_topic_unverified')
    if s.runtime['transport']['enabled']:
        from .transport import interface_has_address
        t = s.runtime['transport']
        if (t['bind_interface'] != 'auto' and t['bind_address'] != 'auto' and
                not interface_has_address(t['bind_interface'], t['bind_address'])):
            issues.append('wfd_address_not_on_interface')
    if s.runtime['radio']['enabled']:
        radio = s.runtime['radio']
        # Private mode creates its own control socket only after the agent
        # takes ownership of wlan0. The shared socket is not a prerequisite.
        if (radio['mode'] != 'private' and
                not (Path(radio['control_directory']) / radio['p2p_device']).exists()):
            issues.append('supplicant_control_socket_absent')
        audit_path = s.runtime.get('safety', {}).get('restore_audit_path')
        try:
            audit = json.loads(Path(audit_path).expanduser().read_text()) if audit_path else {}
            if (audit.get('passed') is not True or
                    audit.get('watchdog_verified') is not True or
                    audit.get('robot_id') != s.robot_id):
                issues.append('verified_local_restore_audit_required')
        except (OSError, ValueError):
            issues.append('verified_local_restore_audit_required')
    if (s.runtime['features']['mobility'] and
            s.runtime.get('safety', {}).get('motion_verified') is not True):
        issues.append('on_site_motion_safety_audit_required')
    return {'ready': not issues, 'issues': issues,
            'robot_id': s.robot_id, 'run_id': s.run_id}


def pid_path(run_id, robot_id):
    return Path('/tmp') / f'dpgr-{run_id}-{robot_id}.pid'


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def start(args):
    s = settings(args)
    check = local_preflight(s)
    if not check['ready']:
        raise RuntimeError('preflight failed: ' + ', '.join(check['issues']))
    pid_file = pid_path(s.run_id, s.robot_id)
    if pid_file.exists() and alive(int(pid_file.read_text())):
        raise RuntimeError('agent already running')
    # Keep stdout separate from the append-only research log.
    console = Path(s.runtime['log_root']).expanduser() / s.run_id / f'{s.robot_id}.console.log'
    console.parent.mkdir(parents=True, exist_ok=True)
    if console.exists():
        raise FileExistsError('run ID already used; choose a new run ID')
    command = ['ros2', 'launch', 'dpgr_tb4', 'dpgr.launch.py',
               f'robot_id:={s.robot_id}', f'run_id:={s.run_id}',
               f'robots_config:={Path(args.robots_config).resolve()}',
               f'arena_config:={Path(args.arena_config).resolve()}',
               f'runtime_config:={Path(args.runtime_config).resolve()}']
    with console.open('x') as output:
        child = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT,
                                 start_new_session=True)
    pid_file.write_text(str(child.pid) + '\n')
    return {'pid': child.pid, 'console': str(console), 'run_id': s.run_id,
            'robot_id': s.robot_id}


def stop(run_id, robot_id):
    p = pid_path(run_id, robot_id)
    if not p.exists():
        return {'stopped': False, 'reason': 'no_pidfile'}
    pid = int(p.read_text())
    if alive(pid):
        try:
            cmdline = Path(f'/proc/{pid}/cmdline').read_bytes().replace(b'\0', b' ')
            group = os.getpgid(pid)
        except (OSError, ProcessLookupError):
            return {'stopped': False, 'reason': 'pid_state_changed', 'pid': pid}
        if (group != pid or b'dpgr.launch.py' not in cmdline or
                run_id.encode() not in cmdline or robot_id.encode() not in cmdline):
            return {'stopped': False, 'reason': 'pid_ownership_mismatch', 'pid': pid}
        os.killpg(pid, signal.SIGTERM)
        for _ in range(100):
            if not alive(pid):
                break
            time.sleep(.1)
        if alive(pid):
            return {'stopped': False, 'reason': 'shutdown_unconfirmed', 'pid': pid}
    p.unlink(missing_ok=True)
    return {'stopped': True, 'pid': pid,
            'note': 'agent cancellation is logged; radio restore is separately audited'}


REMOTE_HASH_SCRIPT = '''import hashlib,json,pathlib,sys
p=pathlib.Path.home()/"DPGR_TB4"/"logs"/sys.argv[1]/sys.argv[2]
if not p.is_dir(): raise SystemExit(2)
print(json.dumps({str(f.relative_to(p)):hashlib.sha256(f.read_bytes()).hexdigest()
                  for f in p.rglob("*") if f.is_file()},sort_keys=True))'''


def _transfer(argv, password, timeout):
    if password is None:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    # Password stays in memory, never in a command-line argument or run log.
    import pexpect
    child = pexpect.spawn(argv[0], argv[1:], encoding='utf-8', timeout=timeout)
    child.setecho(False)
    chunks = []
    prompts = 0
    try:
        while True:
            match = child.expect([r'(?i)password:', pexpect.EOF, pexpect.TIMEOUT])
            chunks.append(child.before)
            if match == 0:
                prompts += 1
                if prompts > 2:
                    child.close(force=True)
                    return subprocess.CompletedProcess(argv, 1, '', 'authentication failed')
                child.sendline(password)
            elif match == 1:
                break
            else:
                child.close(force=True)
                raise subprocess.TimeoutExpired(argv, timeout)
        child.close()
        return subprocess.CompletedProcess(argv, child.exitstatus if child.exitstatus is not None else 1,
                                           ''.join(chunks), '')
    finally:
        if child.isalive():
            child.close(force=True)


def collect(s, destination, password=None):
    destination = Path(destination).expanduser().resolve() / s.run_id
    destination.mkdir(parents=True, exist_ok=True)
    result = {'run_id': s.run_id, 'robots': {}, 'complete': True}
    for robot in s.robots:
        rid = robot['robot_id']
        # Factory TB4 images may all report the same hostname. Use the verified
        # management IP for collection; hostname remains a local identity check.
        host, user = robot.get('management_ip'), robot.get('ssh_user')
        if not host or not user or not re.fullmatch(r'[A-Za-z0-9_.:-]+', host + user):
            result['robots'][rid] = {'verified': False, 'reason': 'ssh_identity_missing'}
            result['complete'] = False
            continue
        target = f'{user}@{host}'
        remote = f'~/DPGR_TB4/logs/{s.run_id}/{rid}/'
        local = destination / rid
        local.mkdir(exist_ok=True)
        ssh_options = ('-o StrictHostKeyChecking=accept-new '
                       '-o UserKnownHostsFile=' +
                       shlex.quote(str(Path(__file__).resolve().parents[1] / 'known_hosts')) +
                       ' -o ConnectTimeout=7')
        batch = '-o BatchMode=yes ' if password is None else ''
        transfer = _transfer(['rsync', '-a', '-e', 'ssh ' + batch + ssh_options,
                              target + ':' + remote, str(local) + '/'], password, 90)
        if transfer.returncode != 0:
            result['robots'][rid] = {'verified': False, 'reason': 'transfer_failed',
                                     'detail': transfer.stderr[-200:]}
            result['complete'] = False
            continue
        remote_command = ('python3 -c ' + shlex.quote(REMOTE_HASH_SCRIPT) + ' ' +
                          shlex.quote(s.run_id) + ' ' + shlex.quote(rid))
        remote_hash = _transfer(['ssh', *( ['-o', 'BatchMode=yes'] if password is None else []),
                                 '-o', 'StrictHostKeyChecking=accept-new', '-o',
                                 'UserKnownHostsFile=' + str(Path(__file__).resolve().parents[1] / 'known_hosts'),
                                 '-o', 'ConnectTimeout=7', target, remote_command], password, 20)
        if remote_hash.returncode:
            result['robots'][rid] = {'verified': False, 'reason': 'remote_hash_failed'}
            result['complete'] = False
            continue
        # Password SSH may allocate a terminal and echo the remote command
        # before its one-line JSON result. Only the final JSON line is data.
        try:
            expected = json.loads(remote_hash.stdout.strip().splitlines()[-1])
            if not isinstance(expected, dict) or not all(
                    isinstance(name, str) and isinstance(digest, str) and
                    re.fullmatch(r'[0-9a-f]{64}', digest)
                    for name, digest in expected.items()):
                raise ValueError('invalid remote hash manifest')
        except (IndexError, ValueError, TypeError):
            result['robots'][rid] = {'verified': False, 'reason': 'remote_hash_invalid'}
            result['complete'] = False
            continue
        actual = {str(f.relative_to(local)): hash_file(f)
                  for f in local.rglob('*') if f.is_file()}
        verified = bool(expected) and actual == expected
        result['robots'][rid] = {'verified': verified, 'files': len(actual),
                                 'sha256': expected if verified else {},
                                 'reason': '' if verified else 'hash_or_file_mismatch'}
        result['complete'] &= verified
    report = destination / 'collection-audit.json'
    report.write_text(json.dumps(result, indent=2) + '\n')
    return result


def audit(s, destination):
    root = Path(destination).expanduser().resolve() / s.run_id
    root.mkdir(parents=True, exist_ok=True)
    collection = root / 'collection-audit.json'
    try:
        collected = json.loads(collection.read_text())
        collection_verified = (isinstance(collected, dict) and
                               collected.get('run_id') == s.run_id and
                               collected.get('complete') is True and
                               all(collected.get('robots', {}).get(r['robot_id'], {}).get(
                                   'verified') is True for r in s.robots))
    except (OSError, ValueError, TypeError):
        collection_verified = False
    results = {}
    for robot in s.robots:
        rid = robot['robot_id']
        folder = root / rid
        problems = []
        if collection_verified:
            expected_hashes = collected['robots'][rid].get('sha256')
            actual_hashes = {str(f.relative_to(folder)): hash_file(f)
                             for f in folder.rglob('*') if f.is_file()}
            if not isinstance(expected_hashes, dict) or actual_hashes != expected_hashes:
                problems.append('collected_file_hash_mismatch')
        manifest = folder / 'manifest.json'
        if not manifest.exists():
            problems.append('manifest_missing')
        else:
            try:
                obj = json.loads(manifest.read_text())
                if not isinstance(obj, dict) or obj.get('run_id') != s.run_id or obj.get('robot_id') != rid:
                    problems.append('manifest_identity_mismatch')
            except (OSError, ValueError, TypeError):
                problems.append('manifest_invalid_json')
        rows = 0
        sequences = []
        for stream in sorted(folder.glob('events*.jsonl')) + sorted(folder.glob('metrics*.jsonl')):
            try:
                lines = stream.read_text().splitlines()
            except OSError:
                problems.append('event_file_unreadable')
                continue
            for line in lines:
                try:
                    item = json.loads(line)
                    if not isinstance(item, dict):
                        raise ValueError('not an object')
                except (ValueError, TypeError):
                    problems.append('event_invalid_json')
                    continue
                if item.get('run_id') != s.run_id or item.get('robot_id') != rid:
                    problems.append('event_identity_mismatch')
                seq = item.get('seq')
                if type(seq) is not int or seq <= 0:
                    problems.append('invalid_sequence')
                else:
                    sequences.append(seq)
                rows += 1
        if rows == 0:
            problems.append('no_events')
        if sequences and sorted(sequences) != list(range(1, len(sequences) + 1)):
            problems.append('missing_or_duplicate_sequence')
        results[rid] = {'valid': not problems, 'rows': rows,
                        'max_sequence': max(sequences, default=0),
                        'issues': sorted(set(problems))}
    report = {'run_id': s.run_id,
              'complete': collection_verified and all(x['valid'] for x in results.values()),
              'collection_verified': collection_verified,
              'robots': results}
    (root / 'basic-audit.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=['preflight', 'start', 'status', 'stop', 'collect', 'audit'])
    p.add_argument('--robot-id', default='R1')
    p.add_argument('--run-id', required=True)
    p.add_argument('--robots-config', required=True)
    p.add_argument('--arena-config', required=True)
    p.add_argument('--runtime-config', required=True)
    p.add_argument('--destination', default='./collected')
    p.add_argument('--password-auth', action='store_true',
                   help='prompt once for SSH password when collecting logs')
    a = p.parse_args()
    if not ID_RE.fullmatch(a.robot_id) or not ID_RE.fullmatch(a.run_id):
        p.error('invalid IDs')
    s = settings(a)
    if a.command == 'preflight':
        result = local_preflight(s)
    elif a.command == 'start':
        result = start(a)
    elif a.command == 'status':
        f = pid_path(a.run_id, a.robot_id)
        result = {'running': f.exists() and alive(int(f.read_text())),
                  'robot_id': a.robot_id, 'run_id': a.run_id}
    elif a.command == 'stop':
        result = stop(a.run_id, a.robot_id)
    elif a.command == 'collect':
        result = collect(s, a.destination,
                         getpass.getpass('SSH password: ') if a.password_auth else None)
    else:
        result = audit(s, a.destination)
    print(json.dumps(result, indent=2))
    return 0 if result.get('ready', result.get('complete', True)) else 2


if __name__ == '__main__':
    sys.exit(main())
