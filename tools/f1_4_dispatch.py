#!/usr/bin/env python3
"""Arm independent restore first, then launch bounded R1/R5 agent workers."""
import argparse
import json
from pathlib import Path
from f1_4_remote import remote, sudo_remote, password_prompt

ROOT = Path(__file__).resolve().parents[1]
RUN = 'f1-wfd-20261119c'
ROBOTS = [('10.11.57.171', 'R1', 12), ('10.11.57.175', 'R5', 18)]

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    results = {}
    for ip, rid, _delay in ROBOTS:
        unit = f'dpgr-f14-{rid.lower()}-restore-live-c'
        baseline = f'/home/ubuntu/DPGR_TB4/state/{RUN}-{rid}.json'
        result = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            '--on-active=110s', '--timer-property=AccuracySec=1s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py', baseline])
        results[f'{rid}_restore_armed'] = result
        if result['rc'] != 0:
            raise RuntimeError(f'{rid}: cannot arm restore: {result["out"][-300:]}')
        state = remote(ip, password, 'systemctl is-active ' + unit + '.timer')
        results[f'{rid}_restore_active'] = state
        if state['rc'] != 0 or 'active' not in state['out']:
            raise RuntimeError(f'{rid}: restore timer not active')
    for ip, rid, delay in ROBOTS:
        unit = f'dpgr-f14-{rid.lower()}-worker-live-c'
        result = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=' + unit,
            '--on-active=' + str(delay) + 's',
            '--timer-property=AccuracySec=1s', '--property=User=ubuntu',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_agent_worker.py',
            rid, RUN])
        results[f'{rid}_worker_armed'] = result
        if result['rc'] != 0:
            raise RuntimeError(f'{rid}: cannot arm worker: {result["out"][-300:]}')
    (args.out / 'dispatch.json').write_text(json.dumps(results, indent=2) + '\n')
    print('R1/R5 restore timers and workers armed for', RUN)

if __name__ == '__main__':
    main()
