#!/usr/bin/env python3
"""Check the known Create 3 action server without sending a goal."""
import argparse,base64
from concurrent.futures import ThreadPoolExecutor,as_completed
import getpass,json,shlex
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ACTION_CODE=r'''
import json,pathlib
import rclpy
from rclpy.action import ActionClient
from irobot_create_msgs.action import DriveDistance
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
rid={'1000000034433c48':1,'100000007cf13c87':2,'100000001e29ae6f':3,'100000006fcd8c34':4,'100000009477a2e3':5}[serial]
rclpy.init();node=rclpy.create_node('dpgr_f0_action_probe')
client=ActionClient(node,DriveDistance,f'/robot{rid}/drive_distance')
available=client.wait_for_server(timeout_sec=12)
print(json.dumps({'serial':serial,'robot_number':rid,'action':f'/robot{rid}/drive_distance','server_available':available}))
node.destroy_node();rclpy.shutdown()
'''
ssh_probe.REMOTE=r'''
import json,os,pathlib,subprocess
cmd='source /etc/turtlebot4/setup.bash >/dev/null 2>&1; export ROS_SUPER_CLIENT=True ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; python3 -c '+CODE
try:
 p=subprocess.run(['bash','-lc',cmd],capture_output=True,text=True,timeout=22)
 out={'rc':p.returncode,'stdout':p.stdout,'stderr':p.stderr[-1000:]}
except subprocess.TimeoutExpired:out={'error':'timeout'}
out['os']=pathlib.Path('/etc/os-release').read_text().splitlines()[0]
out['packages']=subprocess.run(['dpkg-query','-W','-f=${Package} ${Version}\\n','ros-jazzy-turtlebot4-robot','ros-jazzy-turtlebot4-setup'],capture_output=True,text=True).stdout
print(json.dumps(out))
'''.replace('CODE',repr(shlex.quote(ACTION_CODE)))
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('ips',nargs='+');a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
 pwd=getpass.getpass('SSH password: ')
 with ThreadPoolExecutor(max_workers=len(a.ips)) as pool:
  jobs={pool.submit(ssh_probe.probe,ip,'ubuntu',pwd,ROOT/'known_hosts'):ip for ip in a.ips}
  for f in as_completed(jobs):
   ip=jobs[f];v=f.result();(a.out/(ip+'.json')).write_text(json.dumps(v,indent=2)+'\n')
   print(ip,v.get('probe',{}).get('stdout',v.get('error')),flush=True)
if __name__=='__main__':main()
