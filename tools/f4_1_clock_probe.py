#!/usr/bin/env python3
"""Bound robot UTC offset against the collecting host using SSH round trips."""
import argparse
import json
from pathlib import Path
import time

from f1_4_remote import password_prompt, python_remote


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--samples', type=int, default=3)
    args = p.parse_args()
    password = password_prompt()
    report = {'method': 'remote UTC sampled between local send/receive; '
                        'offset uncertainty bounded by half SSH round trip',
              'robots': {}}
    source = ('import json,time,subprocess; '
              'p=subprocess.run(["timedatectl","show","-p","NTPSynchronized"],'
              'capture_output=True,text=True,timeout=3); '
              'print(json.dumps({"utc_ns":time.time_ns(),'
              '"mono_ns":time.monotonic_ns(),"ntp":p.stdout.strip()}))')
    for i in range(1, 6):
        rid = f'R{i}'
        samples = []
        for _ in range(args.samples):
            sent = time.time_ns()
            response = python_remote(f'10.11.57.{170+i}', password, source, timeout=20)
            received = time.time_ns()
            if response['rc']:
                raise RuntimeError(rid + ': ' + response['out'][-250:])
            remote = json.loads(response['out'].strip().splitlines()[-1])
            samples.append({'local_send_ns': sent, 'local_receive_ns': received,
                            'remote_utc_ns': remote['utc_ns'],
                            'remote_mono_ns': remote['mono_ns'],
                            'offset_ns': remote['utc_ns'] - (sent + received) // 2,
                            'uncertainty_ns': (received - sent) // 2,
                            'ntp': remote['ntp']})
        best = min(samples, key=lambda s: s['uncertainty_ns'])
        report['robots'][rid] = {'best': best, 'samples': samples}
        print(json.dumps({'robot_id': rid,
                          'offset_s': round(best['offset_ns'] / 1e9, 3),
                          'uncertainty_s': round(best['uncertainty_ns'] / 1e9, 3),
                          'ntp': best['ntp']}), flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
