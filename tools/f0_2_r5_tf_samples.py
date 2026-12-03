#!/usr/bin/env python3
"""Collect small TF/scan/odom timestamp samples on R5 without motion."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,os,pathlib,subprocess,time
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000009477a2e3':raise RuntimeError('not R5')
code="""import rclpy,time,json
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
from tf2_msgs.msg import TFMessage
from sensor_msgs.msg import LaserScan
from nav_msgs.msg import Odometry
rclpy.init();n=Node("dpgr_r5_tf_probe");out={"now":time.time(),"tf":[],"static":[],"scan":[],"odom":[]}
q=QoSProfile(depth=100,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.VOLATILE)
qs=QoSProfile(depth=100,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.TRANSIENT_LOCAL)
def ts(h):return round(h.stamp.sec+h.stamp.nanosec/1e9,3)
def tfcb(m,key):
 for x in m.transforms:
  v={"parent":x.header.frame_id,"child":x.child_frame_id,"stamp":ts(x.header),"age":round(time.time()-ts(x.header),3)}
  if v not in out[key] and len(out[key])<60:out[key].append(v)
n.create_subscription(TFMessage,"/robot5/tf",lambda m:tfcb(m,"tf"),q)
n.create_subscription(TFMessage,"/robot5/tf_static",lambda m:tfcb(m,"static"),qs)
n.create_subscription(LaserScan,"/robot5/scan",lambda m:out["scan"].append({"frame":m.header.frame_id,"stamp":ts(m.header),"age":round(time.time()-ts(m.header),3)}) if len(out["scan"])<8 else None,q)
n.create_subscription(Odometry,"/robot5/odom",lambda m:out["odom"].append({"frame":m.header.frame_id,"child":m.child_frame_id,"stamp":ts(m.header),"age":round(time.time()-ts(m.header),3)}) if len(out["odom"])<8 else None,q)
end=time.monotonic()+8
while time.monotonic()<end:rclpy.spin_once(n,timeout_sec=.1)
print(json.dumps(out))
n.destroy_node();rclpy.shutdown()"""
p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; python3 -c '+__import__('shlex').quote(code)],capture_output=True,text=True,timeout=20)
if p.returncode:raise RuntimeError(p.stderr[-2000:])
print(p.stdout.strip())
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 r=ssh_probe.probe('10.11.57.175','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:10000])
if __name__=='__main__':main()
