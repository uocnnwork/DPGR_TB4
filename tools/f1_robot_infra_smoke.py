#!/usr/bin/env python3
"""Build and run map/radio/camera-free F1 telemetry on each TB4."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import getpass
import json
from pathlib import Path
import f0_remote_probe as ssh_probe

ROOT = Path(__file__).resolve().parents[1]
ssh_probe.REMOTE = r'''
import json,os,pathlib,subprocess,time,yaml
base=pathlib.Path.home()/'DPGR_TB4'
src=base/'src/DPGR_TB4'
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
ids={'1000000034433c48':'R1','100000007cf13c87':'R2','100000001e29ae6f':'R3','100000006fcd8c34':'R4','100000009477a2e3':'R5'}
rid=ids[serial];run_id='f1-infra-20261119c'
cfg=base/'config/f1_infra_runtime.yaml';cfg.parent.mkdir(parents=True,exist_ok=True)
runtime=yaml.safe_load((src/'config/runtime.yaml').read_text())
assert not any((runtime['job']['enabled'],runtime['transport']['enabled'],runtime['radio']['enabled'],runtime['features']['mobility']))
runtime['run_duration_s']=12
cfg.write_text(yaml.safe_dump(runtime,sort_keys=False))
(base/'logs/f1').mkdir(parents=True,exist_ok=True)
def call(command,timeout):
 try:
  p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f1" ROS2CLI_DISABLE_DAEMON=1; '+command],capture_output=True,text=True,timeout=timeout)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-1800:]}
 except subprocess.TimeoutExpired:return {'rc':124,'out':'timeout'}
build=call('colcon --log-base "$HOME/DPGR_TB4/logs/f1/colcon" build --base-paths "$HOME/DPGR_TB4/src/DPGR_TB4" --packages-select dpgr_tb4 --build-base "$HOME/DPGR_TB4/build" --install-base "$HOME/DPGR_TB4/install"',75)
args=(f'--robot-id {rid} --run-id {run_id} '
      f'--robots-config {src}/config/robots.yaml '
      f'--arena-config {src}/config/arena.yaml '
      f'--runtime-config {cfg}')
env_cmd=('source "$HOME/DPGR_TB4/install/setup.bash"; '
         'export AMENT_PREFIX_PATH="$HOME/DPGR_TB4/install/dpgr_tb4:${AMENT_PREFIX_PATH:-}"; ')
preflight=call(env_cmd+'ros2 run dpgr_tb4 dpgr_ops preflight '+args,15) if build['rc']==0 else {'rc':1,'out':'build failed'}
launch=call(env_cmd+'timeout 25 ros2 launch dpgr_tb4 dpgr.launch.py '
            f'robot_id:={rid} run_id:={run_id} robots_config:={src}/config/robots.yaml '
            f'arena_config:={src}/config/arena.yaml runtime_config:={cfg}',35) if preflight['rc']==0 else {'rc':1,'out':'preflight failed'}
folder=base/'logs'/run_id/rid
events=[]
for name in ('events.jsonl','metrics.jsonl'):
 f=folder/name
 if f.exists():events += [json.loads(line)['event'] for line in f.read_text().splitlines()]
print(json.dumps({'robot_id':rid,'serial':serial,'run_id':run_id,'build':build,
                  'preflight':preflight,'launch':launch,'events':events,
                  'manifest_exists':(folder/'manifest.json').exists(),
                  'project_folder':str(folder)},ensure_ascii=False))
'''

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('ips',nargs='+')
    a=p.parse_args()
    a.out.mkdir(parents=True,exist_ok=True)
    password=getpass.getpass('SSH password: ')
    with ThreadPoolExecutor(max_workers=len(a.ips)) as pool:
        fs={pool.submit(ssh_probe.probe,ip,'ubuntu',password,ROOT/'known_hosts'):ip for ip in a.ips}
        for future in as_completed(fs):
            ip=fs[future];result=future.result()
            (a.out/(ip+'.json')).write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
            record=result.get('probe',{})
            print(ip,record.get('robot_id'), 'build',record.get('build',{}).get('rc'),
                  'preflight',record.get('preflight',{}).get('rc'),
                  'events',record.get('events'),
                  'error',result.get('error'),flush=True)

if __name__=='__main__':main()
