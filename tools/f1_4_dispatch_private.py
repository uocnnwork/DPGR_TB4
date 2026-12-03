#!/usr/bin/env python3
"""Start a bounded GO/client pair; each agent arms independent WFD restore."""
import argparse
import json
from pathlib import Path
from f1_4_remote import sudo_remote, password_prompt

WORKER = '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_agent_worker.py'


def main():
    p = argparse.ArgumentParser()
    p.add_argument('run_id')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--pair', choices=('r1r5', 'r2r5', 'r2r1', 'r5r1', 'r2r1r5'), default='r1r5')
    p.add_argument('--staggered', action='store_true',
                   help='for r2r1r5, start GO then R5 then R1 to avoid parallel WPS')
    p.add_argument('--r1-first', action='store_true',
                   help='with --staggered, enrol R1 before R5')
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    results = {}
    pairs = {'r1r5': [('10.11.57.171', 'R1'), ('10.11.57.175', 'R5')],
             'r2r5': [('10.11.57.172', 'R2'), ('10.11.57.175', 'R5')],
             'r2r1': [('10.11.57.172', 'R2'), ('10.11.57.171', 'R1')],
             'r5r1': [('10.11.57.175', 'R5'), ('10.11.57.171', 'R1')],
             'r2r1r5': [('10.11.57.172', 'R2'), ('10.11.57.171', 'R1'),
                        ('10.11.57.175', 'R5')]}
    if args.staggered and args.pair != 'r2r1r5':
        p.error('--staggered is only for r2r1r5')
    if args.r1_first and not args.staggered:
        p.error('--r1-first needs --staggered')
    first = ('10.11.57.171', 'R1') if args.r1_first else ('10.11.57.175', 'R5')
    second = ('10.11.57.175', 'R5') if args.r1_first else ('10.11.57.171', 'R1')
    starts = ([(('10.11.57.172', 'R2'), 25), (first, 32), (second, 65)] if args.staggered else
              [(item, 30) for item in pairs[args.pair]])
    for (ip, rid), delay in starts:
        unit = 'dpgr-private-' + args.run_id + '-' + rid.lower()
        result = sudo_remote(ip, password, [
            'systemd-run', '--quiet', '--collect', '--unit=' + unit,
            '--on-active=' + str(delay) + 's', '--timer-property=AccuracySec=1s',
            '--property=TimeoutStartSec=160s',
            '/usr/bin/python3', WORKER, rid, args.run_id], timeout=35)
        results[rid] = result
        print(rid, result['rc'], result['out'][-500:], flush=True)
        if result['rc']:
            raise RuntimeError('worker timer not armed on ' + rid)
    (args.out / 'dispatch.json').write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    main()
