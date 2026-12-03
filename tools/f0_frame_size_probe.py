#!/usr/bin/env python3
"""Measure one live TB4 camera frame and DPGR JPEG size; never save image bytes."""
import argparse
import base64
import getpass
import json
from pathlib import Path
import shlex

import f0_remote_probe as ssh_probe

ROOT = Path(__file__).resolve().parents[1]
FRAME_CODE = r'''
import json,os,subprocess,time
import cv2
from cv_bridge import CvBridge
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Image
from std_srvs.srv import Trigger

rclpy.init()
node=Node('dpgr_f0_frame_size_probe')
result=[]
def got(msg):
    try:
        image=CvBridge().imgmsg_to_cv2(msg,desired_encoding='bgr8')
        ok,jpeg=cv2.imencode('.jpg',image,[cv2.IMWRITE_JPEG_QUALITY,80])
        if not ok: raise ValueError('JPEG encode failed')
        result.append({'width':msg.width,'height':msg.height,'encoding':msg.encoding,
                       'step_bytes':msg.step,'raw_data_bytes':len(msg.data),
                       'jpeg_quality':80,'jpeg_bytes':len(jpeg.tobytes()),
                       'capture_stamp_ns':msg.header.stamp.sec*1000000000+msg.header.stamp.nanosec,
                       'receive_utc_ns':time.time_ns()})
    except Exception as exc:
        result.append({'error':type(exc).__name__,'detail':str(exc)})
sub=node.create_subscription(Image,'/robot5/oakd/rgb/preview/image_raw',got,10)
def invoke(name):
    client=node.create_client(Trigger,name)
    if not client.wait_for_service(timeout_sec=5):
        try:
            p=subprocess.run(['ros2','service','call',name,'std_srvs/srv/Trigger','{}'],
                             stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,
                             timeout=12,check=False)
            return {'cli_rc':p.returncode,'cli_out':p.stdout[-700:]}
        except subprocess.TimeoutExpired:
            return {'error':'service_unavailable','cli_timeout_s':12,
                    'visible_oakd_services':[n for n,t in node.get_service_names_and_types() if '/oakd/' in n],
                    'ros_domain_id':os.environ.get('ROS_DOMAIN_ID'),
                    'rmw':os.environ.get('RMW_IMPLEMENTATION')}
    future=client.call_async(Trigger.Request())
    until=time.monotonic()+12
    while not future.done() and time.monotonic()<until:
        rclpy.spin_once(node,timeout_sec=0.5)
    if not future.done():return {'error':'service_timeout'}
    reply=future.result()
    return {'success':reply.success,'message':reply.message}
started=invoke('/robot5/oakd/start_camera')
start_ok=started.get('success') or (started.get('cli_rc')==0 and 'success=True' in started.get('cli_out',''))
if start_ok:
    until=time.monotonic()+20
    while not result and time.monotonic()<until:
        rclpy.spin_once(node,timeout_sec=0.5)
    measured=result[0] if result else {'error':'frame_timeout'}
else:
    measured={'error':'camera_start_failed'}
stopped=invoke('/robot5/oakd/stop_camera')
print(json.dumps({'start':started,'frame':measured,'restore_stop':stopped},ensure_ascii=False))
node.destroy_node()
rclpy.shutdown()
'''
quoted = shlex.quote(FRAME_CODE)
ssh_probe.REMOTE = '''
import json,os,pathlib,subprocess
base=pathlib.Path.home()/'DPGR_TB4'
env={**os.environ,'ROS_LOG_DIR':str(base/'logs/f0'),'ROS2CLI_DISABLE_DAEMON':'1'}
cmd='source /etc/turtlebot4/setup.bash >/dev/null 2>&1; python3 -c '+'''+repr(quoted)+'''
try:
 p=subprocess.run(['bash','-lc',cmd],env=env,text=True,stdout=subprocess.PIPE,
                  stderr=subprocess.PIPE,timeout=75,check=False)
 print(json.dumps({'rc':p.returncode,'frame':json.loads(p.stdout.strip().splitlines()[-1]),
                   'stderr':p.stderr[-1000:]}))
except Exception as e:
 print(json.dumps({'error':type(e).__name__}))
'''


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--ip',default='10.11.57.175')
    a=p.parse_args()
    a.out.parent.mkdir(parents=True,exist_ok=True)
    password=getpass.getpass('SSH password: ')
    result=ssh_probe.probe(a.ip,'ubuntu',password,ROOT/'known_hosts')
    a.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    main()
