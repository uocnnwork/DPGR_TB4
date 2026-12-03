#!/usr/bin/env python3
"""Capture one R2 camera frame before exclusive WFD for the F3.2 load trial."""
import base64
import getpass
import json
import shlex

from f1_4_remote import remote


CAPTURE = r'''
import hashlib,json,pathlib,time
import cv2,rclpy
from cv_bridge import CvBridge
from sensor_msgs.msg import Image
from rclpy.node import Node
from rclpy.qos import QoSProfile,ReliabilityPolicy,DurabilityPolicy
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if serial!='100000007cf13c87':raise RuntimeError('R2 serial mismatch')
rclpy.init();n=Node('dpgr_f32_capture');bridge=CvBridge();frames=[]
q=QoSProfile(depth=5,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.VOLATILE)
def got(m):
 if frames:return
 image=bridge.imgmsg_to_cv2(m,desired_encoding='bgr8')
 ok,encoded=cv2.imencode('.jpg',image,[cv2.IMWRITE_JPEG_QUALITY,80])
 if ok:frames.append((encoded.tobytes(),m.header.stamp.sec*1000000000+m.header.stamp.nanosec))
n.create_subscription(Image,'/robot2/oakd/rgb/preview/image_raw',got,q)
deadline=time.monotonic()+12
while not frames and time.monotonic()<deadline:rclpy.spin_once(n,timeout_sec=0.25)
n.destroy_node();rclpy.shutdown()
if not frames:raise TimeoutError('R2 camera has no frame before WFD')
data,stamp=frames[0];path=pathlib.Path('/home/ubuntu/DPGR_TB4/state/f3_2_r2_payload.jpg')
path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
meta={'capture_utc_ns':stamp,'sha256':hashlib.sha256(data).hexdigest(),
      'bytes':len(data),'source':'R2 camera pre-run F3.2 contention payload'}
pathlib.Path(str(path)+'.json').write_text(json.dumps(meta,indent=2)+'\n')
print(json.dumps(meta))
'''


def main():
    password = getpass.getpass('R2 SSH password: ')
    encoded = base64.b64encode(CAPTURE.encode()).decode()
    command = ('source /etc/turtlebot4/setup.bash; '
               'export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f3_2" '
               'ROS2CLI_DISABLE_DAEMON=1 ROS_SUPER_CLIENT=True; '
               'python3 -c ' + shlex.quote(
                   f'exec(__import__("base64").b64decode("{encoded}"))'))
    result = remote('10.11.57.172', password, 'bash -lc ' + shlex.quote(command),
                    timeout=30)
    print(result['rc'], result['out'][-1200:])
    if result['rc']:
        raise SystemExit(result['rc'])


if __name__ == '__main__':
    main()
