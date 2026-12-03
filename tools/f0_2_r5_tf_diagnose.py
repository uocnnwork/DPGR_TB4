#!/usr/bin/env python3
"""Read-only diagnosis of R5 namespaced TF and SLAM scan wiring."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000009477a2e3':raise RuntimeError('not R5')
def run(c,t=13):
 try:
  p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; ROS2CLI_DISABLE_DAEMON=1 '+c],capture_output=True,text=True,timeout=t)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-9000:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
out={'serial':s,
 'scan':run('timeout 5 ros2 topic echo /robot5/scan --once --field header',8),
 'tf_static':run('timeout 5 ros2 topic echo /robot5/tf_static --once',8),
 'tf_static_global':run('timeout 5 ros2 topic echo /tf_static --once',8),
 'tf_topic':run('ros2 topic info -v /robot5/tf'),
 'tf_static_topic':run('ros2 topic info -v /robot5/tf_static'),
 'scan_topic':run('ros2 topic info -v /robot5/scan'),
 'slam_info':run('ros2 node info /robot5/slam_toolbox'),
 'slam_state':run('ros2 lifecycle get /robot5/slam_toolbox'),
 'tf_lidar':run('timeout 5 ros2 run tf2_ros tf2_echo base_link rplidar_link --ros-args -r /tf:=/robot5/tf -r /tf_static:=/robot5/tf_static',8),
 'tf_odom':run('timeout 5 ros2 run tf2_ros tf2_echo odom base_link --ros-args -r /tf:=/robot5/tf -r /tf_static:=/robot5/tf_static',8),
 'rplidar_params':run('ros2 param list /robot5/rplidar_composition',8),
 'slam_log':(pathlib.Path.home()/'DPGR_TB4/logs/f0/r5_slam.log').read_text(errors='replace')[-9000:]}
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 r=ssh_probe.probe('10.11.57.175','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 for k,v in r.get('probe',{}).items():
  print(k, v.get('rc',v.get('error')) if isinstance(v,dict) else '', (v.get('out','')[:180] if isinstance(v,dict) else str(v)[:180]).replace('\n',' '))
if __name__=='__main__':main()
