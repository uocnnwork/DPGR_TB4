#!/usr/bin/env python3
"""Read-only R5 SLAM map and TF status."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000009477a2e3':raise RuntimeError('not R5')
def run(c,t=12):
 try:
  p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; ROS2CLI_DISABLE_DAEMON=1 '+c],capture_output=True,text=True,timeout=t)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-2400:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
out={'serial':s,'map_info':run('timeout 5 ros2 topic echo /robot5/map --once --field info',8),
     'map_tf':run('timeout 5 ros2 run tf2_ros tf2_echo map base_link --ros-args -r /tf:=/robot5/tf -r /tf_static:=/robot5/tf_static',8),
     'odom_lidar_tf':run('timeout 6 ros2 run tf2_ros tf2_echo odom rplidar_link --ros-args -r /tf:=/robot5/tf -r /tf_static:=/robot5/tf_static',9),
     'slam_params':run('ros2 param get /robot5/slam_toolbox scan_topic; ros2 param get /robot5/slam_toolbox odom_frame; ros2 param get /robot5/slam_toolbox base_frame',8),
     'log_head':(pathlib.Path.home()/'DPGR_TB4/logs/f0/r5_slam.log').read_text(errors='replace')[:3500],
     'log_tail':(pathlib.Path.home()/'DPGR_TB4/logs/f0/r5_slam.log').read_text(errors='replace')[-3000:]}
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 a=argparse.ArgumentParser();a.add_argument('--out',type=Path,required=True);v=a.parse_args()
 r=ssh_probe.probe('10.11.57.175','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 v.out.parent.mkdir(parents=True,exist_ok=True);v.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:5000])
if __name__=='__main__':main()
