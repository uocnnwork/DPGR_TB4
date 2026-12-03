#!/usr/bin/env python3
"""Test R3 Nav2 velocity smoother on isolated topics, disconnected from motors."""
import argparse,base64,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import base64,json,os,pathlib,signal,subprocess,time,shlex
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000001e29ae6f':raise RuntimeError('not R3')
base=pathlib.Path.home()/'DPGR_TB4';logs=base/'logs/f0';cfg=base/'config/f0_3_r3_smoother_isolated.yaml'
cfg.write_bytes(base64.b64decode('ISOLATED_CONFIG'))
prefix='source /etc/turtlebot4/setup.bash; export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp ROS_DOMAIN_ID=133 ROS2CLI_DISABLE_DAEMON=1 ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; unset ROS_DISCOVERY_SERVER ROS_SUPER_CLIENT; '
def run(c,t=13):
 try:
  p=subprocess.run(['bash','-lc',prefix+c],capture_output=True,text=True,timeout=t)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-2800:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
log=logs/'r3_smoother_isolated.log'
cmd=prefix+'exec ros2 run nav2_velocity_smoother velocity_smoother --ros-args -r __ns:=/robot3 -r cmd_vel:=dpgr/f0_3_test_input -r cmd_vel_smoothed:=dpgr/f0_3_test_output --params-file "$HOME/DPGR_TB4/config/f0_3_r3_smoother_isolated.yaml"'
out={'serial':s,'isolated':True,'rmw':'rmw_cyclonedds_cpp','ros_domain_id':133}
with log.open('a') as fh:
 p=subprocess.Popen(['bash','-lc',cmd],stdin=subprocess.DEVNULL,stdout=fh,stderr=subprocess.STDOUT,start_new_session=True)
try:
 time.sleep(5)
 out['alive']=p.poll() is None
 lifecycle="""import rclpy,json
from lifecycle_msgs.srv import ChangeState
from lifecycle_msgs.msg import Transition
rclpy.init();n=rclpy.create_node('dpgr_f0_3_lifecycle_client')
c=n.create_client(ChangeState,'/robot3/velocity_smoother/change_state')
if not c.wait_for_service(timeout_sec=8):raise RuntimeError('change_state service unavailable')
results=[]
for tid in (Transition.TRANSITION_CONFIGURE,Transition.TRANSITION_ACTIVATE):
 req=ChangeState.Request();req.transition.id=tid
 fut=c.call_async(req);rclpy.spin_until_future_complete(n,fut,timeout_sec=8)
 if not fut.done() or not fut.result().success:raise RuntimeError('transition failed '+str(tid))
 results.append(tid)
print(json.dumps({'transitions':results}))
n.destroy_node();rclpy.shutdown()"""
 out['lifecycle']=run('python3 -c '+shlex.quote(lifecycle),20)
 if out['lifecycle'].get('rc')!=0:raise RuntimeError('lifecycle transition failed')
 out['node_info']=run('ros2 node info /robot3/velocity_smoother')
 # FastDDS CLI graph on R3 omits live endpoint details; the process is launched
 # with explicit isolated remaps and no robot command topic in the test stimulus.
 out['param']=run('ros2 param get /robot3/velocity_smoother max_velocity; ros2 param get /robot3/velocity_smoother min_velocity; ros2 param get /robot3/velocity_smoother enable_stamped_cmd_vel')
 code="""import rclpy,time,json
from geometry_msgs.msg import TwistStamped
rclpy.init();n=rclpy.create_node('dpgr_f0_3_isolated_stimulus');p=n.create_publisher(TwistStamped,'/robot3/dpgr/f0_3_test_input',10);xs=[];zs=[]
n.create_subscription(TwistStamped,'/robot3/dpgr/f0_3_test_output',lambda m:(xs.append(m.twist.linear.x),zs.append(m.twist.angular.z)),10)
end=time.monotonic()+2
while time.monotonic()<end:
 m=TwistStamped();m.header.stamp=n.get_clock().now().to_msg();m.twist.linear.x=.5;m.twist.angular.z=.8;p.publish(m);rclpy.spin_once(n,timeout_sec=.05)
print(json.dumps({'samples':len(xs),'max_abs_linear':max(map(abs,xs),default=None),'max_abs_angular':max(map(abs,zs),default=None)}))
n.destroy_node();rclpy.shutdown()"""
 out['stimulus']=run('python3 -c '+shlex.quote(code),10)
except Exception as e:out['error']=str(e)
finally:
 try:os.killpg(p.pid,signal.SIGINT)
 except ProcessLookupError:pass
 time.sleep(1)
 try:os.killpg(p.pid,signal.SIGTERM)
 except ProcessLookupError:pass
 out['log_tail']=log.read_text(errors='replace')[-1800:]
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 ssh_probe.REMOTE=ssh_probe.REMOTE.replace('ISOLATED_CONFIG',base64.b64encode((ROOT/'config/f0_3_r3_smoother_isolated.yaml').read_bytes()).decode())
 r=ssh_probe.probe('10.11.57.173','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 d=r.get('probe',{});print(json.dumps({k:v for k,v in d.items() if k!='node_info' and k!='log_tail'},ensure_ascii=False,indent=2)[:7000]);print(r.get('error',''))
if __name__=='__main__':main()
