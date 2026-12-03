#!/usr/bin/env python3
"""Five stationary TB4s: two GOs, three clients, independent binary demands.

Reuses the verified F2.3 prepare/collection guards. This is a preliminary
DPGR-MOVE network run: mobility and adaptive role change remain disabled.
"""
import argparse
import json
from pathlib import Path

import yaml

import f2_3_trial as f23
from f1_4_remote import password_prompt, remote, sudo_remote
from f4_2_audit import audit as audit_five

ROOT = Path(__file__).resolve().parents[1]
NODES = ('R1', 'R2', 'R3', 'R4', 'R5')
ROBOTS = dict(f23.ROBOTS)
ROBOTS['R4'] = {'ip': '10.11.57.174', 'serial': '100000006fcd8c34'}
USE_DEFAULT_TX_POWER = False


def runtimes(duration_s, mode):
    if mode != 'move':
        raise ValueError('five-stationary trial supports move mode only')
    base = yaml.safe_load((ROOT / 'config/runtime.yaml').read_text())
    base['run_duration_s'] = duration_s
    base['job'].update(enabled=True, payload_mode='synthetic',
                       synthetic_payload_bytes=65536,
                       mean_interval_s=80, deadline_s=230)
    base['job'].pop('trial_destination', None)
    base['transport']['enabled'] = True
    base['transport'].pop('test_contention_after_accept', None)
    base['transport'].pop('test_contention_jpeg_path', None)
    base['transport'].pop('test_image_ack_delay_s', None)
    base['radio'].update(enabled=True, auto_form_initial_group=True,
                         mode='private', p2p_device='p2p-dev-wlan0',
                         frequency_mhz=5200, discovery_mode='channel_hint',
                         go_sd_holdoff_s=160, sd_find_period_s=15,
                         sd_timeout_s=40, sd_find_window_s=None,
                         sd_initiator_id=None)
    if USE_DEFAULT_TX_POWER:
        base['radio'].pop('tx_power_dbm', None)
    base['features'].update(mobility=False, move=True, role_change=False)
    base['safety']['restore_audit_path'] = '~/DPGR_TB4/state/f2-3-restore-audit.json'
    base['safety']['motion_verified'] = False
    result = {}
    for rid in NODES:
        node = yaml.safe_load(yaml.safe_dump(base))
        result[rid] = yaml.safe_dump(node, sort_keys=False)
    return result


def robots_text():
    data = yaml.safe_load((ROOT / 'config/robots.yaml').read_text())
    for robot in data['robots']:
        rid = robot['robot_id']
        if rid in ('R1', 'R2'):
            robot['initial_role'] = 'GO'
            robot.pop('initial_go_id', None)
        else:
            robot['initial_role'] = 'CLIENT'
            robot['initial_go_id'] = 'R2' if rid == 'R5' else 'R1'
    return yaml.safe_dump(data, sort_keys=False)


def audit_local(args):
    run_dir = args.logs_root.resolve() / args.run_id
    result = audit_five(run_dir, require_five=True)
    (run_dir / 'f2-4-stationary-audit.json').write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps({key: result[key] for key in
                      ('run_id', 'passed', 'issues', 'coverage', 'sd',
                       'images', 'moves')}, indent=2, ensure_ascii=False))
    return 0 if result['passed'] else 2


def use_profile():
    # Keep the tested F2.3 baseline/hash/restore/collection pipeline intact.
    f23.NODES = NODES
    f23.ROBOTS = ROBOTS
    f23.runtimes = runtimes
    f23.robots_text = robots_text
    f23.audit_local = audit_local


def dispatch(args):
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    report = {'run_id': args.run_id, 'robots': {}, 'duration_s': args.duration_s,
              'profile': 'five_stationary_dpgr_move'}
    # Every SSH-independent restore is armed and confirmed before any radio
    # worker starts. The stagger also avoids two clients joining R1 at once.
    for rid in NODES:
        ip = ROBOTS[rid]['ip']
        unit = f'dpgr-f24-{rid.lower()}-restore-{args.run_id[-6:]}'
        baseline = f'/home/ubuntu/DPGR_TB4/state/{args.run_id}-{rid}.json'
        armed = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={args.duration_s+150}s',
            '--timer-property=AccuracySec=1s', '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py',
            baseline], timeout=30)
        active = remote(ip, password, 'systemctl is-active ' + unit + '.timer')
        report['robots'][rid] = {'restore_armed': armed, 'restore_active': active}
        if armed['rc'] != 0 or active['rc'] != 0 or 'active' not in active['out']:
            (args.out / f'dispatch-{args.run_id}.json').write_text(
                json.dumps(report, indent=2) + '\n')
            raise RuntimeError(f'{rid}: independent restore not armed')
        print(rid, 'restore armed', flush=True)
    for rid, delay in (('R1', 10), ('R2', 12), ('R4', 35),
                       ('R5', 45), ('R3', 105)):
        ip = ROBOTS[rid]['ip']
        unit = f'dpgr-f24-{rid.lower()}-worker-{args.run_id[-6:]}'
        armed = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={delay}s', '--timer-property=AccuracySec=1s',
            f'--property=TimeoutStartSec={args.duration_s+110}s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_agent_worker.py',
            rid, args.run_id], timeout=30)
        report['robots'][rid]['worker_armed'] = armed
        if armed['rc'] != 0:
            (args.out / f'dispatch-{args.run_id}.json').write_text(
                json.dumps(report, indent=2) + '\n')
            raise RuntimeError(f'{rid}: worker not armed')
        print(rid, 'worker armed', flush=True)
    (args.out / f'dispatch-{args.run_id}.json').write_text(
        json.dumps(report, indent=2) + '\n')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'dispatch', 'collect', 'audit'):
        cmd = sub.add_parser(name)
        cmd.add_argument('--run-id', required=True)
        if name in ('prepare', 'dispatch'):
            cmd.add_argument('--duration-s', type=int, default=500)
            cmd.add_argument('--out', type=Path,
                             default=ROOT / 'evidence/five_static_20261122')
            cmd.add_argument('--default-tx-power', action='store_true',
                             help='use the radio current/default power for this bounded run')
        else:
            cmd.add_argument('--logs-root', type=Path,
                             default=ROOT / 'evidence/five_static_20261122')
    args = p.parse_args()
    global USE_DEFAULT_TX_POWER
    if args.command in ('prepare', 'dispatch'):
        USE_DEFAULT_TX_POWER = args.default_tx_power
    args.mode = 'move'
    use_profile()
    if args.command == 'prepare':
        f23.prepare(args)
    elif args.command == 'dispatch':
        dispatch(args)
    elif args.command == 'collect':
        raise SystemExit(f23.collect(args))
    else:
        raise SystemExit(audit_local(args))


if __name__ == '__main__':
    main()
