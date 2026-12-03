#!/usr/bin/env python3
"""Check R1 dock state before asking for physical camera activation."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='1000000034433c48':raise RuntimeError('not R1')
p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; export ROS_SUPER_CLIENT=True ROS2CLI_DISABLE_DAEMON=1 ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; timeout 10 ros2 topic echo /robot1/dock_status irobot_create_msgs/msg/DockStatus --once --qos-durability volatile'],capture_output=True,text=True,timeout=14)
print(json.dumps({'serial':s,'rc':p.returncode,'dock_status':(p.stdout+p.stderr)[-1500:]}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args();a.out.parent.mkdir(parents=True,exist_ok=True)
 v=ssh_probe.probe('10.11.57.171','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.write_text(json.dumps(v,indent=2,ensure_ascii=False)+'\n');print(json.dumps(v.get('probe',{'error':v.get('error')}),indent=2))
if __name__=='__main__':main()
