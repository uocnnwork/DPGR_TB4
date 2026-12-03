#!/usr/bin/env python3
"""TB4 F0 probe over password SSH; store evidence only in this project.

The only remote mutation is creation of empty directories under ~/DPGR_TB4.
No network, DDS, ROS or WFD configuration is changed.
"""
import argparse
import base64
import getpass
import json
import os
from pathlib import Path
import pexpect
import shlex

ROOT = Path(__file__).resolve().parents[1]
REMOTE = r'''
import json, os, pathlib, platform, subprocess, time
from pathlib import Path
base=Path.home()/'DPGR_TB4'
for subdir in ('bin','config','logs/f0','runs','spool','state','tmp'):
    (base/subdir).mkdir(parents=True,exist_ok=True)
def run(argv, timeout=8):
    try:
        x=subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                         text=True,timeout=timeout,check=False,
                         env={**os.environ,'ROS_LOG_DIR':str(base/'logs/f0'),
                              'ROS2CLI_DISABLE_DAEMON':'1'})
        return {'rc':x.returncode,'out':x.stdout[-12000:]}
    except (OSError,subprocess.TimeoutExpired) as e:
        return {'error':type(e).__name__}
ros_prefix='source /etc/turtlebot4/setup.bash >/dev/null 2>&1 || source /opt/ros/jazzy/setup.bash >/dev/null 2>&1; '
def ros(command, timeout=12):
    return run(['bash','-lc',ros_prefix+'export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; '+command],timeout)
def read(path):
    try:return Path(path).read_text(errors='replace').strip()
    except OSError:return None
out={'utc_s':time.time(),'hostname':platform.node(),'kernel':platform.release(),
     'os_release':read('/etc/os-release'),'model':read('/proc/device-tree/model'),
     'serial':read('/proc/device-tree/serial-number'),
     'project_dir':str(base),'project_dir_exists':base.is_dir(),
     'radio':{},'ros':{}}
for name,cmd in {
    'ip_json':['ip','-j','address'],
    'nmcli_devices':['nmcli','-t','-f','DEVICE,TYPE,STATE,CONNECTION','device','status'],
    'wlan_uuid':['nmcli','-g','GENERAL.CON-UUID','device','show','wlan0'],
    'iw_dev':['iw','dev'],
    'iw_phy':['iw','phy'],
    'iw_reg':['iw','reg','get'],
    'wlan_driver':['readlink','-f','/sys/class/net/wlan0/device/driver'],
    'disk':['df','-Pk',str(base)],
    'memory':['free','-m'],
    'cpu':['cat','/proc/cpuinfo'],
    'wpa_sockets':['ls','-la','/run/wpa_supplicant'],
}.items(): out['radio'][name]=run(cmd)
out['ros']['env']=ros('printenv ROS_DISTRO RMW_IMPLEMENTATION ROS_DOMAIN_ID CYCLONEDDS_URI FASTRTPS_DEFAULT_PROFILES_FILE DISCOVERY_SERVER')
out['ros']['topics']=ros('ros2 topic list -t',20)
out['ros']['actions']=ros('ros2 action list -t',20)
out['ros']['topics_domain0']=ros('ROS_DOMAIN_ID=0 ros2 topic list -t',20)
out['ros']['topics_domain32']=ros('ROS_DOMAIN_ID=32 ros2 topic list -t',20)
addresses=out['radio']['ip_json'].get('out','')
rid=None
for ending in range(171,176):
    if '10.11.57.'+str(ending) in addresses:
        rid='R'+str(ending-170)
        break
if rid:
    evidence=base/'logs/f0'/f'{rid}-before-20261118.json'
    if not evidence.exists():
        f0=base/'src/DPGR_TB4/tools/f0.py'
        out['f0_inventory_run']=ros('python3 '+str(f0)+' inventory --robot-id '+rid+
                                    ' --output '+str(evidence),90)
    else:
        out['f0_inventory_run']={'rc':0,'out':'existing evidence retained'}
    if evidence.exists():
        out['f0_inventory']=json.loads(evidence.read_text())
    if rid=='R5':
        out['ros']['camera_header']=ros(
            'ros2 topic echo /robot5/oakd/rgb/preview/image_raw --once --field header',12)
print(json.dumps(out,ensure_ascii=False))
'''


def probe(ip, user, password, known_hosts):
    encoded = base64.b64encode(REMOTE.encode()).decode()
    remote = 'python3 -c ' + shlex.quote('exec(__import__("base64").b64decode("'+encoded+'"))')
    cmd = ['ssh','-o','PreferredAuthentications=password','-o','PubkeyAuthentication=no',
           '-o','StrictHostKeyChecking=accept-new','-o',f'UserKnownHostsFile={known_hosts}',
           '-o','ConnectTimeout=6',f'{user}@{ip}',remote]
    child = pexpect.spawn(cmd[0],cmd[1:],encoding='utf-8',timeout=150)
    try:
        choice=child.expect(['[Pp]assword:',pexpect.EOF,pexpect.TIMEOUT])
        if choice==0:
            child.sendline(password)
            child.expect(pexpect.EOF)
        raw=child.before.strip()
        child.close()
        if child.exitstatus != 0:
            return {'ip':ip,'error':raw[-1200:],'ssh_exit':child.exitstatus}
        return {'ip':ip,'probe':json.loads(raw)}
    except Exception as e:
        child.close(force=True)
        return {'ip':ip,'error':str(e),'output':child.before[-1200:]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--user',default='ubuntu')
    p.add_argument('ips',nargs='+')
    a=p.parse_args()
    a.out.mkdir(parents=True,exist_ok=True)
    password=getpass.getpass('SSH password: ')
    known=ROOT/'known_hosts'
    for ip in a.ips:
        result=probe(ip,a.user,password,known)
        file=a.out/(ip+'.json')
        if file.exists():
            raise FileExistsError(file)
        file.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
        if 'probe' in result:
            r=result['probe']
            print(ip,r['hostname'],r['model'],r['serial'],
                  r['ros']['env'].get('out','').replace('\n',' '),flush=True)
        else:
            print(ip,'ERROR',result['error'],flush=True)


if __name__=='__main__':main()
