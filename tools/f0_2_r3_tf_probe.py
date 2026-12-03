#!/usr/bin/env python3
"""Diagnose R3 SLAM scan/TF timing without moving the robot."""
import argparse, getpass, json
from pathlib import Path
import f0_remote_probe as ssh_probe

ROOT = Path(__file__).resolve().parents[1]
ssh_probe.REMOTE = r'''
import json, os, pathlib, subprocess, shlex
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000001e29ae6f':raise RuntimeError('not R3')
def run(c,t=10):
 try:
  p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; export ROS_SUPER_CLIENT=True ROS2CLI_DISABLE_DAEMON=1; '+c],capture_output=True,text=True,timeout=t)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-4000:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
out={'serial':s,
 'slam_params':run('ros2 param get /robot3/slam_toolbox scan_topic; ros2 param get /robot3/slam_toolbox odom_frame; ros2 param get /robot3/slam_toolbox base_frame; ros2 param get /robot3/slam_toolbox map_frame'),
 'tf_odom':run('timeout 5 ros2 run tf2_ros tf2_echo odom base_link --ros-args -r /tf:=/robot3/tf -r /tf_static:=/robot3/tf_static',8),
 'tf_lidar':run('timeout 5 ros2 run tf2_ros tf2_echo base_link rplidar_link --ros-args -r /tf:=/robot3/tf -r /tf_static:=/robot3/tf_static',8),
 'tf_global':run('timeout 5 ros2 run tf2_ros tf2_echo odom base_link',8),
 'scan_header':run('timeout 5 ros2 topic echo /robot3/scan sensor_msgs/msg/LaserScan --once --field header',8),
 'tf_topic':run('timeout 5 ros2 topic echo /robot3/tf tf2_msgs/msg/TFMessage --once',8),
 'tf_static_topic':run('timeout 5 ros2 topic echo /robot3/tf_static tf2_msgs/msg/TFMessage --once',8),
 'discovery_socket':run('ss -lunp | grep 11811 || true',5),
 'rviz_installed':run('command -v rviz2 || true',5)}
print(json.dumps(out,ensure_ascii=False))
'''

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    result=ssh_probe.probe('10.11.57.173','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    print(json.dumps(result.get('probe',{'error':result.get('error')}),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
