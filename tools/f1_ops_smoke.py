#!/usr/bin/env python3
"""Exercise preflight/start/status/stop only on R1 with all active features off."""
import getpass
import json
from pathlib import Path
import f0_remote_probe as probe

probe.REMOTE = r'''
import json,pathlib,subprocess,time
b=pathlib.Path.home()/'DPGR_TB4';s=b/'src/DPGR_TB4'
rid='R1';run_id='f1-ops-20261119a'
args=(f'--robot-id {rid} --run-id {run_id} --robots-config {s}/config/robots.yaml '
      f'--arena-config {s}/config/arena.yaml --runtime-config {s}/config/runtime.yaml')
env=('source /etc/turtlebot4/setup.bash; source "$HOME/DPGR_TB4/install/setup.bash"; '
     'export AMENT_PREFIX_PATH="$HOME/DPGR_TB4/install/dpgr_tb4:${AMENT_PREFIX_PATH:-}" '
     'ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f1" ROS2CLI_DISABLE_DAEMON=1; ')
results={}
for name in ('preflight','start','status'):
 p=subprocess.run(['bash','-lc',env+f'ros2 run dpgr_tb4 dpgr_ops {name} '+args],capture_output=True,text=True,timeout=15)
 results[name]={'rc':p.returncode,'out':(p.stdout+p.stderr)[-1200:]}
 if p.returncode:break
 if name=='start':time.sleep(4)
if results.get('start',{}).get('rc')==0:
 p=subprocess.run(['bash','-lc',env+'ros2 run dpgr_tb4 dpgr_ops stop '+args],capture_output=True,text=True,timeout=15)
 results['stop']={'rc':p.returncode,'out':(p.stdout+p.stderr)[-1200:]}
print(json.dumps(results))
'''

if __name__ == '__main__':
    password = getpass.getpass('SSH password: ')
    result = probe.probe('10.11.57.171', 'ubuntu', password,
                         Path(__file__).resolve().parents[1] / 'known_hosts')
    output = Path(__file__).resolve().parents[1] / 'evidence/f1_ops_20261119.json'
    output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result.get('probe', result), indent=2))
