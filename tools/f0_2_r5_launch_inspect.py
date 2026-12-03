#!/usr/bin/env python3
"""Read-only inspection of TurtleBot 4 SLAM/Nav2 launch files on R5."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000009477a2e3':raise RuntimeError('not R5')
def run(c,t=10):
 try:
  p=subprocess.run(['bash','-lc',c],capture_output=True,text=True,timeout=t)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-18000:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
base='/opt/ros/jazzy/share/turtlebot4_navigation/launch/'
out={'serial':s,'launches':run('ls -lh '+base),
     'slam_launch':run('cat '+base+'slam.launch.py'),
     'localization_launch':run('cat '+base+'localization.launch.py'),
     'nav_launch':run('cat '+base+'nav2.launch.py'),
     'slam_params':run('cat /opt/ros/jazzy/share/turtlebot4_navigation/config/slam.yaml'),
     'localization_params':run('cat /opt/ros/jazzy/share/turtlebot4_navigation/config/localization.yaml'),
     'nav_params':run('ls -lh /opt/ros/jazzy/share/turtlebot4_navigation/config/'),
     'slam_args':run('source /etc/turtlebot4/setup.bash; ros2 launch turtlebot4_navigation slam.launch.py --show-args',15),
     'nav_args':run('source /etc/turtlebot4/setup.bash; ros2 launch turtlebot4_navigation nav2.launch.py --show-args',15),
     'tf_sample':run('source /etc/turtlebot4/setup.bash; timeout 5 ros2 topic echo /robot5/tf --once',9),
     'hazard_sample':run('source /etc/turtlebot4/setup.bash; timeout 5 ros2 topic echo /robot5/hazard_detection --once',9),
     'nodes':run('source /etc/turtlebot4/setup.bash; ROS2CLI_DISABLE_DAEMON=1 ros2 node list',15),
     'cmd_subscribers':run('source /etc/turtlebot4/setup.bash; ros2 topic info -v /robot5/cmd_vel_unstamped',15)}
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 v=ssh_probe.probe('10.11.57.175','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(v,indent=2,ensure_ascii=False)+'\n')
 for k,x in v.get('probe',{}).items():
  if isinstance(x,dict):print(k,x.get('rc',x.get('error')),x.get('out','')[:110].replace('\n',' '))
 if 'error' in v:print(v['error'])
if __name__=='__main__':main()
