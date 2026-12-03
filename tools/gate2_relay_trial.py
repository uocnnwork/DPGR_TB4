#!/usr/bin/env python3
"""One bounded stationary relay smoke, reusing F2.3 safety/collection."""
import argparse
import hashlib
import json
from pathlib import Path

import yaml

import f2_3_trial as base
from f1_4_remote import password_prompt, remote, sudo_remote
from f4_2_audit import audit


ROOT = Path(__file__).resolve().parents[1]
NODES = ('R2', 'R1', 'R4', 'R3', 'R5')
DELAYS = {'R2': 10, 'R1': 12, 'R4': 35, 'R5': 35, 'R3': 85}
base.ROBOTS['R4'] = {'ip': '10.11.57.174', 'serial': '100000006fcd8c34'}


def configure(four):
    global NODES, DELAYS
    if four:
        NODES = ('R2', 'R1', 'R5', 'R4')
        DELAYS = {'R2': 10, 'R1': 12, 'R5': 35, 'R4': 85}


def runtimes(duration_s, mode):
    raw = yaml.safe_load((ROOT / 'config/runtime.yaml').read_text())
    raw['run_duration_s'] = duration_s
    raw['transport']['enabled'] = True
    raw['radio'].update(enabled=True, auto_form_initial_group=True,
                        mode='private', p2p_device='p2p-dev-wlan0',
                        frequency_mhz=5200, discovery_mode='channel_hint',
                        go_sd_holdoff_s=150, sd_find_period_s=15,
                        sd_timeout_s=40, sd_initiator_id=None)
    raw['features'].update(mobility=False, move=True, role_change=False,
                           relay=True)
    raw['relay']['trial_force_case4'] = True
    raw['trial'] = {'mode': 'relay_smoke'}
    raw['safety'].update(restore_audit_path='~/DPGR_TB4/state/f2-3-restore-audit.json',
                         motion_verified=False)
    raw['job']['enabled'] = False
    out = {}
    for rid in NODES:
        node = yaml.safe_load(yaml.safe_dump(raw))
        if rid == 'R5':
            node['job'].update(enabled=True, single_shot=True,
                               mean_interval_s=55, deadline_s=390,
                               trial_destination='R1' if len(NODES) == 4 else 'R4')
        if rid == 'R1' and mode == 'deny':
            node['radio']['move_admission_policy'] = 'deny'
        out[rid] = yaml.safe_dump(node, sort_keys=False)
    return out


def robots_text():
    data = yaml.safe_load((ROOT / 'config/robots.yaml').read_text())
    for row in data['robots']:
        rid = row['robot_id']
        if rid in ('R1', 'R2'):
            row['initial_role'] = 'GO'
            row.pop('initial_go_id', None)
        else:
            row['initial_role'] = 'CLIENT'
            row['initial_go_id'] = (
                'R2' if rid == 'R4' and len(NODES) == 4 else
                'R1' if rid == 'R4' or (rid == 'R3' and len(NODES) == 4)
                else 'R2')
    return yaml.safe_dump(data, sort_keys=False)


def prepare(args):
    base.NODES = NODES
    base.runtimes = runtimes
    base.robots_text = robots_text
    base.prepare(args)


def dispatch(args):
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    result = {'run_id': args.run_id, 'mode': args.mode,
              'duration_s': args.duration_s, 'robots': {}}
    unit_id = hashlib.sha256(args.run_id.encode()).hexdigest()[:10]
    # Independent restoration is armed and confirmed on every participating
    # worker can take ownership of wlan0.
    for rid in NODES:
        ip = base.ROBOTS[rid]['ip']
        unit = f'dpgr-gate2-{rid.lower()}-restore-{unit_id}'
        baseline = f'/home/ubuntu/DPGR_TB4/state/{args.run_id}-{rid}.json'
        armed = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={args.duration_s+125}s',
            '--timer-property=AccuracySec=1s', '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py',
            baseline], timeout=30)
        if armed['rc'] != 0:
            raise RuntimeError(f'{rid}: independent restore not armed: {armed["out"]}')
        active = remote(ip, password, 'systemctl is-active ' + unit + '.timer')
        if active['rc'] != 0 or 'active' not in active['out']:
            raise RuntimeError(f'{rid}: restore timer inactive')
        result['robots'][rid] = {'restore_armed': True, 'restore_active': True}
        print(rid, 'restore armed', flush=True)
    for rid in NODES:
        ip = base.ROBOTS[rid]['ip']
        unit = f'dpgr-gate2-{rid.lower()}-worker-{unit_id}'
        armed = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={DELAYS[rid]}s', '--timer-property=AccuracySec=1s',
            f'--property=TimeoutStartSec={args.duration_s+100}s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_agent_worker.py',
            rid, args.run_id], timeout=30)
        if armed['rc'] != 0:
            raise RuntimeError(f'{rid}: worker not armed: {armed["out"]}')
        result['robots'][rid]['worker_armed'] = True
        print(rid, 'worker armed', flush=True)
    (args.out / f'dispatch-{args.run_id}.json').write_text(
        json.dumps(result, indent=2) + '\n')


def audit_local(args):
    run_dir = args.logs_root.resolve() / args.run_id
    report = audit(run_dir, require_five=len(NODES) == 5)
    (run_dir / 'gate2-audit.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({k: report[k] for k in ('passed', 'issues', 'coverage',
                                           'images', 'moves')}, indent=2))
    return 0 if report['passed'] else 2


def collect(args):
    base.NODES = NODES
    base.audit_local = audit_local
    return base.collect(args)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=('prepare', 'dispatch', 'collect', 'audit'))
    p.add_argument('run_id')
    p.add_argument('--mode', choices=('relay', 'deny'), default='relay')
    p.add_argument('--four', action='store_true',
                   help='R2/R1 GO, R5 source, R4 relay, R1 final destination; do not use R3')
    p.add_argument('--duration-s', type=int, default=420)
    p.add_argument('--out', type=Path, default=ROOT / 'runs/gate2')
    p.add_argument('--logs-root', type=Path, default=ROOT / 'runs/gate2')
    args = p.parse_args()
    configure(args.four)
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
