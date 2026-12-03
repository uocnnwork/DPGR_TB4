#!/usr/bin/env python3
"""Bounded same-GO rejoin calibration using the installed DPGR agent."""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import time

import yaml

from f1_4_remote import password_prompt, python_remote, remote, sudo_remote
from f2_1_trial import ROOT, ROBOTS, _package_hash, _rsync_pull, _hash_file

PAIR = ('R1', 'R2')


def prepare(run_id, out, password, frequency_mhz=5200, rejoin_after_s=75,
            cross_run_profile=False, go_id='R1', enrollment=False,
            pbc_only=False):
    runtime = yaml.safe_load((ROOT / 'config/runtime.yaml').read_text())
    runtime['run_duration_s'] = (max(90, 50 + 30 * (len(PAIR) - 1)) if enrollment else
                                 90 if pbc_only else 95 if cross_run_profile else 155)
    runtime['job']['enabled'] = False
    runtime['transport']['enabled'] = True
    runtime['features'].update(mobility=False, move=False, role_change=False, relay=False)
    runtime['live']['enabled'] = False
    runtime['radio'].update(enabled=True, auto_form_initial_group=True,
                            p2p_device='p2p-dev-wlan0', frequency_mhz=frequency_mhz,
                            go_sd_holdoff_s=200 if enrollment else 160,
                            invitation_rejoin_enabled=not pbc_only,
                            cross_run_profile_enabled=cross_run_profile,
                            cross_run_no_pbc=cross_run_profile and not enrollment)
    runtime['radio'].pop('tx_power_dbm', None)
    runtime['trial'] = ({} if cross_run_profile or pbc_only else
                        {'rejoin_same_go_after_s': rejoin_after_s,
                         'rejoin_client_id': 'R2'})
    runtime['safety']['restore_audit_path'] = '~/DPGR_TB4/state/f2-1-restore-audit.json'
    runtime['safety']['motion_verified'] = False
    runtime_text = yaml.safe_dump(runtime, sort_keys=False)
    runtime_sha = hashlib.sha256(runtime_text.encode()).hexdigest()
    manifest = yaml.safe_load((ROOT / 'config/robots.yaml').read_text())
    for robot in manifest['robots']:
        if robot['robot_id'] == go_id:
            robot['initial_role'] = 'GO'
            robot.pop('initial_go_id', None)
        else:
            robot['initial_role'] = 'CLIENT'
            robot['initial_go_id'] = go_id
    robots_text = yaml.safe_dump(manifest, sort_keys=False)
    code_sha = _package_hash(ROOT / 'dpgr_tb4')
    summary = {'run_id': run_id, 'code_sha256': code_sha,
               'runtime_sha256': runtime_sha, 'robots': {}}
    for rid in PAIR:
        info = ROBOTS[rid]
        source = f'''
import hashlib,json,pathlib,subprocess,shutil
base=pathlib.Path('/home/ubuntu/DPGR_TB4')
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\\x00\\n')
if serial!={info['serial']!r}: raise RuntimeError('robot serial mismatch')
proofs=sorted((base/'state').glob('*-'+{rid!r}+'.restore.json'),reverse=True)
proof=next((p for p in proofs if json.loads(p.read_text()).get('verified') or json.loads(p.read_text()).get('passed')),None)
if proof is None: raise RuntimeError('restore proof missing')
def call(argv):
 return subprocess.run(argv,capture_output=True,text=True,check=True,timeout=8).stdout.strip()
uuid=call(['nmcli','-g','GENERAL.CON-UUID','device','show','wlan0'])
ip=next(a['local'] for a in json.loads(call(['ip','-j','-4','addr','show','dev','wlan0']))[0]['addr_info'] if a['family']=='inet')
if ip!={info['ip']!r}: raise RuntimeError('management IP mismatch')
if (base/'state/private-wfd-active.json').exists(): raise RuntimeError('another WFD session active')
iw_binary=shutil.which('iw') or str(base/'pi_wfd_verify/bin/iw')
iw=call([iw_binary,'dev','wlan0','info'])
power=next(float(line.split()[1]) for line in iw.splitlines() if line.strip().startswith('txpower '))
baseline={{'robot_id':{rid!r},'run_id':{run_id!r},'serial':serial,'management_uuid':uuid,'management_ip':ip,'txpower_dbm':power}}
(base/'state'/({run_id!r}+'-'+{rid!r}+'.json')).write_text(json.dumps(baseline,indent=2)+'\\n')
(base/'state/f2-1-restore-audit.json').write_text(json.dumps({{'robot_id':{rid!r},'passed':True,'watchdog_verified':True,'evidence':str(proof)}},indent=2)+'\\n')
(base/'config'/({run_id!r}+'.yaml')).write_text({runtime_text!r})
(base/'config'/({run_id!r}+'-robots.yaml')).write_text({robots_text!r})
package=base/'src/DPGR_TB4/dpgr_tb4'
h=hashlib.sha256()
for p in sorted(package.glob('*.py')):h.update(p.name.encode()+b'\\0');h.update(p.read_bytes())
if h.hexdigest()!={code_sha!r}:raise RuntimeError('deployed code mismatch')
installed=list((base/'install/dpgr_tb4/lib').glob('python*/site-packages/dpgr_tb4'))
if len(installed)!=1:raise RuntimeError('installed package missing')
h=hashlib.sha256()
for p in sorted(installed[0].glob('*.py')):h.update(p.name.encode()+b'\\0');h.update(p.read_bytes())
if h.hexdigest()!={code_sha!r}:raise RuntimeError('installed code mismatch')
print(json.dumps({{'robot_id':{rid!r},'baseline':str(base/'state'/({run_id!r}+'-'+{rid!r}+'.json')),'code_sha256':h.hexdigest()}}))
'''
        result = python_remote(info['ip'], password, source)
        summary['robots'][rid] = result
        print(rid, 'prepared' if result['rc'] == 0 else 'FAILED', result['out'][-400:], flush=True)
        if result['rc']:
            raise RuntimeError(f'{rid} prepare failed')
    out.mkdir(parents=True, exist_ok=True)
    (out / 'prepare.json').write_text(json.dumps(summary, indent=2) + '\n')


