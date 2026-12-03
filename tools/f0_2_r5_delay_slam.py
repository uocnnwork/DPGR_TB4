#!/usr/bin/env python3
"""Deploy project-local scan delay and restart R5 SLAM on its delayed topic."""
import argparse,base64,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
REMOTE=r'''
import base64,json,os,pathlib,signal,subprocess,time
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000009477a2e3':raise RuntimeError('not R5')
base=pathlib.Path.home()/'DPGR_TB4';logs=base/'logs/f0';cfg=base/'config';tb=base/'tools'
for p in (logs,cfg,tb):p.mkdir(parents=True,exist_ok=True)
for name in ('r5_slam.pid','r5_scan_delay.pid'):
 f=logs/name
 if f.exists():
  try:os.killpg(int(f.read_text()),signal.SIGINT)
  except ProcessLookupError:pass
time.sleep(2)
for name in ('r5_slam.pid','r5_scan_delay.pid'):
 f=logs/name
 if f.exists():
  try:os.killpg(int(f.read_text()),signal.SIGTERM)
  except ProcessLookupError:pass
src=base64.b64decode('PAYLOAD').decode()
relay=tb/'f0_2_scan_delay.py';relay.write_text(src)
stock=pathlib.Path('/opt/ros/jazzy/share/turtlebot4_navigation/config/slam.yaml').read_text()
if 'scan_topic: /scan' not in stock:raise RuntimeError('unexpected stock config')
own=cfg/'f0_2_slam_delayed.yaml'
own.write_text(stock.replace('scan_topic: /scan','scan_topic: /robot5/dpgr/scan_delayed').replace('transform_timeout: 0.2','transform_timeout: 1.0'))
def launch(name,command):
 log=logs/(name+'.log')
 with log.open('a') as fh:
  p=subprocess.Popen(['bash','-lc',command],stdin=subprocess.DEVNULL,stdout=fh,stderr=subprocess.STDOUT,start_new_session=True,env={**os.environ,'ROS2CLI_DISABLE_DAEMON':'1'})
 (logs/(name+'.pid')).write_text(str(p.pid)+'\n')
 return p,log
rp,rl=launch('r5_scan_delay','source /etc/turtlebot4/setup.bash; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; exec python3 "$HOME/DPGR_TB4/tools/f0_2_scan_delay.py"')
time.sleep(3)
sp,sl=launch('r5_slam','source /etc/turtlebot4/setup.bash; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; exec ros2 launch turtlebot4_navigation slam.launch.py namespace:=robot5 sync:=false params:="$HOME/DPGR_TB4/config/f0_2_slam_delayed.yaml"')
time.sleep(12)
def ros(c,t=9):
 try:
  p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; ROS2CLI_DISABLE_DAEMON=1 '+c],capture_output=True,text=True,timeout=t)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-1800:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
print(json.dumps({'serial':s,'relay_pid':rp.pid,'relay_alive':rp.poll() is None,'slam_pid':sp.pid,'slam_alive':sp.poll() is None,
 'config':str(own),'relay_topic':ros('ros2 topic info -v /robot5/dpgr/scan_delayed'),
 'map_info':ros('timeout 5 ros2 topic echo /robot5/map --once --field info',8),
 'relay_log_tail':rl.read_text(errors='replace')[-1000:],
 'slam_log_tail':sl.read_text(errors='replace')[-2400:]},ensure_ascii=False))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 payload=base64.b64encode((ROOT/'tools/f0_2_scan_delay.py').read_bytes()).decode()
 ssh_probe.REMOTE=REMOTE.replace('PAYLOAD',payload)
 r=ssh_probe.probe('10.11.57.175','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:8000])
if __name__=='__main__':main()
