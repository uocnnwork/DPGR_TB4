#!/usr/bin/env python3
"""Start R3 SLAM in the project directory while robot remains stationary."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,os,pathlib,subprocess,time,shlex
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000001e29ae6f':raise RuntimeError('not R3')
base=pathlib.Path.home()/'DPGR_TB4';logs=base/'logs/f0';logs.mkdir(parents=True,exist_ok=True)
pidfile=logs/'r3_slam.pid';log=logs/'r3_slam.log'
if pidfile.exists():
 try:
  old=int(pidfile.read_text());os.kill(old,0)
  print(json.dumps({'serial':s,'status':'already_running','pid':old}));raise SystemExit
 except ProcessLookupError:pass
cmd='source /etc/turtlebot4/setup.bash; export ROS_SUPER_CLIENT=True ROS2CLI_DISABLE_DAEMON=1 ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; exec ros2 launch turtlebot4_navigation slam.launch.py namespace:=robot3 sync:=false'
with log.open('a') as fh:
 p=subprocess.Popen(['bash','-lc',cmd],stdin=subprocess.DEVNULL,stdout=fh,stderr=subprocess.STDOUT,start_new_session=True)
pidfile.write_text(str(p.pid)+'\n')
time.sleep(12)
def run(c,t=12):
 try:
  q=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; export ROS_SUPER_CLIENT=True ROS2CLI_DISABLE_DAEMON=1; '+c],capture_output=True,text=True,timeout=t)
  return {'rc':q.returncode,'out':(q.stdout+q.stderr)[-3000:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
out={'serial':s,'pid':p.pid,'alive':p.poll() is None,'log':str(log),
 'lifecycle':run('ros2 lifecycle get /robot3/slam_toolbox',8),
 'map_info':run('timeout 5 ros2 topic echo /robot3/map nav_msgs/msg/OccupancyGrid --once --field info',8),
 'log_tail':log.read_text(errors='replace')[-3500:]}
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 a=argparse.ArgumentParser();a.add_argument('--out',type=Path,required=True);v=a.parse_args()
 r=ssh_probe.probe('10.11.57.173','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 v.out.parent.mkdir(parents=True,exist_ok=True);v.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:6500])
if __name__=='__main__':main()
