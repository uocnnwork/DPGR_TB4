#!/usr/bin/env python3
"""Verify five isolated robot deployments after the T3.2 radio update."""
import getpass
import hashlib
import json
from pathlib import Path

from f1_4_remote import python_remote

ROOT = Path(__file__).resolve().parents[1]
SOURCE = r'''
import hashlib,json,pathlib,yaml
b=pathlib.Path('/home/ubuntu/DPGR_TB4')
src=b/'src/DPGR_TB4'
runtime=yaml.safe_load((src/'config/runtime.yaml').read_text())
file=src/'dpgr_tb4/private_wfd.py'
installed=list((b/'install/dpgr_tb4/lib').glob('python*/site-packages/dpgr_tb4/private_wfd.py'))
print(json.dumps({'tx_power_dbm':runtime['radio'].get('tx_power_dbm'),
                  'range_m':runtime['relay'].get('radio_range_m'),
                  'source_sha':hashlib.sha256(file.read_bytes()).hexdigest(),
                  'installed_sha':hashlib.sha256(installed[0].read_bytes()).hexdigest()
                  if len(installed)==1 else None,
                  'installed_count':len(installed)}))
'''


def main():
    password = getpass.getpass('SSH password: ')
    expected = hashlib.sha256((ROOT / 'dpgr_tb4/private_wfd.py').read_bytes()).hexdigest()
    report = {'expected_private_wfd_sha': expected, 'robots': {}}
    for index in range(1, 6):
        rid = 'R' + str(index)
        result = python_remote('10.11.57.' + str(170 + index), password, SOURCE)
        try:
            data = json.loads(result['out'].strip().splitlines()[-1])
            data['passed'] = (result['rc'] == 0 and data['tx_power_dbm'] == 1 and
                              data['range_m'] == 10 and data['source_sha'] == expected and
                              data['installed_sha'] == expected and data['installed_count'] == 1)
        except (ValueError, IndexError):
            data = {'passed': False, 'error': result['out'][-300:]}
        report['robots'][rid] = data
        print(rid, 'PASS' if data['passed'] else 'FAIL', flush=True)
    report['passed'] = all(item['passed'] for item in report['robots'].values())
    destination = ROOT / 'runs/t32_r1r2_range_20261128/deploy-audit.json'
    destination.write_text(json.dumps(report, indent=2) + '\n')
    print('AUDIT', destination, 'PASS' if report['passed'] else 'FAIL', flush=True)
    raise SystemExit(0 if report['passed'] else 2)


if __name__ == '__main__':
    main()
