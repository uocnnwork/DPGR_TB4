#!/usr/bin/env python3
"""Inspect R3 stock Nav2 velocity limits and command topics without changing it."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000001e29ae6f':raise RuntimeError('not R3')
path=pathlib.Path('/opt/ros/jazzy/share/turtlebot4_navigation/config/nav2.yaml')
def run(c,t=12):
 try:
  p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; export ROS_SUPER_CLIENT=True ROS2CLI_DISABLE_DAEMON=1; '+c],capture_output=True,text=True,timeout=t)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-5000:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
print(json.dumps({'serial':s,'nav2_yaml':path.read_text(),'cmd_info':run('ros2 topic info -v /robot3/cmd_vel_unstamped'),
 'dock':run('ros2 topic echo /robot3/dock_status irobot_create_msgs/msg/DockStatus --once --qos-durability volatile'),
 'battery':run('ros2 topic echo /robot3/battery_state sensor_msgs/msg/BatteryState --once --field percentage --qos-durability volatile')}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 r=ssh_probe.probe('10.11.57.173','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 d=r.get('probe',{});print('serial',d.get('serial'),'nav2 bytes',len(d.get('nav2_yaml','')),'cmd rc',d.get('cmd_info',{}).get('rc'),'dock',d.get('dock',{}).get('out','')[:300]);print(r.get('error',''))
if __name__=='__main__':main()
