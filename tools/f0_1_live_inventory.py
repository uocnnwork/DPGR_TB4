#!/usr/bin/env python3
"""Read-only live F0.1 inventory on all five TB4s; save one file per robot."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import getpass
import json
from pathlib import Path

import f0_remote_probe as ssh_probe

ROOT = Path(__file__).resolve().parents[1]
ssh_probe.REMOTE = r'''
import json,os,pathlib,platform,subprocess,time
base=pathlib.Path.home()/'DPGR_TB4'
env={**os.environ,'ROS_LOG_DIR':str(base/'logs/f0'),'ROS2CLI_DISABLE_DAEMON':'1'}
def run(cmd,timeout=8,ros=False):
 try:
  if ros:cmd='source /etc/turtlebot4/setup.bash >/dev/null 2>&1; '+cmd
  p=subprocess.run(['bash','-lc',cmd],env=env,capture_output=True,text=True,timeout=timeout)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-5000:]}
 except subprocess.TimeoutExpired as e:return {'error':'timeout','out':(e.stdout or b'').decode(errors='replace')[-3000:] if isinstance(e.stdout,bytes) else (e.stdout or '')[-3000:]}
 except OSError as e:return {'error':str(e)}
serial=(pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n'))
out={'serial':serial,'hostname':platform.node(),'utc_s':time.time(),'date':run('date -u -Is'),
     'boot_id':run('cat /proc/sys/kernel/random/boot_id'),
     'os':run('cat /etc/os-release'),'kernel':platform.release(),
     'model':pathlib.Path('/proc/device-tree/model').read_text().strip('\x00\n'),
     'ros_env':run('printenv ROS_DISTRO RMW_IMPLEMENTATION ROS_DOMAIN_ID DISCOVERY_SERVER ROS_SUPER_CLIENT',ros=True),
     'ros_version':run('ros2 doctor --report',12,True),
     'tb4_packages':run("dpkg-query -W -f='${Package} ${Version}\\n' 'ros-jazzy-turtlebot4*' | head -35"),
     'disk':run('df -Pk "$HOME/DPGR_TB4"'),'battery_supply':run('ls -l /sys/class/power_supply'),
     'radio':{n:run(c) for n,c in {'driver':'readlink -f /sys/class/net/wlan0/device/driver',
              'iw_dev':'iw dev','iw_phy':'iw phy','iw_reg':'iw reg get',
              'phy':'readlink -f /sys/class/net/wlan0/phy80211',
              'wpa_socket':'ls -l /run/wpa_supplicant/p2p-dev-wlan0',
              'nmcli':'nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device status',
              'uuid':'nmcli -g GENERAL.CON-UUID device show wlan0'}.items()}}
topics=run('ros2 topic list -t',15,True)
if len(topics.get('out','').splitlines())<=2:
 out['topics_initial']=topics
 time.sleep(3)
 topics=run('ros2 topic list -t',15,True)
out['topics']=topics
names=topics.get('out','') if topics.get('rc')==0 else ''
rid=None
for i in range(1,6):
 if serial=={1:'1000000034433c48',2:'100000007cf13c87',3:'100000001e29ae6f',4:'100000006fcd8c34',5:'100000009477a2e3'}[i]:rid=i
out['robot_number']=rid
if rid:
 prefix='/robot'+str(rid)
 for key,suffix in {'odom':'/odom','battery':'/battery_state','scan':'/scan'}.items():
  topic=prefix+suffix
  if topic not in names:
   out[key]={'topic':topic,'present':False};continue
  entry={'topic':topic,'present':True,'info':run('ros2 topic info -v '+topic,10,True)}
  if key=='odom':
   entry['rate']=run('timeout 6 ros2 topic hz '+topic,9,True)
   entry['sample']=run('ros2 topic echo '+topic+' --once --field header --qos-durability volatile',10,True)
  elif key=='battery':entry['sample']=run('ros2 topic echo '+topic+' --once --qos-durability volatile',10,True)
  elif key=='scan':entry['sample']=run('ros2 topic echo '+topic+' --once --field header --qos-durability volatile',10,True)
  out[key]=entry
 out['actions']=run('ros2 action list -t',12,True)
print(json.dumps(out,ensure_ascii=False))
'''

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--ips',nargs='*',default=[f'10.11.57.{i}' for i in range(171,176)])
    a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
    password=getpass.getpass('SSH password: ')
    with ThreadPoolExecutor(max_workers=len(a.ips)) as pool:
        futures={pool.submit(ssh_probe.probe,ip,'ubuntu',password,ROOT/'known_hosts'):ip for ip in a.ips}
        for future in as_completed(futures):
            ip=futures[future]
            result=future.result()
            (a.out/(ip+'.json')).write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
            if 'probe' in result:
                v=result['probe']
                print(ip,v.get('serial'),v.get('ros_env',{}).get('out','').replace('\n',' '),
                      {k:v.get(k,{}).get('sample',{}).get('rc') for k in ('odom','battery','scan')},flush=True)
            else:print(ip,'ERROR',result.get('error'),flush=True)

if __name__=='__main__':main()
