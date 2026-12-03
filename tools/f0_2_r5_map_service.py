#!/usr/bin/env python3
"""Query live SLAM map dimensions without dumping occupancy data."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess,shlex
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000009477a2e3':raise RuntimeError('not R5')
code="""import json,time,rclpy
from nav_msgs.srv import GetMap
rclpy.init();n=rclpy.create_node('dpgr_r5_map_service_check');c=n.create_client(GetMap,'/robot5/slam_toolbox/dynamic_map')
if not c.wait_for_service(timeout_sec=5):raise RuntimeError('no map service')
f=c.call_async(GetMap.Request());rclpy.spin_until_future_complete(n,f,timeout_sec=8)
if not f.done():raise RuntimeError('map service timeout')
m=f.result().map
print(json.dumps({'stamp':m.header.stamp.sec+m.header.stamp.nanosec/1e9,'frame':m.header.frame_id,'width':m.info.width,'height':m.info.height,'resolution':m.info.resolution,'unknown':sum(1 for x in m.data if x<0),'free':sum(1 for x in m.data if x==0),'occupied':sum(1 for x in m.data if x>0)}))
n.destroy_node();rclpy.shutdown()"""
p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=20)
print(json.dumps({'serial':s,'rc':p.returncode,'stdout':p.stdout[-3000:],'stderr':p.stderr[-3000:]}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 r=ssh_probe.probe('10.11.57.175','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:5000])
if __name__=='__main__':main()
