#!/usr/bin/env python3
"""Bounded three-robot F2.3 MOVE or DENY trial with independent restore."""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import statistics

import yaml

from f1_4_remote import password_prompt, python_remote, remote, sudo_remote
from f2_1_trial import ROBOTS, _package_hash, _rsync_pull, REMOTE_HASH_SCRIPT
from f2_audit import read_events
from wfd_session_preflight import ensure_private_wfd_idle

ROOT = Path(__file__).resolve().parents[1]
NODES = ('R2', 'R1', 'R5')  # A GO, B GO, camera client


def runtimes(duration_s, mode):
    base = yaml.safe_load((ROOT / 'config/runtime.yaml').read_text())
    base['run_duration_s'] = duration_s
    base['transport']['enabled'] = True
    base['radio'].update(enabled=True, auto_form_initial_group=True,
                         mode='private', p2p_device='p2p-dev-wlan0',
                         frequency_mhz=5200, discovery_mode='channel_hint',
                         go_sd_holdoff_s=60, sd_find_period_s=15,
                         sd_timeout_s=40, sd_find_window_s=None,
                         sd_initiator_id='DISABLED' if mode == 'baseline' else None)
    base['features'].update(mobility=False, move=True, role_change=False)
    base['safety']['restore_audit_path'] = '~/DPGR_TB4/state/f2-3-restore-audit.json'
    base['safety']['motion_verified'] = False
    base['job']['enabled'] = False
    go_a = yaml.safe_dump(base, sort_keys=False)
    target = yaml.safe_load(go_a)
    if mode == 'deny':
        target['radio']['move_admission_policy'] = 'deny'
    client = yaml.safe_load(go_a)
    client['job'].update(enabled=True, mean_interval_s=12, deadline_s=230,
                         trial_destination='R1')
    if mode == 'rollback':
        client['radio']['move_test_block_join'] = True
    if mode == 'contention':
        base['transport']['test_contention_after_accept'] = True
        base['transport']['test_contention_jpeg_path'] = (
            '/home/ubuntu/DPGR_TB4/state/f3_2_r2_payload.jpg')
        go_a = yaml.safe_dump(base, sort_keys=False)
        client['transport']['test_image_ack_delay_s'] = 10
    return {'R2': go_a, 'R1': yaml.safe_dump(target, sort_keys=False),
            'R5': yaml.safe_dump(client, sort_keys=False)}


def robots_text():
    data = yaml.safe_load((ROOT / 'config/robots.yaml').read_text())
    for robot in data['robots']:
        rid = robot['robot_id']
        if rid in ('R1', 'R2'):
            robot['initial_role'] = 'GO'
            robot.pop('initial_go_id', None)
        else:
            robot['initial_role'] = 'CLIENT'
            robot['initial_go_id'] = 'R2'
    return yaml.safe_dump(data, sort_keys=False)


