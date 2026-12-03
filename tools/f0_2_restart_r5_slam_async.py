#!/usr/bin/env python3
"""Restart R5 SLAM in async mode with project-local parameters; no motion."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,os,pathlib,signal,subprocess,time
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000009477a2e3':raise RuntimeError('not R5')
base=pathlib.Path.home()/'DPGR_TB4'; logs=base/'logs/f0'; cfg=base/'config';cfg.mkdir(parents=True,exist_ok=True)
pidfile=logs/'r5_slam.pid';old=int(pidfile.read_text()) if pidfile.exists() else None
if old:
 try:os.killpg(old,signal.SIGINT)
 except ProcessLookupError:pass
 time.sleep(3)
 try:os.killpg(old,signal.SIGTERM)
 except ProcessLookupError:pass
stock=pathlib.Path('/opt/ros/jazzy/share/turtlebot4_navigation/config/slam.yaml').read_text()
if 'transform_timeout: 0.2' not in stock:raise RuntimeError('unexpected stock config')
own=cfg/'f0_2_slam_async.yaml';own.write_text(stock.replace('transform_timeout: 0.2','transform_timeout: 1.0'))
log=logs/'r5_slam_async.log'
command='source /etc/turtlebot4/setup.bash; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; exec ros2 launch turtlebot4_navigation slam.launch.py namespace:=robot5 sync:=false params:="$HOME/DPGR_TB4/config/f0_2_slam_async.yaml"'
with log.open('a') as fh:
 p=subprocess.Popen(['bash','-lc',command],stdin=subprocess.DEVNULL,stdout=fh,stderr=subprocess.STDOUT,start_new_session=True,env={**os.environ,'ROS2CLI_DISABLE_DAEMON':'1'})
pidfile.write_text(str(p.pid)+'\n')
time.sleep(12)
def ros(c,t=8):
 try:
  q=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; ROS2CLI_DISABLE_DAEMON=1 '+c],capture_output=True,text=True,timeout=t)
  return {'rc':q.returncode,'out':(q.stdout+q.stderr)[-1800:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
out={'serial':s,'old_pid':old,'new_pid':p.pid,'alive':p.poll() is None,
     'config':str(own),'log':str(log),'map_info':ros('timeout 5 ros2 topic echo /robot5/map --once --field info',8),
     'log_tail':log.read_text(errors='replace')[-4000:]}
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 a=argparse.ArgumentParser();a.add_argument('--out',type=Path,required=True);v=a.parse_args()
 r=ssh_probe.probe('10.11.57.175','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 v.out.parent.mkdir(parents=True,exist_ok=True);v.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:7000])
if __name__=='__main__':main()