def dispatch(run_id, out, password, enrollment=False, pbc_only=False):
    report = {'run_id': run_id, 'robots': {}}
    # A late Client starts after the GO. The independent recovery timer must
    # outlive that Client's complete bounded run, not only the GO's run.
    last_worker_start = (10 + 15 + (len(PAIR) - 2) * 30
                         if enrollment and len(PAIR) > 1 else 12)
    run_duration = (max(90, 50 + 30 * (len(PAIR) - 1))
                    if enrollment else 90 if pbc_only else 95)
    backup_after = (last_worker_start + run_duration + 65
                    if enrollment else 210)
    for rid in PAIR:
        ip = ROBOTS[rid]['ip']
        token = hashlib.sha256(run_id.encode()).hexdigest()[:8]
        unit = f'dpgr-rejoin-restore-{rid.lower()}-{token}'
        baseline = f'/home/ubuntu/DPGR_TB4/state/{run_id}-{rid}.json'
        result = sudo_remote(ip, password, ['systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={backup_after}s',
            '--timer-property=AccuracySec=1s', '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py', baseline])
        if result['rc'] or remote(ip, password, 'systemctl is-active ' + unit + '.timer')['rc']:
            raise RuntimeError(f'{rid} autonomous restore not armed')
        report['robots'][rid] = {'restore': result}
    for index, rid in enumerate(PAIR):
        ip = ROBOTS[rid]['ip']
        unit = f'dpgr-rejoin-worker-{rid.lower()}-{token}'
        result = sudo_remote(ip, password, ['systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={10+(15+(index-1)*30 if enrollment and index else index*2)}s',
            '--timer-property=AccuracySec=1s',
            '/usr/bin/python3', '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f2_1_worker.py',
            rid, run_id, '--timeout-s', '195'])
        report['robots'][rid]['worker'] = result
        if result['rc']:
            raise RuntimeError(f'{rid} worker launch failed')
    (out / 'dispatch.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Main-agent rejoin trial dispatched:', run_id, flush=True)


