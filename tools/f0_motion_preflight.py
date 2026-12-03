#!/usr/bin/env python3
"""Read-only motion preflight for one TB4; no velocity commands."""
import argparse
import getpass
import json
from pathlib import Path

import f0_remote_probe as ssh_probe

ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,os,pathlib,subprocess,time
base=pathlib.Path.home()/'DPGR_TB4'
def run(cmd,timeout=12):
 try:
  p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash >/dev/null 2>&1; '+cmd],
                   env={**os.environ,'ROS_LOG_DIR':str(base/'logs/f0'),'ROS2CLI_DISABLE_DAEMON':'1'},
                   stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=timeout,check=False)
  return {'rc':p.returncode,'out':p.stdout[-5000:]}
 except subprocess.TimeoutExpired:return {'error':'TimeoutExpired'}
out={'utc_s':time.time(),'date':run('date -u -Is'),
     'cmd_subscribers':run('ros2 topic info -v /robot4/cmd_vel_unstamped'),
     'odom_info':run('ros2 topic info -v /robot4/odom'),
     'odom_sample':run('ros2 topic echo /robot4/odom --once --field header',15),
     'odom_live':run('timeout 12 ros2 topic hz /robot4/odom',15),
     'dock_sample':run('ros2 topic echo /robot4/dock_status --once',6),
     'hazard_sample':run('ros2 topic echo /robot4/hazard_detection --once',6),
     'nav_actions':run('ros2 action list -t')}
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--out',type=Path,required=True)
 p.add_argument('--ip',default='10.11.57.174')
 a=p.parse_args();a.out.parent.mkdir(parents=True,exist_ok=True)
 pwd=getpass.getpass('SSH password: ')
 result=ssh_probe.probe(a.ip,'ubuntu',pwd,ROOT/'known_hosts')
 a.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
 for key,val in result.get('probe',{}).items():
  if isinstance(val,dict):print(key,val.get('rc'),val.get('error'),val.get('out','')[:240].replace('\n',' '))
 if 'error' in result:print('ERROR',result['error'])
if __name__=='__main__':main()
