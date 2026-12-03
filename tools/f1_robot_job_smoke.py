#!/usr/bin/env python3
"""Run isolated camera-to-spool F1 job path, with WFD/motion disabled."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import getpass
import json
from pathlib import Path
import f0_remote_probe as ssh_probe

ROOT = Path(__file__).resolve().parents[1]
ssh_probe.REMOTE = r'''
import collections,hashlib,json,pathlib,subprocess,yaml
base=pathlib.Path.home()/'DPGR_TB4';src=base/'src/DPGR_TB4'
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
ids={'1000000034433c48':'R1','100000007cf13c87':'R2','100000001e29ae6f':'R3','100000006fcd8c34':'R4','100000009477a2e3':'R5'}
rid=ids[serial];run_id='f1-job-20261119a'
runtime=yaml.safe_load((src/'config/runtime.yaml').read_text())
assert not any((runtime['transport']['enabled'],runtime['radio']['enabled'],runtime['features']['mobility']))
runtime['job']['enabled']=True;runtime['job']['mean_interval_s']=3
runtime['job']['deadline_s']=40;runtime['run_duration_s']=30
cfg=base/'config/f1_job_runtime.yaml';cfg.parent.mkdir(parents=True,exist_ok=True)
cfg.write_text(yaml.safe_dump(runtime,sort_keys=False))
args=(f'robot_id:={rid} run_id:={run_id} robots_config:={src}/config/robots.yaml '
      f'arena_config:={src}/config/arena.yaml runtime_config:={cfg}')
env=('source /etc/turtlebot4/setup.bash; source "$HOME/DPGR_TB4/install/setup.bash"; '
     'export AMENT_PREFIX_PATH="$HOME/DPGR_TB4/install/dpgr_tb4:${AMENT_PREFIX_PATH:-}" '
     'ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f1" ROS2CLI_DISABLE_DAEMON=1; ')
try:
 proc=subprocess.run(['bash','-lc',env+'timeout 38 ros2 launch dpgr_tb4 dpgr.launch.py '+args],
                     capture_output=True,text=True,timeout=45)
 launch={'rc':proc.returncode,'out':(proc.stdout+proc.stderr)[-2000:]}
except subprocess.TimeoutExpired:launch={'rc':124,'out':'outer timeout'}
folder=base/'logs'/run_id/rid;spool=base/'spool'/run_id/rid
events=[]
for name in ('events.jsonl','metrics.jsonl'):
 f=folder/name
 if f.exists():events.extend(json.loads(line) for line in f.read_text().splitlines())
jobs=[]
for meta in sorted(spool.glob('*.json')):
 data=json.loads(meta.read_text());image=pathlib.Path(data['image_path'])
 jobs.append({'job_id':data['job_id'],'destination':data['destination'],
              'capture_utc_ns':data['capture_utc_ns'],'release_utc_ns':data['release_utc_ns'],
              'bytes':data['size_bytes'],'hash_ok':image.exists() and
              hashlib.sha256(image.read_bytes()).hexdigest()==data['sha256']})
print(json.dumps({'robot_id':rid,'run_id':run_id,'launch':launch,
                  'events':dict(collections.Counter(row['event'] for row in events)),
                  'manifest_exists':(folder/'manifest.json').exists(),
                  'jobs':jobs},ensure_ascii=False))
'''

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('ips', nargs='+')
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    password = getpass.getpass('SSH password: ')
    with ThreadPoolExecutor(max_workers=len(args.ips)) as pool:
        futures = {pool.submit(ssh_probe.probe, ip, 'ubuntu', password,
                               ROOT / 'known_hosts'): ip for ip in args.ips}
        for future in as_completed(futures):
            ip = futures[future]
            result = future.result()
            (args.out / (ip + '.json')).write_text(
                json.dumps(result, indent=2, ensure_ascii=False) + '\n')
            record = result.get('probe', {})
            print(ip, record.get('robot_id'), 'jobs', len(record.get('jobs', [])),
                  'events', record.get('events'), 'error', result.get('error'), flush=True)

if __name__ == '__main__':
    main()
