#!/usr/bin/env python3
"""Read fresh R4 odometry after an attended motion trial."""
import argparse
import getpass
import json
from pathlib import Path

import f0_remote_probe as ssh_probe

ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,os,pathlib,subprocess
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if serial!='100000006fcd8c34':raise RuntimeError('wrong robot')
cmd='source /etc/turtlebot4/setup.bash >/dev/null 2>&1; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; ros2 topic echo /robot4/odom --once --field twist.twist.linear.x --qos-durability volatile'
try:
 p=subprocess.run(['bash','-lc',cmd],capture_output=True,text=True,timeout=15,env={**os.environ,'ROS2CLI_DISABLE_DAEMON':'1'})
 print(json.dumps({'serial':serial,'rc':p.returncode,'stdout':p.stdout,'stderr':p.stderr[-1000:]}))
except subprocess.TimeoutExpired:print(json.dumps({'serial':serial,'error':'timeout'}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 pwd=getpass.getpass('SSH password: ')
 result=ssh_probe.probe('10.11.57.174','ubuntu',pwd,ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True)
 a.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
