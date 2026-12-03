#!/usr/bin/env python3
"""Collect one R1 GO / R2 Client cold WFD join with raw evidence."""
import csv
import getpass
import hashlib
import json
from pathlib import Path
import sys

PROJECT = Path('/home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4')
sys.path.insert(0, str(PROJECT / 'tools'))
from f1_4_pi_parity_trial import OPTS, auth

RUN = sys.argv[1]
OUT = PROJECT / 'runs' / 'calibration_initial_join_r1_r2' / RUN
NODES = [('R1', '10.11.57.171', 'r1-go'), ('R2', '10.11.57.172', 'r2-client')]
FILES = ('session.log', 'summary.json', 'restore.json', 'evidence.json',
         'phase-trace.jsonl', 'phase_trace.json', 'manifest.json')
password = getpass.getpass('SSH password: ')
OUT.mkdir(parents=True, exist_ok=True)
report = {'run_id': RUN, 'protocol': 'fresh GO + WPS PBC client, 5200 MHz, 24 dBm',
          'nodes': {}, 'measurement_definition': 'monotonic local host observation times'}
rows = []
for robot, ip, node in NODES:
    dest = OUT / node
    dest.mkdir(exist_ok=True)
    source = f'/home/ubuntu/DPGR_TB4/runs/pi_wfd_verify/{RUN}/{node}'
    copied = {}
    for name in FILES:
        rc, _ = auth(['scp', *OPTS, f'ubuntu@{ip}:{source}/{name}', str(dest / name)], password, timeout=35)
        copied[name] = rc == 0
    if not all(copied[n] for n in ('session.log','summary.json','restore.json')):
        report['nodes'][robot] = {'copied':copied, 'complete':False}
        continue
    events = [json.loads(line) for line in (dest/'session.log').read_text().splitlines() if line.strip()]
    summary = json.loads((dest/'summary.json').read_text())
    restore = json.loads((dest/'restore.json').read_text())
    first = {}
    for e in events:
        first.setdefault(e['event'], e)
    def delta(a,b):
        if a not in first or b not in first:
            return None
        return round((first[b]['mono_ns']-first[a]['mono_ns'])/1e9, 3)
    if robot == 'R1':
        intervals = {
          'go_create_to_group_s': delta('F2_GO_CREATE_REQUESTED','GROUP_STARTED'),
          'go_create_to_ip_s': delta('F2_GO_CREATE_REQUESTED','IP_READY'),
          'go_create_to_udp_stable_s': delta('F2_GO_CREATE_REQUESTED','UDP_STABLE')}
    else:
        intervals = {
          'attempt_to_join_request_s': delta('F2_ATTEMPT_START','F2_JOIN_REQUESTED'),
          'join_request_to_group_s': delta('F2_JOIN_REQUESTED','GROUP_STARTED'),
          'join_request_to_ip_s': delta('F2_JOIN_REQUESTED','IP_READY'),
          'join_request_to_udp_stable_s': delta('F2_JOIN_REQUESTED','UDP_STABLE'),
          'group_to_ip_s': delta('GROUP_STARTED','IP_READY'),
          'ip_to_udp_stable_s': delta('IP_READY','UDP_STABLE'),
          'attempt_to_udp_stable_s': delta('F2_ATTEMPT_START','UDP_STABLE')}
    report['nodes'][robot] = {
      'copied':copied, 'complete':True, 'status':summary.get('status'),
      'restore_verified':restore.get('verified'), 'intervals_s':intervals,
      'event_utc':{k:first[k]['utc'] for k in ('F2_ATTEMPT_START','F2_GO_CREATE_REQUESTED','F2_JOIN_REQUESTED','GROUP_STARTED','IP_READY','UDP_STABLE','RESTORE_VERIFIED') if k in first},
      'sha256':{name:hashlib.sha256((dest/name).read_bytes()).hexdigest() for name in FILES if copied[name]},
      'summary':summary}
    rows.append({'run_id':RUN,'robot':robot,'role':'GO' if robot=='R1' else 'Client',
                 'status':summary.get('status'), 'restore_verified':restore.get('verified'), **intervals})
with (OUT/'measurements.csv').open('w',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=['run_id','robot','role','status','restore_verified']+
        sorted({k for row in rows for k in row if k.endswith('_s')}))
    writer.writeheader()
    writer.writerows(rows)
(OUT/'collection.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
print(json.dumps({'out':str(OUT),'nodes':{k:{'status':v.get('status'), 'restore_verified':v.get('restore_verified'), 'intervals_s':v.get('intervals_s')} for k,v in report['nodes'].items()}},indent=2))