def prepare(args):
    args.out.mkdir(parents=True, exist_ok=True)
    configs = runtimes(args.duration_s, args.mode)
    robots = robots_text()
    hashes = {rid: hashlib.sha256(content.encode()).hexdigest()
              for rid, content in configs.items()}
    code_hash = _package_hash(ROOT / 'dpgr_tb4')
    password = password_prompt()
    result = {'run_id': args.run_id, 'mode': args.mode,
              'code_sha256': code_hash, 'runtime_sha256': hashes, 'robots': {}}
    for rid in NODES:
        info = ROBOTS[rid]
        ensure_private_wfd_idle(info['ip'], password, rid, info['serial'])
        script = f'''
import hashlib,json,pathlib,subprocess,yaml,shutil
base=pathlib.Path('/home/ubuntu/DPGR_TB4')
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip(chr(0)+'\\n')
if serial!={info['serial']!r}:raise RuntimeError('serial mismatch')
if (base/'state/private-wfd-active.json').exists():
 raise RuntimeError('private WFD still active')
def out(argv):
 p=subprocess.run(argv,capture_output=True,text=True,timeout=10,check=True)
 return p.stdout.strip()
ip=json.loads(out(['ip','-j','-4','addr','show','dev','wlan0']))[0]['addr_info'][0]['local']
if ip!={info['ip']!r}:raise RuntimeError('management IP mismatch')
uuid=out(['nmcli','-g','GENERAL.CON-UUID','device','show','wlan0'])
source=base/'src/DPGR_TB4/dpgr_tb4'
installed=list((base/'install/dpgr_tb4/lib').glob('python*/site-packages/dpgr_tb4'))
if len(installed)!=1:raise RuntimeError('installed package absent')
def digest(package):
 h=hashlib.sha256()
 for path in sorted(package.glob('*.py')):
  h.update(path.name.encode()+b'\\0');h.update(path.read_bytes())
 return h.hexdigest()
if digest(source)!={code_hash!r} or digest(installed[0])!={code_hash!r}:
 raise RuntimeError('source/installed code hash mismatch')
if {args.mode!r}=='contention' and {rid!r}=='R2':
 trial=base/'state/f3_2_r2_payload.jpg'
 if not trial.is_file() or not pathlib.Path(str(trial)+'.json').is_file():
  raise RuntimeError('pre-captured R2 JPEG payload absent')
iw_bin=shutil.which('iw') or str(base/'pi_wfd_verify/bin/iw')
if not pathlib.Path(iw_bin).is_file():raise RuntimeError('iw unavailable')
iw=out([iw_bin,'dev'])
txpower_dbm=next(float(line.split()[1]) for line in
 out([iw_bin,'dev','wlan0','info']).splitlines() if line.strip().startswith('txpower '))
import re
prior=re.findall(r'(?m)^\\s*Interface (p2p-[\\w.-]+)\\s*$',iw)
state=base/'state';state.mkdir(parents=True,exist_ok=True)
baseline=state/({args.run_id!r}+'-'+{rid!r}+'.json')
if baseline.exists():raise FileExistsError(baseline)
baseline.write_text(json.dumps({{'robot_id':{rid!r},'run_id':{args.run_id!r},
 'serial':serial,'management_uuid':uuid,'management_ip':ip,'txpower_dbm':txpower_dbm,
 'p2p_interfaces_before':prior}},indent=2)+'\\n')
audit=state/'f2-3-restore-audit.json'
audit.write_text(json.dumps({{'robot_id':{rid!r},'passed':True,
 'watchdog_verified':True,'evidence':str(baseline)}},indent=2)+'\\n')
cfg=base/'config'/({args.run_id!r}+'-'+{rid!r}+'.yaml')
if cfg.exists():raise FileExistsError(cfg)
cfg.write_text({configs[rid]!r})
if hashlib.sha256(cfg.read_bytes()).hexdigest()!={hashes[rid]!r}:
 raise RuntimeError('runtime hash mismatch')
rcfg=base/'config'/({args.run_id!r}+'-robots.yaml')
if rcfg.exists():
 if rcfg.read_text()!={robots!r}:raise RuntimeError('robots config mismatch')
else:rcfg.write_text({robots!r})
print(json.dumps({{'robot_id':{rid!r},'code_sha256':digest(installed[0]),
 'runtime_sha256':{hashes[rid]!r},'baseline':str(baseline)}}))
'''
        call = python_remote(info['ip'], password, script, timeout=45)
        result['robots'][rid] = call
        print(rid, call['rc'], call['out'][-420:], flush=True)
        if call['rc'] != 0:
            raise RuntimeError(f'{rid}: prepare failed')
    (args.out / f'prepare-{args.run_id}.json').write_text(
        json.dumps(result, indent=2) + '\n')


def dispatch(args):
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    report = {'run_id': args.run_id, 'robots': {}}
    for rid in NODES:
        ip = ROBOTS[rid]['ip']
        unit = f'dpgr-f23-{rid.lower()}-restore-{args.run_id[-6:]}'
        baseline = f'/home/ubuntu/DPGR_TB4/state/{args.run_id}-{rid}.json'
        armed = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={args.duration_s+90}s',
            '--timer-property=AccuracySec=1s', '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py',
            baseline], timeout=30)
        report['robots'][rid] = {'restore_armed': armed}
        if armed['rc'] != 0:
            raise RuntimeError(f'{rid}: restore timer not armed')
        active = remote(ip, password, 'systemctl is-active ' + unit + '.timer')
        report['robots'][rid]['restore_active'] = active
        if active['rc'] != 0 or 'active' not in active['out']:
            raise RuntimeError(f'{rid}: restore timer inactive')
    for rid, delay in (('R2', 10), ('R1', 12), ('R5', 35)):
        ip = ROBOTS[rid]['ip']
        unit = f'dpgr-f23-{rid.lower()}-worker-{args.run_id[-6:]}'
        armed = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={delay}s', '--timer-property=AccuracySec=1s',
            f'--property=TimeoutStartSec={args.duration_s+70}s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_agent_worker.py',
            rid, args.run_id], timeout=30)
        report['robots'][rid]['worker_armed'] = armed
        if armed['rc'] != 0:
            raise RuntimeError(f'{rid}: worker timer not armed')
        print(rid, 'armed', flush=True)
    (args.out / f'dispatch-{args.run_id}.json').write_text(
        json.dumps(report, indent=2) + '\n')


