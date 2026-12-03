#!/usr/bin/env python3
"""Check the interactive TB4 ROS graph before any motion command."""
import argparse
import getpass
import json
from pathlib import Path
import pexpect

ROOT=Path(__file__).resolve().parents[1]
def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--ip',default='10.11.57.171')
 p.add_argument('--out',type=Path,required=True)
 a=p.parse_args();a.out.parent.mkdir(parents=True,exist_ok=True)
 pwd=getpass.getpass('SSH password: ')
 remote=('source /etc/turtlebot4/setup.bash; '
         'echo ROS_SUPER_CLIENT=$ROS_SUPER_CLIENT; '
         'printenv ROS_DOMAIN_ID RMW_IMPLEMENTATION ROS_DISCOVERY_SERVER; '
         'ros2 topic list -t; ros2 action list -t')
 args=['-tt','-o','PreferredAuthentications=password','-o','PubkeyAuthentication=no',
       '-o','StrictHostKeyChecking=accept-new','-o',f'UserKnownHostsFile={ROOT/"known_hosts"}',
       '-o','ConnectTimeout=7',f'ubuntu@{a.ip}',remote]
 child=pexpect.spawn('ssh',args,encoding='utf-8',timeout=90)
 try:
  c=child.expect(['[Pp]assword:',pexpect.EOF,pexpect.TIMEOUT])
  if c==0:
   child.sendline(pwd)
   child.expect(pexpect.EOF)
  output=child.before
  child.close()
  result={'ip':a.ip,'exit':child.exitstatus,'output':output[-20000:]}
 except Exception as e:
  child.close(force=True)
  result={'ip':a.ip,'error':type(e).__name__,'output':child.before[-2000:]}
 a.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
 print(result['output'][-4000:])
if __name__=='__main__':main()
