#!/usr/bin/env python3
"""Read-only status of the bounded R1/R5 WFD trial."""
import getpass
from f1_4_remote import python_remote

SOURCE = r'''
import json,pathlib
b=pathlib.Path.home()/'DPGR_TB4'; run='f1-wfd-20261119c'
f=next((b/'logs'/run).glob('R*/events.jsonl'))
for x in f.read_text().splitlines():
 d=json.loads(x)
 print(d['seq'],d['event'],str({k:v for k,v in d.items() if k not in ('schema_version','run_id','robot_id','seq','utc_ns','monotonic_ns')})[:350])
for f in sorted((b/'state').glob(run+'*.restore.json')):
 d=json.loads(f.read_text())
 print('RESTORE',d['robot_id'],d['passed'],d.get('new_p2p_interfaces_remaining'))
'''

if __name__ == '__main__':
    password = getpass.getpass('SSH password: ')
    for ip in ('10.11.57.171', '10.11.57.175'):
        result = python_remote(ip, password, SOURCE)
        print(ip, result['rc'], result['out'], flush=True)