def collect(run_id, out, password):
    folder = out / run_id
    folder.mkdir(parents=True, exist_ok=True)
    reports = {}
    for rid in PAIR:
        ip = ROBOTS[rid]['ip']
        dst = folder / rid
        dst.mkdir(exist_ok=True)
        pull = _rsync_pull(ip, password, f'~/DPGR_TB4/logs/{run_id}/{rid}/', str(dst) + '/')
        _rsync_pull(ip, password, f'~/DPGR_TB4/logs/{run_id}/{rid}.worker.log', str(folder / f'{rid}.worker.log'))
        _rsync_pull(ip, password, f'~/DPGR_TB4/state/{run_id}-{rid}.restore.json', str(folder / f'{rid}.restore.json'))
        events = []
        for path in [dst / 'events.jsonl', *sorted(dst.glob('events.[0-9][0-9][0-9][0-9].jsonl'))]:
            if path.exists():
                events.extend(json.loads(line) for line in path.read_text().splitlines())
        local_hashes = {str(p.relative_to(dst)): _hash_file(p)
                        for p in dst.rglob('*') if p.is_file()}
        hash_source = f'''
import hashlib,json,pathlib
folder=pathlib.Path('/home/ubuntu/DPGR_TB4/logs')/{run_id!r}/{rid!r}
print(json.dumps({{str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest()
 for p in folder.rglob('*') if p.is_file()}},sort_keys=True))
'''
        remote_hash = python_remote(ip, password, hash_source)
        expected = (json.loads(remote_hash['out'].strip().splitlines()[-1])
                    if remote_hash['rc'] == 0 else {})
        reports[rid] = {'pull_rc': pull['rc'], 'event_count': len(events),
                        'verified': bool(expected) and local_hashes == expected,
                        'events': {name: sum(row['event'] == name for row in events)
                                   for name in ('WFD_GROUP_STARTED','GROUP_OBSERVED',
                                                'WFD_REJOIN_TRIAL_DETACH_REQUESTED',
                                                'WFD_INVITATION_LISTENING',
                                                'WFD_INVITATION_SCHEDULED',
                                                'WFD_INVITATION_REQUESTED',
                                                'WFD_INVITATION_RESULT',
                                                'WFD_INVITATION_FALLBACK_PBC',
                                                'CLIENT_DEMAND_RX')},
                        'files_sha256': local_hashes}
    (folder / 'audit.json').write_text(json.dumps(reports, indent=2) + '\n')
    print(json.dumps(reports, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=('prepare', 'dispatch', 'collect'))
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--frequency-mhz', type=int, choices=(2412, 5200), default=5200)
    parser.add_argument('--rejoin-after-s', type=int, default=75)
    parser.add_argument('--cross-run-profile', action='store_true',
                        help='opt-in: retain pair credentials across separate bounded runs')
    parser.add_argument('--enroll-profiles', action='store_true',
                        help='enroll all selected clients in one bounded GO run')
    parser.add_argument('--pbc-only', action='store_true',
                        help='cold PBC join with per-run configuration; preserve saved profiles')
    parser.add_argument('--go', choices=tuple(ROBOTS), default='R1')
    parser.add_argument('--clients', nargs='*', choices=tuple(ROBOTS))
    parser.add_argument('--out', type=Path, default=ROOT/'runs/main_rejoin_sd_20261202')
    args = parser.parse_args()
    if args.enroll_profiles:
        if not args.cross_run_profile:
            parser.error('--enroll-profiles requires --cross-run-profile')
        selected = args.clients or [rid for rid in ROBOTS if rid != args.go]
        if args.go in selected or len(set(selected)) != len(selected):
            parser.error('clients must be unique and different from GO')
        PAIR = (args.go, *selected)
    if args.pbc_only and (args.cross_run_profile or args.enroll_profiles):
        parser.error('--pbc-only cannot load or enroll cross-run profiles')
    password = password_prompt()
    if args.phase == 'prepare':
        prepare(args.run_id, args.out, password,
                args.frequency_mhz, args.rejoin_after_s, args.cross_run_profile,
                args.go, args.enroll_profiles, args.pbc_only)
    elif args.phase == 'dispatch':
        dispatch(args.run_id, args.out, password, args.enroll_profiles,
                 args.pbc_only)
    else:
        collect(args.run_id, args.out, password)
