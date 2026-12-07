import bisect
import collections
import csv
import json
from pathlib import Path
from statistics import median, mean
root=Path(__file__).resolve().parents[2]
files=list(root.glob('evidence/**/R*/events.jsonl'))+list(root.glob('runs/**/R*/events.jsonl'))+list(root.glob('results/**/R*/events.jsonl'))
by_robot={}
for p in files:
    es=[json.loads(line) for line in p.read_text().splitlines() if line]
    if not es:continue
    key=(es[0].get('run_id'),es[0].get('robot_id'))
    if key not in by_robot or len(es)>len(by_robot[key][0]):by_robot[key]=(es,p)
by_run=collections.defaultdict(list)
paths=collections.defaultdict(list)
for (run,robot),(es,p) in by_robot.items():
    by_run[run].extend(es);paths[run].append(str(p))
rows=[]
for run,es in by_run.items():
    es.sort(key=lambda e:e.get('utc_ns',0))
    groups=collections.defaultdict(list)
    jobs={};tx=collections.defaultdict(list);rx=collections.defaultdict(list)
    detach=collections.defaultdict(list)
    for e in es:
        kind=e.get('event');robot=e.get('robot_id');jid=e.get('job_id');t=e.get('utc_ns')
        if kind=='GROUP_OBSERVED':groups[robot].append((t,e.get('group_id')))
        elif kind=='WFD_GROUP_REMOVED':groups[robot].append((t,None))
        elif kind=='JOB_RELEASED':jobs[jid]=e
        elif kind=='IMAGE_TX':tx[jid].append(e)
        elif kind=='IMAGE_RX_VERIFIED':rx[jid].append(e)
        elif kind=='MOVE_DETACH_REQUESTED':detach[robot].append(t)
    def group_at(robot,t):
        a=groups[robot]
        i=bisect.bisect_right([x[0] for x in a],t)-1
        return a[i][1] if i>=0 else None
    for jid,job in jobs.items():
        source=job.get('robot_id');target=job.get('destination')
        rr=[x for x in rx[jid] if x.get('robot_id')==target]
        if not rr:continue
        received=min(rr,key=lambda x:x['utc_ns']);end=received['utc_ns']
        senders=[x for x in tx[jid] if x['utc_ns']<=end]
        if not senders:continue
        relay=any(x.get('robot_id')!=source for x in senders)
        if relay:
            senders=[x for x in senders if x.get('robot_id')==received.get('source')]
        else:
            senders=[x for x in senders if x.get('robot_id')==source]
        if not senders:continue
        first=min(senders,key=lambda x:x['utc_ns']);last=max(senders,key=lambda x:x['utc_ns'])
        started=first['utc_ns'];last_started=last['utc_ns']
        if started>end:continue
        birth=job['utc_ns'];sender=first['robot_id']
        old_source=group_at(source,birth);old_target=group_at(target,birth)
        new_source=group_at(sender,started);new_target=group_at(target,started)
        same_birth=old_source is not None and old_source==old_target
        same_send=new_source is not None and new_source==new_target
        moved=any(birth<=t<=started for robot in (source,target,sender) for t in detach[robot])
        if relay:category='relay_after_move' if moved else 'relay_other'
        elif same_send and moved:category='post_move'
        elif same_send:category='intra_no_move'
        else:category='unknown_or_unsafe'
        rows.append(dict(run_id=run,job_id=jid,source=source,sender=sender,destination=target,
            category=category,payload_kind=job.get('payload_kind') or 'jpeg_or_unspecified',
            bytes=job.get('bytes') or received.get('bytes'),tx_attempts=len(senders),
            send_to_rx_s=(end-started)/1e9,last_tx_to_rx_s=(end-last_started)/1e9,
            group_at_birth_source=old_source,group_at_birth_dest=old_target,
            group_at_send_sender=new_source,group_at_send_dest=new_target,
            moved=moved,log_path=paths[run][0]))
rows.sort(key=lambda x:(x['run_id'],x['job_id']))
out=Path(__file__).resolve().parent/'all_verified_transfers.csv'
with out.open('w',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
print('INPUT_LOGS',len(by_robot),'COMPLETE_JOBS',len(rows),'OUTPUT',out)
cat=collections.Counter(x['category'] for x in rows)
print('CATEGORIES',dict(cat))
for c in sorted(cat):
    subset=[x for x in rows if x['category']==c]
    print('\nCATEGORY',c,'n',len(subset))
    for key,items in sorted(collections.defaultdict(list,((k,[x for x in subset if x['bytes']==k]) for k in sorted(set(x['bytes'] for x in subset)))).items()):
        if len(items)>1 or c in ('post_move','relay_after_move'):
            v=[x['send_to_rx_s'] for x in items]
            print(' BYTES',key,'n',len(items),'min',round(min(v),6),'median',round(median(v),6),'mean',round(mean(v),6),'max',round(max(v),6))
    if c in ('post_move','relay_after_move'):
        for x in subset:print(' ROW',x['run_id'],x['source'],x['sender'],x['destination'],x['bytes'],round(x['send_to_rx_s'],6),'attempts',x['tx_attempts'],'old',x['group_at_birth_source'],x['group_at_birth_dest'],'new',x['group_at_send_sender'],x['group_at_send_dest'])
