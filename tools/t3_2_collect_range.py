#!/usr/bin/env python3
"""Collect and audit a bounded R1/R2 TX-power WFD range smoke trial."""
import argparse
import getpass
import hashlib
import json
from pathlib import Path

from f1_4_pi_parity_trial import OPTS, auth

ROOT = Path(__file__).resolve().parents[1]
NODES = (('R1', '10.11.57.171', 'r1-go'),
         ('R2', '10.11.57.172', 'r2-client'))
FILES = ('session.log', 'summary.json', 'restore.json', 'phase_trace.json',
         'evidence.json')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('run_id')
    p.add_argument('--out', type=Path, default=ROOT / 'runs/t32_r1r2_range_20261128')
    args = p.parse_args()
    if not args.run_id.startswith('tb4-t32-range-'):
        p.error('Unexpected run ID')
    password = getpass.getpass('SSH password: ')
    args.out.mkdir(parents=True, exist_ok=True)
    report = {'run_id': args.run_id,
              'reported_positions_m': {'R1': [-3.0, 0.0], 'R2': [-7.5, 10.2]},
              'estimated_separation_m': round((4.5 ** 2 + 10.2 ** 2) ** 0.5, 3),
              'nodes': {}}
    for rid, ip, node in NODES:
        folder = args.out / args.run_id / node
        folder.mkdir(parents=True, exist_ok=True)
        source = f'/home/ubuntu/DPGR_TB4/runs/pi_wfd_verify/{args.run_id}/{node}'
        copied = {}
        for filename in FILES:
            rc, output = auth(['scp', *OPTS, f'ubuntu@{ip}:{source}/{filename}',
                               str(folder / filename)], password, timeout=40)
            copied[filename] = rc == 0
            if rc and filename in ('session.log', 'summary.json', 'restore.json'):
                print(rid, filename, 'missing', output[-150:], flush=True)
        events = []
        if copied['session.log']:
            events = [json.loads(line) for line in (folder / 'session.log').read_text().splitlines()
                      if line.strip()]
        key_events = [row for row in events if row.get('event') in (
            'TX_POWER_APPLIED', 'TX_POWER_RESTORED', 'GROUP_STARTED',
            'INITIAL_PEER_ASSOCIATED', 'IP_READY', 'DATA_STABLE',
            'RESTORE_VERIFIED', 'WORKER_ERROR')]
        summary = json.loads((folder / 'summary.json').read_text()) if copied['summary.json'] else {}
        restore = json.loads((folder / 'restore.json').read_text()) if copied['restore.json'] else {}
        power_applied = any(e['event'] == 'TX_POWER_APPLIED' and
                            abs(e.get('observed_dbm', -100) - 24) < 0.11 for e in key_events)
        power_restored = any(e['event'] == 'TX_POWER_RESTORED' and
                             abs(e.get('observed_dbm', -100) - e.get('expected_dbm', 100)) < 0.11
                             for e in key_events)
        file_hashes = {name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
                       for name in FILES if copied[name]}
        report['nodes'][rid] = {
            'files': copied, 'sha256': file_hashes, 'summary': summary,
            'restore': restore, 'key_events': key_events,
            'passed': summary.get('status') == 'passed' and
                      restore.get('verified') is True and power_applied and power_restored}
        print(rid, 'PASS' if report['nodes'][rid]['passed'] else 'INCOMPLETE',
              summary.get('status'), restore.get('verified'),
              'tx24=', power_applied, 'tx_restore=', power_restored, flush=True)
    report['passed'] = all(r['passed'] for r in report['nodes'].values())
    output = args.out / args.run_id / 'range-audit.json'
    output.write_text(json.dumps(report, indent=2) + '\n')
    print('AUDIT', output, 'PASS' if report['passed'] else 'INCOMPLETE', flush=True)
    raise SystemExit(0 if report['passed'] else 2)


if __name__ == '__main__':
    main()
