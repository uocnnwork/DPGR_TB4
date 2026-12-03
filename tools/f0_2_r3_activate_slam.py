#!/usr/bin/env python3
"""Activate already-configured R3 SLAM via explicit lifecycle service."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess,shlex
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000001e29ae6f':raise RuntimeError('not R3')
code="""import json,rclpy
from lifecycle_msgs.srv import ChangeState,GetState
from lifecycle_msgs.msg import Transition
rclpy.init();n=rclpy.create_node('dpgr_r3_slam_activate')
def call(typ,name,req):
 c=n.create_client(typ,name)
 if not c.wait_for_service(timeout_sec=7):raise RuntimeError(name+' unavailable')
 f=c.call_async(req);rclpy.spin_until_future_complete(n,f,timeout_sec=8)
 if not f.done():raise RuntimeError(name+' timeout')
 return f.result()
before=call(GetState,'/robot3/slam_toolbox/get_state',GetState.Request()).current_state
if before.id==2:
 req=ChangeState.Request();req.transition.id=Transition.TRANSITION_ACTIVATE
 changed=call(ChangeState,'/robot3/slam_toolbox/change_state',req).success
else:changed=False
after=call(GetState,'/robot3/slam_toolbox/get_state',GetState.Request()).current_state
print(json.dumps({'before':before.label,'change_success':changed,'after':after.label}))
n.destroy_node();rclpy.shutdown()"""
p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; export ROS_SUPER_CLIENT=True ROS2CLI_DISABLE_DAEMON=1; python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=28)
log=pathlib.Path.home()/'DPGR_TB4/logs/f0/r3_slam.log'
print(json.dumps({'serial':s,'rc':p.returncode,'stdout':p.stdout[-3000:],'stderr':p.stderr[-3000:],'log_tail':log.read_text(errors='replace')[-3000:]}))
'''
def main():
 a=argparse.ArgumentParser();a.add_argument('--out',type=Path,required=True);v=a.parse_args()
 r=ssh_probe.probe('10.11.57.173','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 v.out.parent.mkdir(parents=True,exist_ok=True);v.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:6000])
if __name__=='__main__':main()
