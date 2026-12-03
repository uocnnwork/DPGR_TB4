#!/usr/bin/env python3
"""Collect persistent same-GO rejoin proof and per-phase latency table."""
import argparse
import csv
import getpass
import hashlib
import json
from pathlib import Path
import sys

PROJECT = Path('/home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4')
sys.path.insert(0, str(PROJECT / 'tools'))
from f1_4_pi_parity_trial import OPTS, auth

parser = argparse.ArgumentParser()
parser.add_argument('run')
parser.add_argument('--pair', choices=('R1R2', 'R4R5'), default='R4R5')
parser.add_argument('--frequency-mhz', type=int, default=5200)
args = parser.parse_args()
RUN = args.run
OUT = PROJECT / 'runs' / ('calibration_persistent_rejoin_r1_r2' if args.pair == 'R1R2' else 'calibration_persistent_rejoin_r4_r5') / RUN
NODES = ([('R1', '10.11.57.171', 'r1-go'), ('R2', '10.11.57.172', 'r2-client')]
         if args.pair == 'R1R2' else
         [('R4', '10.11.57.174', 'r4-go'), ('R5', '10.11.57.175', 'r5-client')])
client_id = NODES[1][0]
FILES = ('session.log', 'summary.json', 'restore.json', 'evidence.json',
         'phase-trace.jsonl', 'manifest.json')
password = getpass.getpass('SSH password: ')
OUT.mkdir(parents=True, exist_ok=True)
report = {'run_id': RUN, 'protocol': f'persistent GO, initial PBC then same-GO invitation rejoin, {args.frequency_mhz} MHz, 24 dBm',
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
    intervals = {
      'first_join_request_to_group_s': delta('JOIN_REQUESTED','GROUP_STARTED') if robot==client_id else None,
      'first_start_to_udp_stable_s': delta('EXPERIMENT_START','UDP_STABLE'),
      'rejoin_start_to_group_s': delta('PERSISTENT_REJOIN_START','REJOIN_GROUP_STARTED'),
      'rejoin_start_to_data_s': delta('PERSISTENT_REJOIN_START','PERSISTENT_DATA_RESUMED'),
      'rejoin_start_to_invite_request_s': delta('PERSISTENT_REJOIN_START','PERSISTENT_INVITATION_REQUESTED'),
      'invite_request_to_group_s': delta('PERSISTENT_INVITATION_REQUESTED','REJOIN_GROUP_STARTED'),
      'group_to_data_s': delta('REJOIN_GROUP_STARTED','PERSISTENT_DATA_RESUMED')}
    report['nodes'][robot] = {
      'copied':copied, 'complete':True, 'status':summary.get('status'),
      'restore_verified':restore.get('verified'), 'intervals_s':intervals,
      'persistent_rejoin':summary.get('persistent_rejoin'),
      'event_utc':{k:first[k]['utc'] for k in ('EXPERIMENT_START','JOIN_REQUESTED','GROUP_STARTED','UDP_STABLE','PERSISTENT_REJOIN_START','PERSISTENT_INVITATION_REQUESTED','REJOIN_GROUP_STARTED','PERSISTENT_DATA_RESUMED','RESTORE_VERIFIED','EXPERIMENT_FAILED') if k in first},
      'sha256':{name:hashlib.sha256((dest/name).read_bytes()).hexdigest() for name in FILES if copied[name]},
      'summary':summary}
    rows.append({'run_id':RUN,'robot':robot,'role':'GO' if robot==NODES[0][0] else 'Client',
                 'status':summary.get('status'), 'restore_verified':restore.get('verified'), **intervals})
with (OUT/'measurements.csv').open('w',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=['run_id','robot','role','status','restore_verified']+
        sorted({k for row in rows for k in row if k.endswith('_s')}))
    writer.writeheader()
    writer.writerows(rows)
(OUT/'collection.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
print(json.dumps({'out':str(OUT),'nodes':{k:{'status':v.get('status'), 'restore_verified':v.get('restore_verified'), 'intervals_s':v.get('intervals_s'), 'persistent_rejoin':v.get('persistent_rejoin')} for k,v in report['nodes'].items()}},indent=2))
