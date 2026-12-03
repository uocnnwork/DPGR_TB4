#!/usr/bin/env python3
"""Start stock SLAM on R5, keeping all DPGR artifacts in ~/DPGR_TB4."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,os,pathlib,subprocess,time
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if serial!='100000009477a2e3':raise RuntimeError('not R5')
base=pathlib.Path.home()/'DPGR_TB4'; logs=base/'logs/f0'; logs.mkdir(parents=True,exist_ok=True)
pidfile=logs/'r5_slam.pid'; log=logs/'r5_slam.log'
if pidfile.exists():
 try:
  pid=int(pidfile.read_text());os.kill(pid,0)
  print(json.dumps({'status':'already_running','pid':pid,'serial':serial,'log':str(log)}));raise SystemExit
 except ProcessLookupError:pass
command='source /etc/turtlebot4/setup.bash; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; exec ros2 launch turtlebot4_navigation slam.launch.py namespace:=robot5'
with log.open('a') as fh:
 p=subprocess.Popen(['bash','-lc',command],stdin=subprocess.DEVNULL,stdout=fh,stderr=subprocess.STDOUT,start_new_session=True,env={**os.environ,'ROS2CLI_DISABLE_DAEMON':'1'})
pidfile.write_text(str(p.pid)+'\n')
time.sleep(12)
def ros(s,t=14):
 try:
  q=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; ROS2CLI_DISABLE_DAEMON=1 '+s],capture_output=True,text=True,timeout=t)
  return {'rc':q.returncode,'out':(q.stdout+q.stderr)[-4000:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
out={'serial':serial,'pid':p.pid,'alive':p.poll() is None,'log':str(log),
     'nodes':ros('ros2 node list'),
     'map_topic':ros('ros2 topic info -v /robot5/map'),
     'tf_map':ros('timeout 5 ros2 run tf2_ros tf2_echo map odom',8),
     'log_tail':log.read_text(errors='replace')[-4000:]}
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 a=argparse.ArgumentParser();a.add_argument('--out',type=Path,required=True);v=a.parse_args()
 r=ssh_probe.probe('10.11.57.175','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 v.out.parent.mkdir(parents=True,exist_ok=True);v.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:7000])
if __name__=='__main__':main()
