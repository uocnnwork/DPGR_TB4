#!/usr/bin/env python3
"""Test odom->LiDAR transform at actual R5 scan times."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess,shlex
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000009477a2e3':raise RuntimeError('not R5')
code="""import json,time,rclpy,tf2_ros
from rclpy.node import Node
from rclpy.qos import QoSProfile,ReliabilityPolicy
from rclpy.time import Time
from rclpy.duration import Duration
from sensor_msgs.msg import LaserScan
rclpy.init();n=Node('dpgr_scan_tf_check');b=tf2_ros.Buffer(cache_time=Duration(seconds=10));l=tf2_ros.TransformListener(b,n,spin_thread=True)
sc=[]
q=QoSProfile(depth=10,reliability=ReliabilityPolicy.RELIABLE)
n.create_subscription(LaserScan,'/robot5/scan',lambda m:sc.append(m.header.stamp) if len(sc)<10 else None,q)
end=time.monotonic()+6
while time.monotonic()<end:rclpy.spin_once(n,timeout_sec=.1)
out=[]
for stamp in sc[:5]:
 t=Time.from_msg(stamp)
 try:
  x=b.lookup_transform('odom','rplidar_link',t,timeout=Duration(seconds=.3))
  out.append({'stamp':stamp.sec+stamp.nanosec/1e9,'ok':True,'tf_stamp':x.header.stamp.sec+x.header.stamp.nanosec/1e9})
 except Exception as e:out.append({'stamp':stamp.sec+stamp.nanosec/1e9,'error':str(e)})
print(json.dumps({'now':time.time(),'scans':out}))
n.destroy_node();rclpy.shutdown()"""
p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; python3 -c '+shlex.quote(code)+' --ros-args -r /tf:=/robot5/tf -r /tf_static:=/robot5/tf_static'],capture_output=True,text=True,timeout=25)
print(json.dumps({'serial':s,'rc':p.returncode,'stdout':p.stdout[-5000:],'stderr':p.stderr[-5000:]}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 r=ssh_probe.probe('10.11.57.175','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:8000])
if __name__=='__main__':main()