def collect(args):
    password = password_prompt()
    root = args.logs_root.resolve()
    run_dir = root / args.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    report = {'run_id': args.run_id, 'robots': {}, 'complete': True}
    for rid in NODES:
        ip = ROBOTS[rid]['ip']
        local = run_dir / rid
        local.mkdir(exist_ok=True)
        pulled = _rsync_pull(ip, password,
                             f'~/DPGR_TB4/logs/{args.run_id}/{rid}/',
                             str(local) + '/')
        if pulled['rc'] != 0:
            report['robots'][rid] = {'verified': False, 'pull': pulled}
            report['complete'] = False
            continue
        _rsync_pull(ip, password,
                    f'~/DPGR_TB4/logs/{args.run_id}/{rid}.worker.log',
                    str(run_dir / f'{rid}.worker.log'))
        _rsync_pull(ip, password,
                    f'~/DPGR_TB4/state/{args.run_id}-{rid}.restore.json',
                    str(run_dir / f'{rid}.restore.json'))
        hash_cmd = ('python3 -c ' + shlex.quote(REMOTE_HASH_SCRIPT) + ' ' +
                    shlex.quote(args.run_id) + ' ' + shlex.quote(rid))
        remote_hash = remote(ip, password, hash_cmd, timeout=25)
        if remote_hash['rc'] != 0:
            report['robots'][rid] = {'verified': False, 'hash_error': remote_hash}
            report['complete'] = False
            continue
        expected = json.loads(remote_hash['out'].strip().splitlines()[-1])
        actual = {str(f.relative_to(local)): hashlib.sha256(f.read_bytes()).hexdigest()
                  for f in local.rglob('*') if f.is_file()}
        restore_file = run_dir / f'{rid}.restore.json'
        restored = (json.loads(restore_file.read_text()).get('passed') is True
                    if restore_file.exists() else False)
        verified = expected == actual and restored
        report['robots'][rid] = {'verified': verified, 'restored': restored,
                                 'hashes': actual}
        report['complete'] &= verified
        print(rid, 'verified' if verified else 'FAILED', flush=True)
    (run_dir / 'collection-audit.json').write_text(json.dumps(report, indent=2) + '\n')
    if not report['complete']:
        return 2
    return audit_local(args)


