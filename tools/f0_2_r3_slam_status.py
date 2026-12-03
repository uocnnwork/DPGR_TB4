#!/usr/bin/env python3
"""Read R3 SLAM lifecycle and map through explicit ROS service types."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess,shlex
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000001e29ae6f':raise RuntimeError('not R3')
code="""import json,time,rclpy
from lifecycle_msgs.srv import GetState
from nav_msgs.srv import GetMap
rclpy.init();n=rclpy.create_node('dpgr_r3_slam_status')
out={}
for typ,name,key in ((GetState,'/robot3/slam_toolbox/get_state','lifecycle'),(GetMap,'/robot3/slam_toolbox/dynamic_map','map')):
 c=n.create_client(typ,name)
 if not c.wait_for_service(timeout_sec=5):out[key]={'error':'service unavailable'};continue
 f=c.call_async(typ.Request());rclpy.spin_until_future_complete(n,f,timeout_sec=7)
 if not f.done():out[key]={'error':'timeout'};continue
 try:
  r=f.result()
  if key=='lifecycle':out[key]={'id':r.current_state.id,'label':r.current_state.label}
  else:
   m=r.map;out[key]={'width':m.info.width,'height':m.info.height,'resolution':m.info.resolution,'frame':m.header.frame_id,'known':sum(1 for x in m.data if x>=0)}
 except Exception as e:out[key]={'error':str(e)}
print(json.dumps(out));n.destroy_node();rclpy.shutdown()"""
p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; export ROS_SUPER_CLIENT=True ROS2CLI_DISABLE_DAEMON=1; python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=25)
log=pathlib.Path.home()/'DPGR_TB4/logs/f0/r3_slam.log'
print(json.dumps({'serial':s,'rc':p.returncode,'stdout':p.stdout[-3000:],'stderr':p.stderr[-3000:],
 'slam_log_tail':log.read_text(errors='replace')[-4000:] if log.exists() else None}))
'''
def main():
 a=argparse.ArgumentParser();a.add_argument('--out',type=Path,required=True);v=a.parse_args()
 r=ssh_probe.probe('10.11.57.173','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 v.out.parent.mkdir(parents=True,exist_ok=True);v.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:7000])
if __name__=='__main__':main()
