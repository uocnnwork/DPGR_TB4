#!/usr/bin/env python3
"""Read-only clock, LiDAR, TF, SLAM and Nav2 preflight on R3-R5."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,os,pathlib,subprocess
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if serial!='100000006fcd8c34':raise RuntimeError('not R4')
env={**os.environ,'ROS_LOG_DIR':str(pathlib.Path.home()/'DPGR_TB4/logs/f0'),'ROS2CLI_DISABLE_DAEMON':'1'}
def run(cmd,t=10,ros=False):
 try:
  if ros:cmd='source /etc/turtlebot4/setup.bash >/dev/null 2>&1; '+cmd
  p=subprocess.run(['bash','-lc',cmd],capture_output=True,text=True,timeout=t,env=env)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-5000:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
out={'serial':serial,'date':run('date -u -Is'),'timedatectl':run('timedatectl status'),
     'timesyncd':run('systemctl is-active systemd-timesyncd.service'),
     'ntp':run('timedatectl show -p NTP -p NTPSynchronized -p TimeUSec -p RTCTimeUSec'),
     'route':run('ip route get 10.11.57.1'),
     'battery':run('ros2 topic echo /robot4/battery_state sensor_msgs/msg/BatteryState --once --field percentage --qos-durability volatile',12,True),
     'scan_rate':run('timeout 6 ros2 topic hz /robot4/scan',9,True),
     'odom_rate':run('timeout 6 ros2 topic hz /robot4/odom',9,True),
     'tf_topics':run('ros2 topic list -t | grep -E "/(tf|tf_static)"',12,True),
     'scan_info':run('ros2 topic info -v /robot4/scan',10,True),
     'actions':run('ros2 action list -t',12,True),
     'slam_pkg':run('ros2 pkg executables slam_toolbox',10,True),
     'nav2_pkg':run('ros2 pkg executables nav2_map_server',10,True),
     'nav2_launch':run('find /opt/ros/jazzy/share/turtlebot4_navigation /opt/ros/jazzy/share/nav2_bringup -maxdepth 3 -type f -name "*.launch.py" 2>/dev/null | head -60'),
     'existing_map':run('find "$HOME/DPGR_TB4" -maxdepth 4 -type f \\( -name "*.pgm" -o -name "*.yaml" \\) | head -40')}
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--robot-id',choices=('R3','R4','R5'),default='R5');a=p.parse_args()
 table={'R3':('10.11.57.173','100000001e29ae6f','robot3'),'R4':('10.11.57.174','100000006fcd8c34','robot4'),'R5':('10.11.57.175','100000009477a2e3','robot5')}
 ip,serial,namespace=table[a.robot_id]
 ssh_probe.REMOTE=ssh_probe.REMOTE.replace('100000006fcd8c34',serial).replace('robot4',namespace).replace('not R4','not '+a.robot_id)
 pwd=getpass.getpass('SSH password: ');v=ssh_probe.probe(ip,'ubuntu',pwd,ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(v,indent=2,ensure_ascii=False)+'\n')
 for k,x in v.get('probe',{}).items():
  if isinstance(x,dict):print(k,x.get('rc',x.get('error')),x.get('out','')[:120].replace('\n',' '))
 if 'error' in v:print('ERROR',v['error'])
if __name__=='__main__':main()
