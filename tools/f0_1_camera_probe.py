#!/usr/bin/env python3
"""Read-only F0.1-C camera probe: explicit ROS Image subscriptions and metadata."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import getpass
import json
from pathlib import Path
import f0_remote_probe as ssh_probe

ROOT = Path(__file__).resolve().parents[1]
ssh_probe.REMOTE = r'''
import json, os, pathlib, subprocess, shlex, time
base=pathlib.Path.home()/'DPGR_TB4';(base/'logs/f0').mkdir(parents=True,exist_ok=True)
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
ids={'1000000034433c48':1,'100000007cf13c87':2,'100000001e29ae6f':3,'100000006fcd8c34':4,'100000009477a2e3':5}
rid=ids[serial];ns=f'/robot{rid}'
def run(cmd,timeout=12):
 try:
  p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0" ROS2CLI_DISABLE_DAEMON=1 ROS_SUPER_CLIENT=True; '+cmd],capture_output=True,text=True,timeout=timeout)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-12000:]}
 except subprocess.TimeoutExpired:return {'rc':124,'out':'timeout'}
code=r"""
import json,time,cv2,rclpy
from sensor_msgs.msg import Image,CompressedImage
from rclpy.qos import QoSProfile,ReliabilityPolicy,DurabilityPolicy
from rclpy.node import Node
from cv_bridge import CvBridge
rclpy.init();n=Node('dpgr_f0_camera_probe');bridge=CvBridge();out=[];seen=set()
ns='__NS__'
topic=ns+'/oakd/rgb/preview/image_raw'
def got(m,kind):
 try:
  stamp=m.header.stamp.sec*1000000000+m.header.stamp.nanosec
  if (kind,stamp) in seen:return
  seen.add((kind,stamp))
  if sum(x.get('kind')=='raw' for x in out)>=10 and kind=='raw':return
  if sum(x.get('kind')=='compressed' for x in out)>=2 and kind=='compressed':return
  b=bytes(m.data)
  if kind=='raw':
   img=bridge.imgmsg_to_cv2(m,desired_encoding='bgr8');ok,j=cv2.imencode('.jpg',img,[cv2.IMWRITE_JPEG_QUALITY,80])
   if not ok:raise ValueError('JPEG encode failed')
   width,height,encoded=m.width,m.height,len(j)
  else:
   decoded=cv2.imdecode(__import__('numpy').frombuffer(b,dtype='uint8'),cv2.IMREAD_COLOR)
   if decoded is None:raise ValueError('decode failed')
   height,width=decoded.shape[:2];encoded=len(b)
  out.append({'kind':kind,'topic':topic if kind=='raw' else topic+'/compressed',
              'width':width,'height':height,'encoding':getattr(m,'encoding',getattr(m,'format',None)),
              'raw_bytes':len(b),'jpeg_quality_80_bytes':encoded,
              'stamp_ns':stamp,
              'receive_ns':time.time_ns()})
 except Exception as e:out.append({'error':type(e).__name__,'detail':str(e)[:150]})
subs=[]
for reliability in (ReliabilityPolicy.RELIABLE,ReliabilityPolicy.BEST_EFFORT):
 q=QoSProfile(depth=5,reliability=reliability,durability=DurabilityPolicy.VOLATILE)
 subs.append(n.create_subscription(Image,topic,lambda m:got(m,'raw'),q))
 subs.append(n.create_subscription(CompressedImage,topic+'/compressed',lambda m:got(m,'compressed'),q))
until=time.monotonic()+10
while time.monotonic()<until and sum(x.get('kind')=='raw' for x in out)<10:rclpy.spin_once(n,timeout_sec=0.25)
raw=[x for x in out if x.get('kind')=='raw']
span=(raw[-1]['stamp_ns']-raw[0]['stamp_ns'])/1e9 if len(raw)>1 else 0
print(json.dumps({'samples':out[:12],'observed_count':len(out),'raw_distinct':len(raw),
 'raw_fps':(len(raw)-1)/span if span>0 else None,
 'graph_publishers':[(name,types) for name,types in n.get_topic_names_and_types() if 'oakd' in name][:30]}))
n.destroy_node();rclpy.shutdown()
""".replace('__NS__',ns)
sample=run('python3 -c '+shlex.quote(code),20)
out={'robot_id':f'R{rid}','serial':serial,'env':run('printenv RMW_IMPLEMENTATION ROS_DOMAIN_ID ROS_DISCOVERY_SERVER ROS_SUPER_CLIENT',5),
     'usb':run('lsusb | grep -Ei "movidius|intel|03e7" || true',5),
     'camera_process':run('ps -eo pid,args | grep -E "[o]akd|[d]epthai" | head -15',5),
     'camera_topics':run('ros2 topic list -t | grep -E "oakd|image" || true',12),
     'camera_info':run(f'ros2 topic info -v {ns}/oakd/rgb/preview/image_raw',12),
     'camera_services':run('ros2 service list -t | grep -E "oakd.*(start_camera|stop_camera)" || true',12),
     'sample':sample}
print(json.dumps(out,ensure_ascii=False))
'''

def main():
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('ips',nargs='+')
    a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
    password=getpass.getpass('SSH password: ')
    with ThreadPoolExecutor(max_workers=len(a.ips)) as pool:
        fs={pool.submit(ssh_probe.probe,ip,'ubuntu',password,ROOT/'known_hosts'):ip for ip in a.ips}
        for future in as_completed(fs):
            ip=fs[future];v=future.result();(a.out/(ip+'.json')).write_text(json.dumps(v,indent=2,ensure_ascii=False)+'\n')
            d=v.get('probe',{});print(ip,d.get('robot_id'),'sample',d.get('sample',{}).get('rc'),
                                   d.get('sample',{}).get('out','')[-250:],v.get('error'),flush=True)
if __name__=='__main__':main()
