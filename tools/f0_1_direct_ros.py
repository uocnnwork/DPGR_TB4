#!/usr/bin/env python3
"""Explicit type subscriptions to distinguish FastDDS graph gaps from data gaps."""
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
import getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
rid={"1000000034433c48":1,"100000007cf13c87":2,"100000001e29ae6f":3,"100000009477a2e3":5}.get(serial)
def run(cmd,timeout=13):
 try:
  p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash >/dev/null 2>&1; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0" ROS_SUPER_CLIENT=True ROS2CLI_DISABLE_DAEMON=1; '+cmd],
                   capture_output=True,text=True,timeout=timeout)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-1300:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
out={'serial':serial,'rid':rid,'env':run('printenv ROS_DISCOVERY_SERVER ROS_SUPER_CLIENT RMW_IMPLEMENTATION ROS_DOMAIN_ID'),
     'topics_super':run('ros2 topic list -t',15)}
if rid:
 prefix='/robot'+str(rid)
 for key,suffix,typ,field in [('odom','/odom','nav_msgs/msg/Odometry','twist.twist.linear.x'),
                              ('battery','/battery_state','sensor_msgs/msg/BatteryState','percentage'),
                              ('scan','/scan','sensor_msgs/msg/LaserScan','header')]:
  out[key]=run('ros2 topic echo '+prefix+suffix+' '+typ+' --once --field '+field+' --qos-durability volatile',15)
print(json.dumps(out))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('ips',nargs='+');a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
 pwd=getpass.getpass('SSH password: ')
 with ThreadPoolExecutor(max_workers=len(a.ips)) as pool:
  fs={pool.submit(ssh_probe.probe,ip,'ubuntu',pwd,ROOT/'known_hosts'):ip for ip in a.ips}
  for f in as_completed(fs):
   ip=fs[f];v=f.result();(a.out/(ip+'.json')).write_text(json.dumps(v,indent=2)+'\n')
   d=v.get('probe',{});print(ip,{k:d.get(k,{}).get('rc',d.get(k,{}).get('error')) for k in ('topics_super','odom','battery','scan')},flush=True)
if __name__=='__main__':main()
