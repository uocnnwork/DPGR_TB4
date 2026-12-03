#!/usr/bin/env python3
"""Bounded, stationary R2 GO / R1 client WFD power and link probe.

Uses the existing F2.3 identity, code-hash, private-radio and restore guards.
No camera, robot motion, or changes outside the DPGR project are required.
"""
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import time
from types import SimpleNamespace

import yaml

import f2_3_trial as base
from f1_4_remote import remote, sudo_remote

ROOT = Path(__file__).resolve().parents[1]
NODES = ('R2', 'R1')


def runtimes(duration_s, power_dbm):
    raw = yaml.safe_load((ROOT / 'config/runtime.yaml').read_text())
    raw['run_duration_s'] = duration_s
    raw['radio'].update(enabled=True, auto_form_initial_group=True,
                        mode='private', p2p_device='p2p-dev-wlan0',
                        frequency_mhz=5200, discovery_mode='channel_hint',
                        tx_power_dbm=power_dbm,
                        go_sd_holdoff_s=duration_s + 20,
                        sd_find_period_s=duration_s + 20)
    raw['transport']['enabled'] = True
    raw['job']['enabled'] = False
    raw['features'].update(mobility=False, move=False, role_change=False,
                           relay=False)
    raw['safety'].update(restore_audit_path='~/DPGR_TB4/state/f2-3-restore-audit.json',
                         motion_verified=False)
    text = yaml.safe_dump(raw, sort_keys=False)
    return {rid: text for rid in NODES}


def robots_text():
    data = yaml.safe_load((ROOT / 'config/robots.yaml').read_text())
    for row in data['robots']:
        if row['robot_id'] == 'R2':
            row['initial_role'] = 'GO'
            row.pop('initial_go_id', None)
        elif row['robot_id'] == 'R1':
            row['initial_role'] = 'CLIENT'
            row['initial_go_id'] = 'R2'
        elif row.get('initial_role') == 'CLIENT' and row.get('initial_go_id') == 'R1':
            # Settings validates the complete roster, including idle robots.
            row['initial_go_id'] = 'R2'
    return yaml.safe_dump(data, sort_keys=False)


def dispatch(run_id, duration_s, password, folder, post_join_zero=False):
    # Arm independent restore for both robots before starting either worker.
    for rid in NODES:
        ip = base.ROBOTS[rid]['ip']
        unit = f'dpgr-low-{rid.lower()}-restore-{run_id[-6:]}'
        baseline = f'/home/ubuntu/DPGR_TB4/state/{run_id}-{rid}.json'
        result = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={duration_s + 100}s',
            '--timer-property=AccuracySec=1s', '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py',
            baseline], timeout=30)
        active = remote(ip, password, 'systemctl is-active ' + unit + '.timer')
        if result['rc'] or active['rc'] or 'active' not in active['out']:
            raise RuntimeError(f'{rid}: restore timer not armed: {result["out"][-250:]}')
        print(rid, 'restore timer armed', flush=True)
    for rid, delay in (('R2', 5), ('R1', 20)):
        ip = base.ROBOTS[rid]['ip']
        unit = f'dpgr-low-{rid.lower()}-worker-{run_id[-6:]}'
        result = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            f'--on-active={delay}s', '--timer-property=AccuracySec=1s',
            f'--property=TimeoutStartSec={duration_s + 60}s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_agent_worker.py',
            rid, run_id], timeout=30)
        if result['rc']:
            raise RuntimeError(f'{rid}: worker timer not armed: {result["out"][-250:]}')
        print(rid, 'worker armed', flush=True)
    if post_join_zero:
        # Linux iw accepts nonnegative mBm. Test 0 dBm after the verified
        # 1 dBm enrolment without changing the project's production validator.
        # This isolates link maintenance at 0 dBm; it does not test joining at 0.
        for rid in NODES:
            ip = base.ROBOTS[rid]['ip']
            output = f'/home/ubuntu/DPGR_TB4/logs/{run_id}/zero-power-{rid}.txt'
            command = (f'mkdir -p /home/ubuntu/DPGR_TB4/logs/{run_id}; '
                       f'(iw phy phy0 set txpower fixed 0; '
                       f'iw dev p2p-wlan0-0 info) > {output} 2>&1')
            result = sudo_remote(ip, password, [
                'systemd-run', '--collect',
                '--unit=' + f'dpgr-low-{rid.lower()}-zero-{run_id[-6:]}',
                '--on-active=55s', '--timer-property=AccuracySec=1s',
                '/bin/bash', '-lc', command], timeout=30)
            if result['rc']:
                raise RuntimeError(f'{rid}: 0 dBm probe not armed')
    # A separate timer samples the actual WFD interface while management SSH is down.
    rid = 'R1'
    ip = base.ROBOTS[rid]['ip']
    output = f'/home/ubuntu/DPGR_TB4/logs/{run_id}/wfd-link-sample.txt'
    script = (f'ip -br addr show; '
              f'iw dev p2p-wlan0-0 info; '
              f'iw dev p2p-wlan0-0 link; '
              f'ping -I p2p-wlan0-0 -c 10 -i 0.3 -W 1 10.77.1.1')
    command = f'mkdir -p /home/ubuntu/DPGR_TB4/logs/{run_id}; '
    command += f'({script}) > {output} 2>&1'
    result = sudo_remote(ip, password, [
        'systemd-run', '--collect', '--unit=' + f'dpgr-low-r1-sample-{run_id[-6:]}',
        '--on-active=65s', '--timer-property=AccuracySec=1s',
        '/bin/bash', '-lc', command], timeout=30)
    if result['rc']:
        raise RuntimeError('WFD link sampler not armed')
    (folder / 'dispatch.json').write_text(json.dumps({'run_id': run_id,
        'duration_s': duration_s, 'sample_path': output,
        'robots': list(NODES)}, indent=2) + '\n')


