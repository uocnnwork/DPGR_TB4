#!/usr/bin/env python3
"""Bounded R2(GO)-R5(Client camera) plus R1(GO) F2.2 trial."""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import statistics

import yaml

from f1_4_remote import password_prompt, python_remote, remote, sudo_remote
from f2_1_trial import ROBOTS, _package_hash, _rsync_pull, REMOTE_HASH_SCRIPT
from f2_audit import audit, read_events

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
    base['features'].update(mobility=False, move=False, role_change=False)
    base['safety']['restore_audit_path'] = '~/DPGR_TB4/state/f2-2-restore-audit.json'
    base['safety']['motion_verified'] = False
    base['job']['enabled'] = False
    go = yaml.safe_dump(base, sort_keys=False)
    client = yaml.safe_load(go)
    client['job'].update(enabled=True, mean_interval_s=5, deadline_s=110,
                         trial_destination='R2')
    return {'R2': go, 'R1': go,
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
audit=state/'f2-2-restore-audit.json'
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
        unit = f'dpgr-f22-{rid.lower()}-restore-{args.run_id[-6:]}'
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
        unit = f'dpgr-f22-{rid.lower()}-worker-{args.run_id[-6:]}'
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
    if args.mode == 'loaded':
        result = audit(root, args.run_id, 'R2', 'R1', 'R5')
    else:
        data = {rid: read_events(root, args.run_id, rid) for rid in NODES}
        rows = {rid: data[rid][1] for rid in NODES}
        result = {'run_id': args.run_id, 'mode': 'baseline',
                  'status_rx': sum(e['event'] == 'STATUS_RX' and
                                   e.get('source') == 'R5' for e in rows['R2']),
                  'image_rx_verified': sum(e['event'] == 'IMAGE_RX_VERIFIED' and
                                           e.get('source') == 'R5' for e in rows['R2']),
                  'image_ack': sum(e['event'] == 'IMAGE_ACK' for e in rows['R5']),
                  'sd_requests': sum(e['event'] == 'SD_REQUEST_SCHEDULED'
                                     for rid in ('R1', 'R2') for e in rows[rid])}
        result['baseline_pass'] = (result['status_rx'] > 0 and
                                   result['image_rx_verified'] > 0 and
                                   result['image_ack'] > 0 and
                                   result['sd_requests'] == 0)
    rows = {rid: read_events(root, args.run_id, rid)[1] for rid in NODES}
    released = {e.get('job_id'): e for e in rows['R5']
                if e['event'] == 'JOB_RELEASED'}
    acked = {e.get('job_id'): e for e in rows['R5']
             if e['event'] == 'IMAGE_ACK'}
    delays = [(acked[job_id]['monotonic_ns'] - item['monotonic_ns']) / 1e9
              for job_id, item in released.items() if job_id in acked and
              isinstance(item.get('monotonic_ns'), int) and
              isinstance(acked[job_id].get('monotonic_ns'), int)]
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
    (run_dir / 'f2-2-audit.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if (result.get('f2_2_evidence_complete') or
                 result.get('baseline_pass')) else 2


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'dispatch', 'collect'):
        cmd = sub.add_parser(name)
        cmd.add_argument('--run-id', required=True)
        cmd.add_argument('--mode', choices=('baseline', 'loaded'), required=True)
        if name in ('prepare', 'dispatch'):
            cmd.add_argument('--duration-s', type=int, default=220)
            cmd.add_argument('--out', type=Path, default=ROOT / 'evidence/f2_2_20261121')
        else:
            cmd.add_argument('--logs-root', type=Path,
                             default=ROOT / 'evidence/f2_2_20261121')
    args = p.parse_args()
    if args.command == 'prepare':
        prepare(args)
    elif args.command == 'dispatch':
        dispatch(args)
    else:
        raise SystemExit(collect(args))


if __name__ == '__main__':
    main()
