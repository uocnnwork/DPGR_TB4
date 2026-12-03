#!/usr/bin/env python3
"""Set R4 wall clock from the host after checking its Pi serial; log evidence."""
import argparse,getpass,json,shlex,time
from pathlib import Path
import pexpect

ROOT=Path(__file__).resolve().parents[1]
REMOTE=r'''set -e
serial=$(tr -d '\000\n' </proc/device-tree/serial-number)
test "$serial" = "100000006fcd8c34"
printf 'BEFORE='; date -u -Is
sudo -p 'DPGR_SUDO_PASSWORD:' -v
printf 'DPGR_READY\n'
IFS= read -r stamp
sudo -n date -u -s "@$stamp"
printf 'AFTER='; date -u -Is
printf 'EPOCH='; date -u +%s.%N
timedatectl show -p NTP -p NTPSynchronized
'''
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 password=getpass.getpass('R4 SSH/sudo password: ')
 known=ROOT/'known_hosts'
 argv=['ssh','-tt','-o','PreferredAuthentications=password','-o','PubkeyAuthentication=no',
       '-o','StrictHostKeyChecking=accept-new','-o',f'UserKnownHostsFile={known}',
       '-o','ConnectTimeout=6','ubuntu@10.11.57.174','bash','-lc',shlex.quote(REMOTE)]
 child=pexpect.spawn(argv[0],argv[1:],encoding='utf-8',timeout=30,echo=False)
 result={'host_before_epoch_s':time.time(),'remote_ip':'10.11.57.174',
         'expected_serial':'100000006fcd8c34'}
 try:
  child.expect('[Pp]assword:');child.sendline(password)
  idx=child.expect(['DPGR_SUDO_PASSWORD:','DPGR_READY',pexpect.EOF])
  if idx==0:
   child.sendline(password)
   child.expect('DPGR_READY')
  elif idx==2:raise RuntimeError('remote command ended before time sync: '+child.before[-600:])
  result['remote_before_text']=child.before[-500:]
  sent=time.time()
  child.sendline(f'{sent:.9f}')
  child.expect(pexpect.EOF)
  result['host_sent_epoch_s']=sent
  result['host_after_epoch_s']=time.time()
  result['remote_result']=child.before[-1500:]
  child.close()
  result['ssh_exit']=child.exitstatus
 finally:
  child.close(force=True)
 a.out.parent.mkdir(parents=True,exist_ok=True)
 a.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps({k:v for k,v in result.items() if k!='remote_before_text'},ensure_ascii=False))
if __name__=='__main__':main()