def summarize(folder, run_id, power_dbm, distance_m):
    run = folder / run_id
    result = {'run_id': run_id, 'requested_power_dbm': power_dbm,
              'distance_m': distance_m, 'robots': {}, 'link_sample': None}
    for rid in NODES:
        path = run / rid / 'events.jsonl'
        if not path.exists():
            result['robots'][rid] = {'events_missing': True}
            continue
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        def first(event):
            return next((row for row in rows if row['event'] == event), None)
        power = first('WFD_TX_POWER_APPLIED')
        group_power = first('WFD_GROUP_TX_POWER_CONFIRMED')
        join = first('WFD_INITIAL_JOIN_REQUESTED')
        group = first('WFD_GROUP_STARTED')
        result['robots'][rid] = {
            'power': power, 'group_power': group_power,
            'group_started': group is not None,
            'join_to_group_s': round((group['monotonic_ns'] - join['monotonic_ns']) / 1e9, 3)
                if join and group else None,
            'status_rx': sum(row['event'] == 'STATUS_RX' for row in rows),
            'status_tx': sum(row['event'] == 'WFD_SOCKET_TX' and
                             row.get('message_type') == 'STATUS' for row in rows),
            'errors': [row['event'] for row in rows if row['event'].endswith('ERROR') or
                       row['event'].endswith('FAILED')][:20]}
        for key in ('power', 'group_power'):
            if result['robots'][rid][key]:
                result['robots'][rid][key] = {
                    field: result['robots'][rid][key].get(field)
                    for field in ('requested_dbm', 'observed_dbm')}
    sample = run / 'wfd-link-sample.txt'
    if sample.exists():
        result['link_sample'] = sample.read_text(errors='replace')[-4000:]
    (run / 'power-summary.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', default='wfd-low1-' + time.strftime('%Y%m%d-%H%M%S'))
    parser.add_argument('--power-dbm', type=int, default=1)
    parser.add_argument('--distance-m', type=float, default=None,
                        help='measured physical distance; omit if unknown')
    parser.add_argument('--duration-s', type=int, default=100)
    parser.add_argument('--post-join-zero', action='store_true',
                        help='after 1 dBm joining, try 0 dBm on both WFD radios')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', args.run_id):
        parser.error('unsafe run ID')
    if not 1 <= args.power_dbm <= 30 or not 85 <= args.duration_s <= 180:
        parser.error('power must be 1..30 dBm and duration 85..180 s')
    folder = ROOT / 'runs' / 'wfd_power_range'
    folder.mkdir(parents=True, exist_ok=True)
    password = getpass.getpass('SSH/sudo password for TurtleBot 4: ')
    os.environ['DPGR_SSH_PASSWORD'] = password
    base.NODES = NODES
    base.runtimes = lambda duration, mode: runtimes(duration, args.power_dbm)
    base.robots_text = robots_text
    run_args = SimpleNamespace(run_id=args.run_id, duration_s=args.duration_s,
                               mode='low_power', out=folder, logs_root=folder)
    try:
        base.prepare(run_args)
        dispatch(args.run_id, args.duration_s, password, folder,
                 post_join_zero=args.post_join_zero)
        print('WFD trial running; waiting for independent restore', flush=True)
        time.sleep(args.duration_s + 50)
        # The independent restore timer fires later than agent shutdown. Wait
        # for its actual proof rather than treating regained SSH as completion.
        proof_ready = False
        for _ in range(12):
            proofs = []
            for rid in NODES:
                ip = base.ROBOTS[rid]['ip']
                check = remote(ip, password,
                    f'test -f /home/ubuntu/DPGR_TB4/state/{args.run_id}-{rid}.restore.json',
                    timeout=15)
                proofs.append(check['rc'] == 0)
            if all(proofs):
                proof_ready = True
                break
            time.sleep(10)
        if not proof_ready:
            raise RuntimeError('restore proof not available on both robots')
        # Reuse F2.3 hash-verified collection with a minimal no-camera audit.
        base.audit_local = lambda _: 0
        base.collect(run_args)
        collection = json.loads((folder / args.run_id / 'collection-audit.json').read_text())
        if not collection.get('complete'):
            raise RuntimeError('WFD run logs missing or restore/hash audit incomplete')
        sample = remote(base.ROBOTS['R1']['ip'], password,
                        f'cat /home/ubuntu/DPGR_TB4/logs/{args.run_id}/wfd-link-sample.txt',
                        timeout=20)
        if sample['rc'] == 0:
            (folder / args.run_id / 'wfd-link-sample.txt').write_text(sample['out'])
        if args.post_join_zero:
            for rid in NODES:
                zero = remote(base.ROBOTS[rid]['ip'], password,
                    f'cat /home/ubuntu/DPGR_TB4/logs/{args.run_id}/zero-power-{rid}.txt',
                    timeout=20)
                if zero['rc'] == 0:
                    (folder / args.run_id / f'zero-power-{rid}.txt').write_text(zero['out'])
        result = summarize(folder, args.run_id, args.power_dbm, args.distance_m)
        print(json.dumps(result, indent=2), flush=True)
    finally:
        os.environ.pop('DPGR_SSH_PASSWORD', None)


if __name__ == '__main__':
    main()
