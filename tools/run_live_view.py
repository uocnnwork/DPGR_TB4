#!/usr/bin/env python3
"""Dispatch the two-robot WFD live view; WFD stays up until reboot/stop.

The agent's existing private-radio restore timer is retained as a failure
fallback. It is removed only after the operator verifies the browser stream.
"""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time

import yaml

import f2_3_trial as base
from f1_4_remote import python_remote, sudo_remote
from run_wfd_scenario import assert_camera, deploy_and_build

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / 'runs' / 'live_view'
NODES = ('R2', 'R5')


def runtimes(duration):
    raw = yaml.safe_load((ROOT / 'config/runtime.yaml').read_text())
    raw['run_duration_s'] = duration
    raw['transport']['enabled'] = False
    raw['radio'].update(enabled=True, auto_form_initial_group=True,
                        mode='private', p2p_device='p2p-dev-wlan0',
                        frequency_mhz=5200, discovery_mode='channel_hint',
                        go_sd_holdoff_s=duration + 60,
                        sd_find_period_s=duration + 60)
    raw['features'].update(mobility=False, move=False, role_change=False,
                           relay=False)
    raw['safety'].update(restore_audit_path='~/DPGR_TB4/state/f2-3-restore-audit.json',
                         motion_verified=False)
    raw['job']['enabled'] = False
    return {'R2': yaml.safe_dump(raw, sort_keys=False),
            'R5': yaml.safe_dump(raw, sort_keys=False)}


def robots_text():
    data = yaml.safe_load((ROOT / 'config/robots.yaml').read_text())
    for row in data['robots']:
        if row['robot_id'] == 'R2':
            row['initial_role'] = 'GO'
            row.pop('initial_go_id', None)
        elif row['robot_id'] == 'R5':
            row['initial_role'] = 'CLIENT'
            row['initial_go_id'] = 'R2'
    return yaml.safe_dump(data, sort_keys=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run-id')
    p.add_argument('--duration-s', type=int, default=1800)
    p.add_argument('--skip-deploy', action='store_true')
    a = p.parse_args()
    if not 120 <= a.duration_s <= 86400:
        p.error('duration must be 120..86400 seconds')
    run_id = a.run_id or 'wfd-live-' + time.strftime('%Y%m%d-%H%M%S')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', run_id):
        p.error('invalid run ID')
    folder = RUNS / run_id
    folder.mkdir(parents=True, exist_ok=False)
    password = getpass.getpass('SSH/sudo password for TurtleBot 4: ')
    os.environ['DPGR_SSH_PASSWORD'] = password
    try:
        if not a.skip_deploy:
            deploy_and_build(password, NODES, folder)
        assert_camera(password, folder)
        token = secrets.token_hex(16)
        info_file = folder / 'laptop-p2p.json'
        info_file.write_text(json.dumps({'join_method': 'Wi-Fi Direct P2P_CONNECT pbc join',
                                         'go_device_name': 'DPGR-' + hashlib.sha256(
                                             (run_id + ':R2').encode()).hexdigest()[:16],
                                         'laptop_ip': '10.77.1.100/24',
                                         'url': 'http://10.77.1.1:8088/'}, indent=2) + '\n')
        base.NODES = NODES
        base.runtimes = lambda duration, mode: runtimes(duration)
        base.robots_text = robots_text
        a.run_id = run_id
        a.mode = 'live_view'
        a.out = RUNS
        a.logs_root = RUNS
        base.prepare(a)
        result = {'run_id': run_id, 'robots': {}, 'laptop_p2p_info': str(info_file)}
        for rid in NODES:
            ip = base.ROBOTS[rid]['ip']
            setup = '''import os,pathlib
base=pathlib.Path('/home/ubuntu/DPGR_TB4')
cfg=base/'config'/''' + repr(run_id + '-' + rid + '.yaml') + '''
cfg.chmod(0o600)
token=base/'state/live-view-token'
token.write_text(''' + repr(token) + '''+'\\n')
token.chmod(0o600)
print('live view staging ready')'''
            staged = python_remote(ip, password, setup, timeout=20)
            if staged['rc'] != 0:
                raise RuntimeError(f'{rid}: token staging failed: {staged["out"][-200:]}')
            unit = f'dpgr-live-{rid.lower()}-{hashlib.sha256(run_id.encode()).hexdigest()[:8]}'
            stream = sudo_remote(ip, password, [
                'systemd-run', '--collect', '--unit=' + unit + '-stream',
                '--property=User=ubuntu', '--property=Environment=HOME=/home/ubuntu',
                '/bin/bash', '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/live_view_start.sh',
                'go' if rid == 'R2' else 'client'], timeout=20)
            if stream['rc'] != 0:
                raise RuntimeError(f'{rid}: stream service failed: {stream["out"][-200:]}')
            result['robots'][rid] = {'stream_unit': unit + '-stream'}
        for rid, delay in [('R2', 10), ('R5', 35)]:
            ip = base.ROBOTS[rid]['ip']
            unit = f'dpgr-live-{rid.lower()}-{hashlib.sha256(run_id.encode()).hexdigest()[:8]}'
            started = sudo_remote(ip, password, [
                'systemd-run', '--collect', '--unit=' + unit + '-worker',
                f'--on-active={delay}s', '--timer-property=AccuracySec=1s',
                f'--property=TimeoutStartSec={a.duration_s+90}s',
                '/usr/bin/python3',
                '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_agent_worker.py',
                rid, run_id], timeout=20)
            if started['rc'] != 0:
                raise RuntimeError(f'{rid}: WFD worker failed: {started["out"][-200:]}')
            result['robots'][rid]['worker_unit'] = unit + '-worker'
        (folder / 'dispatch.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result, indent=2), flush=True)
        print('Join laptop as a Wi-Fi Direct P2P Client using the GO device address;',
              'do not join the DIRECT-* SSID as a legacy Wi-Fi station.', flush=True)
        print('Live view: http://10.77.1.1:8088/', flush=True)
        print('Development fallback restores management at duration+60 s;',
              'cancel it via WFD SSH after verified live view if desired.', flush=True)
    finally:
        os.environ.pop('DPGR_SSH_PASSWORD', None)


if __name__ == '__main__':
    main()
