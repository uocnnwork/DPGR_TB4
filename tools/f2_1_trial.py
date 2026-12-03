#!/usr/bin/env python3
"""Operator helper for a bounded two-GO direct WFD SD smoke trial.

Enforces F0 autonomous restore proof on both GOs before enabling radio,
keeps runtime.yaml byte-identical across R1 and R2 so config_sha256 matches
in tools/f2_audit.py, arms independent systemd restore timers before launch,
and collects/verifies SHA-256 of both logs before running f2_audit.py.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys

import yaml

from f1_4_remote import password_prompt, python_remote, remote, sudo_remote

ROOT = Path(__file__).resolve().parents[1]
KNOWN = ROOT / 'known_hosts'
ROBOTS = {
    'R1': {'ip': '10.11.57.171', 'serial': '1000000034433c48',
           'rehearsal_run': 'f1-4-rehearsal-20261119a'},
    'R2': {'ip': '10.11.57.172', 'serial': '100000007cf13c87',
           'rehearsal_run': 'f2-1-rehearsal-20261119a'},
    'R3': {'ip': '10.11.57.173', 'serial': '100000001e29ae6f',
           'rehearsal_run': 'f1-4-rehearsal-20261119a'},
    'R4': {'ip': '10.11.57.174', 'serial': '100000006fcd8c34',
           'rehearsal_run': 'gate2-deny4-20261127c'},
    'R5': {'ip': '10.11.57.175', 'serial': '100000009477a2e3',
           'parity_proof': 'tb4-pi-parity-20261119-114030/r5-client'},
}


def pair(args):
    if args.go_a == args.go_b:
        raise ValueError('GO pair must contain two different robots')
    if getattr(args, 'initiator', 'both') not in ('both', args.go_a, args.go_b):
        raise ValueError('SD initiator must be a GO in this pair')
    return {rid: ROBOTS[rid] for rid in (args.go_a, args.go_b)}

REMOTE_R2_BASELINE = r'''
import json, pathlib, subprocess, time
base = pathlib.Path.home() / 'DPGR_TB4'
serial = pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if serial != '100000007cf13c87':
    raise RuntimeError(f'unexpected serial: {serial}')
rid = 'R2'
run_id = 'f2-1-rehearsal-20261119a'
def out(args):
    p = subprocess.run(args, capture_output=True, text=True, timeout=8, check=True)
    return p.stdout.strip()
uuid = out(['nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', 'wlan0'])
ip = json.loads(out(['ip', '-j', '-4', 'addr', 'show', 'dev', 'wlan0']))[0]['addr_info'][0]['local']
if ip != '10.11.57.172':
    raise RuntimeError(f'unexpected management address: {ip}')
folder = base / 'state'
folder.mkdir(parents=True, exist_ok=True)
file = folder / (run_id + '-' + rid + '.json')
if file.exists():
    raise FileExistsError(file)
record = {'robot_id': rid, 'run_id': run_id, 'serial': serial,
          'management_uuid': uuid, 'management_ip': ip, 'utc_ns': time.time_ns()}
file.write_text(json.dumps(record, indent=2) + '\n')
print(json.dumps({'baseline': str(file), 'robot_id': rid, 'uuid': uuid, 'ip': ip}))
'''

REMOTE_HASH_SCRIPT = r'''
import hashlib, json, pathlib, sys
root = pathlib.Path.home() / 'DPGR_TB4' / 'logs' / sys.argv[1] / sys.argv[2]
hashes = {}
for f in sorted(root.rglob('*')):
    if f.is_file():
        hashes[str(f.relative_to(root))] = hashlib.sha256(f.read_bytes()).hexdigest()
print(json.dumps(hashes, sort_keys=True))
'''


def _hash_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _package_hash(package):
    digest = hashlib.sha256()
    for path in sorted(Path(package).glob('*.py')):
        digest.update(path.name.encode() + b'\0')
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _build_shared_runtime(duration_s, frequency_mhz, sd_find_period_s, sd_timeout_s,
                          initiator_id=None, compact_wire=False,
                          discovery_mode='channel_hint', sd_find_window_s=None,
                          find_on_p2p_device=False, baseline_tx_power=False,
                          sd_debug_log=False, sd_mirror_response=False,
                          sd_find_control_timeout_s=None,
                          sd_short_hello_ack=False,
                          listen_channel=None):
    runtime = yaml.safe_load((ROOT / 'config' / 'runtime.yaml').read_text())
    if baseline_tx_power:
        runtime['radio'].pop('tx_power_dbm', None)
    runtime['run_duration_s'] = duration_s
    runtime['job']['enabled'] = False
    runtime['transport']['enabled'] = False
    runtime['radio'].update(
        enabled=True,
        auto_form_initial_group=True,
        p2p_device='p2p-dev-wlan0',
        frequency_mhz=frequency_mhz,
        sd_find_period_s=sd_find_period_s,
        sd_find_window_s=sd_find_window_s,
        discovery_mode=discovery_mode,
        sd_find_on_p2p_device=find_on_p2p_device,
        sd_timeout_s=sd_timeout_s,
        sd_initiator_id=initiator_id,
        sd_pause_find_while_pending=False,
        sd_stop_find_before_response=False,
        sd_compact_wire=compact_wire,
        sd_debug_log=sd_debug_log,
        sd_mirror_response=sd_mirror_response,
        sd_find_control_timeout_s=sd_find_control_timeout_s,
        sd_short_hello_ack=sd_short_hello_ack,
        go_sd_holdoff_s=5,
    )
    if listen_channel is not None:
        if frequency_mhz != 5200:
            raise ValueError('Listen channel trial requires 5200 MHz GO')
        runtime['radio']['experimental_p2p_listen_channel'] = listen_channel
    runtime['features'].update(mobility=False, move=False, role_change=False)
    runtime['safety']['restore_audit_path'] = '~/DPGR_TB4/state/f2-1-restore-audit.json'
    runtime['safety']['motion_verified'] = False
    text = yaml.safe_dump(runtime, sort_keys=False)
    return text, hashlib.sha256(text.encode()).hexdigest()


def _rsync_pull(ip, password, remote_path, local_path):
    import pexpect
    ssh_opts = (
        '-o PreferredAuthentications=password -o PubkeyAuthentication=no '
        '-o StrictHostKeyChecking=accept-new '
        f'-o UserKnownHostsFile={shlex.quote(str(KNOWN))} -o ConnectTimeout=7'
    )
    argv = ['rsync', '-a', '-e', 'ssh ' + ssh_opts,
            f'ubuntu@{ip}:{remote_path}', str(local_path)]
    child = pexpect.spawn(argv[0], argv[1:], encoding='utf-8', timeout=90)
    child.setecho(False)
    chunks = []
    prompts = 0
    try:
        while True:
            idx = child.expect([r'(?i)password:', pexpect.EOF, pexpect.TIMEOUT])
            chunks.append(child.before)
            if idx == 0:
                prompts += 1
                if prompts > 3:
                    raise RuntimeError('too many password prompts')
                child.sendline(password)
            elif idx == 1:
                break
            else:
                raise TimeoutError('rsync timed out')
        child.close()
        return {'rc': child.exitstatus,
                'out': ''.join(chunks).replace(password, '[REDACTED]')[-1000:]}
    finally:
        if child.isalive():
            child.close(force=True)


def cmd_watchdog_r2(args):
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    ip = ROBOTS['R2']['ip']
    baseline = '/home/ubuntu/DPGR_TB4/state/f2-1-rehearsal-20261119a-R2.json'
    if args.stage == 'baseline':
        result = python_remote(ip, password, REMOTE_R2_BASELINE)
    elif args.stage == 'arm':
        unit = 'dpgr-f21-r2-restore-rehearsal'
        result = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            '--on-active=' + str(args.delay_s) + 's',
            '--timer-property=AccuracySec=1s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py',
            baseline,
        ], timeout=30)
    elif args.stage == 'arm-and-disconnect':
        unit = 'dpgr-f21-r2-restore-rehearsal-b'
        armed = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            '--on-active=' + str(args.delay_s) + 's',
            '--timer-property=AccuracySec=1s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py',
            baseline,
        ], timeout=30)
        if armed['rc'] != 0:
            raise RuntimeError(f'R2 cannot arm restore: {armed["out"][-300:]}')
        active = remote(ip, password, 'systemctl is-active ' + unit + '.timer')
        if active['rc'] != 0 or 'active' not in active['out']:
            raise RuntimeError(f'R2 restore timer not active: {active["out"][-200:]}')
        try:
            disc = sudo_remote(ip, password,
                               ['nmcli', 'device', 'disconnect', 'wlan0'],
                               timeout=20)
        except (TimeoutError, OSError) as exc:
            disc = {'rc': None, 'out': type(exc).__name__}
        result = {'rc': 0, 'out': json.dumps({'armed': armed, 'active': active, 'disconnect': disc})}
    elif args.stage == 'disconnect':
        try:
            result = sudo_remote(ip, password,
                                 ['nmcli', 'device', 'disconnect', 'wlan0'],
                                 timeout=20)
        except (TimeoutError, OSError) as exc:
            result = {'rc': None, 'out': type(exc).__name__}
    else:
        source = (
            'import json, pathlib; '
            f'p = pathlib.Path({baseline!r}).with_suffix(".restore.json"); '
            'print(json.dumps({"restore_exists": p.exists(), '
            '"restore": json.loads(p.read_text()) if p.exists() else None}))'
        )
        result = python_remote(ip, password, source)
    out_file = args.out / f'{args.stage}-R2.json'
    out_file.write_text(json.dumps(result, indent=2) + '\n')
    print('R2', args.stage, result['rc'], result['out'][-500:], flush=True)


def cmd_prepare(args):
    args.out.mkdir(parents=True, exist_ok=True)
    code_sha = _package_hash(ROOT / 'dpgr_tb4')
    runtime_text, runtime_sha = _build_shared_runtime(
        args.duration_s, args.frequency_mhz, args.sd_find_period_s,
        args.sd_timeout_s, None if args.initiator == 'both' else args.initiator,
        args.compact_wire, args.discovery_mode, args.sd_find_window_s,
        args.find_on_p2p_device, args.baseline_tx_power,
        args.sd_debug_log, args.mirror_response,
        args.sd_find_control_timeout_s, args.short_hello_ack,
        args.listen_channel)
    password = password_prompt()
    summary = {'run_id': args.run_id, 'runtime_sha256': runtime_sha,
               'code_sha256': code_sha, 'robots': {}}
    trial_robots = yaml.safe_load((ROOT / 'config' / 'robots.yaml').read_text())
    for robot in trial_robots['robots']:
        if robot['robot_id'] in (args.go_a, args.go_b):
            robot['initial_role'] = 'GO'
            robot.pop('initial_go_id', None)
        else:
            robot['initial_role'] = 'CLIENT'
            robot['initial_go_id'] = args.go_a
    robots_text = yaml.safe_dump(trial_robots, sort_keys=False)
    for rid, info in pair(args).items():
        if 'parity_proof' in info:
            proof_setup = f'''
prior = base / 'runs' / 'pi_wfd_verify' / {info['parity_proof']!r}
summary = json.loads((prior / 'summary.json').read_text())
restore = json.loads((prior / 'restore.json').read_text())
if summary.get('status') != 'passed' or restore.get('verified') is not True:
    raise RuntimeError('autonomous Pi-parity restore proof not valid')
def out(argv):
    return subprocess.run(argv, capture_output=True, text=True,
                          check=True, timeout=8).stdout.strip()
original = {{'robot_id': {rid!r}, 'run_id': {args.run_id!r},
            'serial': serial,
            'management_uuid': out(['nmcli', '-g', 'GENERAL.CON-UUID',
                                    'device', 'show', 'wlan0']),
            'management_ip': next(a['local'] for a in
                json.loads(out(['ip', '-j', '-4', 'addr', 'show', 'dev', 'wlan0']))[0]['addr_info']
                if a['family'] == 'inet')}}
if original['management_ip'] != {info['ip']!r}:
    raise RuntimeError('management address mismatch')
'''
        else:
            proof_setup = f'''
prior = base / 'state' / ({info['rehearsal_run']!r} + '-' + {rid!r} + '.restore.json')
if not prior.exists():
    raise RuntimeError(f'missing autonomous restore proof: {{prior}}')
restore = json.loads(prior.read_text())
commands = restore.get('commands', {{}})
management_restored = (commands.get('up', {{}}).get('rc') == 0 or
                       (commands.get('wlan_managed', {{}}).get('rc') == 0 and
                        commands.get('ipv4_after', {{}}).get('rc') == 0))
if not (restore.get('passed') is True and restore.get('robot_id') == {rid!r} and
        management_restored):
    raise RuntimeError('autonomous loss/recovery proof not valid')
original = json.loads((base / 'state' / ({info['rehearsal_run']!r} + '-' + {rid!r} + '.json')).read_text())
original['run_id'] = {args.run_id!r}
'''
        source = f'''
import hashlib, json, pathlib, subprocess
base = pathlib.Path.home() / 'DPGR_TB4'
serial = pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\\x00\\n')
if serial != {info['serial']!r}:
    raise RuntimeError(f'serial mismatch: {{serial}}')
{proof_setup}
import shutil
iw_bin = shutil.which('iw') or str(base / 'pi_wfd_verify/bin/iw')
def measured_txpower():
    p = subprocess.run([iw_bin, 'dev', 'wlan0', 'info'], capture_output=True,
                       text=True, timeout=8, check=True)
    return next(float(line.split()[1]) for line in p.stdout.splitlines()
                if line.strip().startswith('txpower '))
original['txpower_dbm'] = measured_txpower()
audit = base / 'state' / 'f2-1-restore-audit.json'
audit.write_text(json.dumps({{
    'robot_id': {rid!r}, 'passed': True, 'watchdog_verified': True,
    'evidence': str(prior),
}}, indent=2) + '\\n')
trial_baseline = base / 'state' / ({args.run_id!r} + '-' + {rid!r} + '.json')
trial_baseline.write_text(json.dumps(original, indent=2) + '\\n')
cfg = base / 'config' / ({args.run_id!r} + '.yaml')
cfg.parent.mkdir(parents=True, exist_ok=True)
cfg.write_text({runtime_text!r})
robots_cfg = base / 'config' / ({args.run_id!r} + '-robots.yaml')
robots_cfg.write_text({robots_text!r})
actual_sha = hashlib.sha256(cfg.read_bytes()).hexdigest()
if actual_sha != {runtime_sha!r}:
    raise RuntimeError('runtime sha256 mismatch')
package = base / 'src' / 'DPGR_TB4' / 'dpgr_tb4'
code_digest = hashlib.sha256()
for path in sorted(package.glob('*.py')):
    code_digest.update(path.name.encode() + b'\\0')
    code_digest.update(path.read_bytes())
if code_digest.hexdigest() != {code_sha!r}:
    raise RuntimeError('deployed code sha256 mismatch; deploy/rebuild before trial')
installed = list((base / 'install' / 'dpgr_tb4' / 'lib').glob(
    'python*/site-packages/dpgr_tb4'))
if len(installed) != 1:
    raise RuntimeError('installed dpgr_tb4 package not found uniquely')
installed_digest = hashlib.sha256()
for path in sorted(installed[0].glob('*.py')):
    installed_digest.update(path.name.encode() + b'\\0')
    installed_digest.update(path.read_bytes())
if installed_digest.hexdigest() != {code_sha!r}:
    raise RuntimeError('installed code sha256 mismatch; clean rebuild required')
print(json.dumps({{
    'robot_id': {rid!r}, 'runtime': str(cfg), 'runtime_sha256': actual_sha,
    'code_sha256': installed_digest.hexdigest(),
    'audit': str(audit), 'baseline': str(trial_baseline),
}}))
'''
        result = python_remote(info['ip'], password, source)
        summary['robots'][rid] = result
        print(rid, result['rc'], result['out'][-400:], flush=True)
        if result['rc'] != 0:
            raise RuntimeError(f'{rid} prepare failed')
    (args.out / f'prepare-{args.run_id}.json').write_text(json.dumps(summary, indent=2) + '\n')
    print('Prepared F2.1 shared runtime sha256:', runtime_sha)


def cmd_dispatch(args):
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    restore_delay = args.duration_s + args.restore_margin_s
    worker_timeout = args.duration_s + 40
    results = {'run_id': args.run_id, 'restore_delay_s': restore_delay, 'robots': {}}
    # Arm and verify independent restore timers on BOTH GOs before launching any worker.
    for rid, info in pair(args).items():
        unit = f'dpgr-f21-{rid.lower()}-restore-{args.run_id[-6:]}'
        baseline = f'/home/ubuntu/DPGR_TB4/state/{args.run_id}-{rid}.json'
        armed = sudo_remote(info['ip'], password, [
            'systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={restore_delay}s', '--timer-property=AccuracySec=1s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py',
            baseline,
        ])
        results['robots'].setdefault(rid, {})['restore_armed'] = armed
        if armed['rc'] != 0:
            raise RuntimeError(f'{rid}: cannot arm restore: {armed["out"][-300:]}')
        state = remote(info['ip'], password, 'systemctl is-active ' + unit + '.timer')
        results['robots'][rid]['restore_active'] = state
        if state['rc'] != 0 or 'active' not in state['out']:
            raise RuntimeError(f'{rid}: restore timer not active')
    # Launch both GO workers with a small stagger.
    for idx, (rid, info) in enumerate(pair(args).items()):
        unit = f'dpgr-f21-{rid.lower()}-worker-{args.run_id[-6:]}'
        delay = 10 + idx * 2
        armed = sudo_remote(info['ip'], password, [
            'systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={delay}s', '--timer-property=AccuracySec=1s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f2_1_worker.py',
            rid, args.run_id, '--timeout-s', str(worker_timeout),
        ])
        results['robots'][rid]['worker_armed'] = armed
        if armed['rc'] != 0:
            raise RuntimeError(f'{rid}: cannot arm worker: {armed["out"][-300:]}')
    out_file = args.out / f'dispatch-{args.run_id}.json'
    out_file.write_text(json.dumps(results, indent=2) + '\n')
    print(f'{args.go_a}/{args.go_b} restore timers ({restore_delay}s) '
          f'and workers armed for {args.run_id}')


def cmd_collect(args):
    logs_root = Path(args.logs_root).expanduser().resolve()
    run_dir = logs_root / args.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    collection = {'run_id': args.run_id, 'robots': {}, 'complete': True}
    for rid, info in pair(args).items():
        ip = info['ip']
        local_dir = run_dir / rid
        local_dir.mkdir(parents=True, exist_ok=True)
        pulled = _rsync_pull(ip, password, f'~/DPGR_TB4/logs/{args.run_id}/{rid}/',
                             str(local_dir) + '/')
        if pulled['rc'] != 0:
            collection['robots'][rid] = {'verified': False, 'reason': 'rsync_failed',
                                         'detail': pulled['out']}
            collection['complete'] = False
            continue
        _rsync_pull(ip, password, f'~/DPGR_TB4/logs/{args.run_id}/{rid}.worker.log',
                    str(run_dir / f'{rid}.worker.log'))
        _rsync_pull(ip, password, f'~/DPGR_TB4/state/{args.run_id}-{rid}.restore.json',
                    str(run_dir / f'{rid}.restore.json'))
        hash_cmd = ('python3 -c ' + shlex.quote(REMOTE_HASH_SCRIPT) + ' ' +
                    shlex.quote(args.run_id) + ' ' + shlex.quote(rid))
        remote_hash = remote(ip, password, hash_cmd, timeout=25)
        if remote_hash['rc'] != 0:
            collection['robots'][rid] = {'verified': False, 'reason': 'remote_hash_failed'}
            collection['complete'] = False
            continue
        expected = json.loads(remote_hash['out'].strip().splitlines()[-1])
        actual = {str(f.relative_to(local_dir)): _hash_file(f)
                  for f in local_dir.rglob('*') if f.is_file()}
        verified = bool(expected) and actual == expected and all(
            re.fullmatch(r'[0-9a-f]{64}', v) for v in expected.values())
        collection['robots'][rid] = {'verified': verified, 'files': len(actual),
                                     'sha256': expected if verified else {}}
        collection['complete'] &= verified
        print(rid, 'collected:', len(actual), 'files, verified=', verified)
    (run_dir / 'collection-audit.json').write_text(json.dumps(collection, indent=2) + '\n')
    if not collection['complete']:
        raise RuntimeError('collection verification incomplete; see collection-audit.json')
    audit_out = run_dir / 'f2-audit.json'
    proc = subprocess.run([
        sys.executable, str(ROOT / 'tools' / 'f2_audit.py'),
        '--logs-root', str(logs_root), '--run-id', args.run_id,
        '--go-a', args.go_a, '--go-b', args.go_b, '--output', str(audit_out),
    ], capture_output=True, text=True)
    print(audit_out.read_text() if audit_out.exists() else proc.stdout + proc.stderr)
    return proc.returncode


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='cmd', required=True)

    w = sub.add_parser('watchdog-r2')
    w.add_argument('stage', choices=('baseline', 'arm', 'disconnect', 'arm-and-disconnect', 'check'))
    w.add_argument('--delay-s', type=int, default=20)
    w.add_argument('--out', type=Path, default=ROOT / 'evidence' / 'f2_1_watchdog_r2_20261119')

    prep = sub.add_parser('prepare')
    prep.add_argument('--run-id', required=True)
    prep.add_argument('--duration-s', type=int, default=180)
    prep.add_argument('--frequency-mhz', type=int, default=2412)
    prep.add_argument('--sd-find-period-s', type=int, default=15)
    prep.add_argument('--sd-find-window-s', type=int)
    prep.add_argument('--discovery-mode', choices=('channel_hint', 'social', 'full'),
                      default='channel_hint')
    prep.add_argument('--find-on-p2p-device', action='store_true',
                      help='Issue GO SD FIND on p2p-dev-wlan0 as in the earlier pilot')
    prep.add_argument('--baseline-tx-power', action='store_true',
                      help='Leave original TX power unchanged for a matched control run')
    prep.add_argument('--sd-timeout-s', type=int, default=20)
    prep.add_argument('--compact-wire', action='store_true',
                      help='Use compact DPR2 SD encoding while preserving all envelope fields')
    prep.add_argument('--sd-debug-log', action='store_true',
                      help='Save private supplicant debug trace inside each robot project')
    prep.add_argument('--mirror-response', action='store_true',
                      help='Also return each SD answer as an independently matched SD query')
    prep.add_argument('--sd-find-control-timeout-s', type=float,
                      help='Bound the GO FIND control reply wait without stopping discovery')
    prep.add_argument('--short-hello-ack', action='store_true',
                      help='Reply to GO_HELLO with a 28-byte transaction-bound SD ACK')
    prep.add_argument('--listen-channel', type=int, choices=(1, 6, 11, 40),
                      help='Experimental: advertise the same P2P Listen channel on both GOs')
    prep.add_argument('--initiator', choices=(*ROBOTS, 'both'), required=True,
                      help='Only this GO initiates SD; the other only responds')
    prep.add_argument('--go-a', choices=tuple(ROBOTS), default='R1')
    prep.add_argument('--go-b', choices=tuple(ROBOTS), default='R5')
    prep.add_argument('--out', type=Path, default=ROOT / 'evidence' / 'f2')

    disp = sub.add_parser('dispatch')
    disp.add_argument('--run-id', required=True)
    disp.add_argument('--duration-s', type=int, default=180)
    disp.add_argument('--restore-margin-s', type=int, default=45)
    disp.add_argument('--go-a', choices=tuple(ROBOTS), default='R1')
    disp.add_argument('--go-b', choices=tuple(ROBOTS), default='R5')
    disp.add_argument('--out', type=Path, default=ROOT / 'evidence' / 'f2')

    col = sub.add_parser('collect')
    col.add_argument('--run-id', required=True)
    col.add_argument('--go-a', choices=tuple(ROBOTS), default='R1')
    col.add_argument('--go-b', choices=tuple(ROBOTS), default='R5')
    col.add_argument('--logs-root', type=Path, default=ROOT / 'evidence' / 'f2')

    args = p.parse_args()
    if args.cmd == 'watchdog-r2':
        cmd_watchdog_r2(args)
    elif args.cmd == 'prepare':
        cmd_prepare(args)
    elif args.cmd == 'dispatch':
        cmd_dispatch(args)
    elif args.cmd == 'collect':
        raise SystemExit(cmd_collect(args))


if __name__ == '__main__':
    main()
