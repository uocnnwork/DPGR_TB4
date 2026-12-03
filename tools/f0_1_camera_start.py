#!/usr/bin/env python3
"""Start RGB camera through TB4 service, without touching system config."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess,time
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
rid={'1000000034433c48':1,'100000007cf13c87':2,'100000001e29ae6f':3,
     '100000006fcd8c34':4,'100000009477a2e3':5}.get(s)
if rid is None:raise RuntimeError('wrong robot for staged camera trial')
cmd=f'source /etc/turtlebot4/setup.bash; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0" ROS2CLI_DISABLE_DAEMON=1 ROS_SUPER_CLIENT=True; timeout 18 ros2 service call /robot{rid}/oakd/start_camera std_srvs/srv/Trigger "{{}}"'
p=subprocess.run(['bash','-lc',cmd],capture_output=True,text=True,timeout=23)
print(json.dumps({'robot_id':f'R{rid}','serial':s,'rc':p.returncode,'output':(p.stdout+p.stderr)[-2000:]},ensure_ascii=False))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--ip',required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 a.out.parent.mkdir(parents=True,exist_ok=True)
 v=ssh_probe.probe(a.ip,'ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.write_text(json.dumps(v,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(v.get('probe',{'error':v.get('error')}),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