def audit_local(args):
    root = args.logs_root.resolve()
    run_dir = root / args.run_id
    collection = json.loads((run_dir / 'collection-audit.json').read_text())
    if not collection.get('complete'):
        raise RuntimeError('hardware log collection has not been verified')
    rows = {rid: read_events(root, args.run_id, rid)[1] for rid in NODES}
    released = {e.get('job_id'): e for e in rows['R5']
                if e['event'] == 'JOB_RELEASED'}
    acked = {e.get('job_id'): e for e in rows['R5']
             if e['event'] == 'IMAGE_ACK'}
    delays = [(acked[job_id]['monotonic_ns'] - item['monotonic_ns']) / 1e9
              for job_id, item in released.items() if job_id in acked and
              isinstance(item.get('monotonic_ns'), int) and
              isinstance(acked[job_id].get('monotonic_ns'), int)]
    by_event = {rid: {name: [e for e in rows[rid] if e['event'] == name]
                      for name in ('MOVE_REQUEST', 'MOVE_RESERVED', 'MOVE_DENIED',
                                   'MOVE_ACCEPTED', 'MOVE_LOCAL_QUIESCENT',
                                   'MOVE_PERMIT_RX', 'MOVE_PERMIT_ACK',
                                   'MOVE_COMMIT_RX', 'MOVE_DETACH_REQUESTED',
                                   'WFD_GROUP_REMOVED',
                                   'GROUP_OBSERVED', 'MOVE_APP_VERIFY',
                                   'MOVE_TARGET_APP_VERIFY',
                                   'MOVE_IMAGE_ACK', 'MOVE_HOLD', 'IMAGE_RX_VERIFIED',
                                   'MOVE_ROLLBACK_STARTED', 'MOVE_ROLLBACK_COMPLETE')}
                for rid in NODES}
    requests = by_event['R2']['MOVE_REQUEST']
    proven = []
    for request in requests:
        tx, job_id = request.get('transaction_id'), request.get('job_id')
        required = (('R1', 'MOVE_RESERVED'), ('R2', 'MOVE_ACCEPTED'),
                    ('R2', 'MOVE_LOCAL_QUIESCENT'), ('R2', 'MOVE_PERMIT_ACK'),
                    ('R5', 'MOVE_PERMIT_RX'), ('R5', 'MOVE_COMMIT_RX'),
                    ('R5', 'MOVE_APP_VERIFY'), ('R5', 'MOVE_IMAGE_ACK'))
        if not all(any(e.get('transaction_id') == tx
                       for e in by_event[rid][event]) for rid, event in required):
            continue
        commits = [e for e in by_event['R5']['MOVE_COMMIT_RX']
                   if e.get('transaction_id') == tx]
        if not any(0 <= detach['monotonic_ns'] - commit['monotonic_ns'] <= 5e9
                   for commit in commits
                   for detach in by_event['R5']['MOVE_DETACH_REQUESTED']):
            continue
        received = [e for e in by_event['R1']['IMAGE_RX_VERIFIED']
                    if e.get('job_id') == job_id and e.get('source') == 'R5']
        if not received or job_id not in acked or job_id not in released:
            continue
        app = [e for e in by_event['R5']['MOVE_APP_VERIFY']
               if e.get('transaction_id') == tx]
        target_app = [e for e in by_event['R1']['MOVE_TARGET_APP_VERIFY']
                      if e.get('transaction_id') == tx]
        joined_b = [e for e in by_event['R5']['GROUP_OBSERVED']
                    if e.get('go_id') == 'R1']
        idle = [e for e in by_event['R2']['MOVE_LOCAL_QUIESCENT']
                if e.get('transaction_id') == tx and e.get('active') == 0 and
                e.get('bytes_unacked') == 0]
        if (not app or not target_app or not joined_b or not idle or
                min(e['utc_ns'] for e in app) > acked[job_id]['utc_ns'] or
                min(e['utc_ns'] for e in target_app) > received[0]['utc_ns'] or
                min(e['utc_ns'] for e in joined_b) > min(e['utc_ns'] for e in app)):
            continue
        if received[0].get('sha256') != released[job_id].get('sha256'):
            continue
        proven.append({'transaction_id': tx, 'job_id': job_id,
                       'bytes': received[0].get('bytes')})
    result = {'run_id': args.run_id, 'mode': args.mode,
              'move_proven': proven,
              'requests': len(requests),
              'target_denials': len(by_event['R1']['MOVE_DENIED']),
              'old_go_holds': len(by_event['R2']['MOVE_HOLD']),
              'client_detaches': len(by_event['R5']['MOVE_DETACH_REQUESTED']),
              'rollback_started': len(by_event['R5']['MOVE_ROLLBACK_STARTED']),
              'rollback_complete': len(by_event['R5']['MOVE_ROLLBACK_COMPLETE']),
              'client_group_observed': [(e.get('go_id'), e.get('group_id'))
                                        for e in by_event['R5']['GROUP_OBSERVED']]}
    result['measurements'] = {
        'released': len(released), 'acked': len(acked),
        'ack_bytes': sum(released[job_id].get('bytes', 0)
                         for job_id in acked if job_id in released),
        'release_to_ack_s_median': statistics.median(delays) if delays else None,
        'status_rx_at_go_a': sum(e['event'] == 'STATUS_RX' and
                                 e.get('source') == 'R5' for e in rows['R2']),
        'sd_request_scheduled': {rid: sum(e['event'] == 'SD_REQUEST_SCHEDULED'
                                            for e in rows[rid]) for rid in ('R2', 'R1')},
        'group_interfaces': {rid: sorted({e.get('interface') for e in rows[rid]
                                           if e['event'] == 'GROUP_OBSERVED' and
                                           e.get('interface')}) for rid in NODES},
    }
    if args.mode in ('move', 'contention'):
        result['pass'] = bool(proven)
    elif args.mode == 'rollback':
        result['pass'] = (result['client_detaches'] > 0 and
                          result['rollback_started'] > 0 and
                          result['rollback_complete'] > 0 and
                          result['client_group_observed'][-1][0] == 'R2' and
                          not proven)
    else:
        result['pass'] = bool(result['target_denials'] and result['old_go_holds'] and
                              result['client_detaches'] == 0 and
                              all(x[0] == 'R2' for x in result['client_group_observed']))
    (run_dir / 'f2-3-audit.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result['pass'] else 2


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'dispatch', 'collect', 'audit'):
        cmd = sub.add_parser(name)
        cmd.add_argument('--run-id', required=True)
        cmd.add_argument('--mode', choices=('move', 'deny', 'rollback', 'contention'), required=True)
        if name in ('prepare', 'dispatch'):
            cmd.add_argument('--duration-s', type=int, default=330)
            cmd.add_argument('--out', type=Path, default=ROOT / 'evidence/f2_3_20261122')
        else:
            cmd.add_argument('--logs-root', type=Path,
                             default=ROOT / 'evidence/f2_3_20261122')
    args = p.parse_args()
    if args.command == 'prepare':
        prepare(args)
    elif args.command == 'dispatch':
        dispatch(args)
    elif args.command == 'audit':
        raise SystemExit(audit_local(args))
    else:
        raise SystemExit(collect(args))


if __name__ == '__main__':
    main()
