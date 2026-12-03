#!/usr/bin/env python3
"""Read-only radio and NetworkManager status on the F1.4 robot pair."""
import getpass
from f1_4_remote import python_remote

SOURCE = r'''
import json,subprocess
def run(*argv):
 try:
  p=subprocess.run(argv,capture_output=True,text=True,timeout=8)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-1500:]}
 except Exception as exc:return {'error':type(exc).__name__}
result={
 'devices':run('nmcli','-t','-f','DEVICE,TYPE,STATE,CONNECTION','device'),
 'interfaces':run('iw','dev'),
 'addresses':run('ip','-j','-4','addr'),
 'p2p_status':run('wpa_cli','-p','/run/wpa_supplicant','-i','p2p-dev-wlan0','status'),
 'wlan_status':run('wpa_cli','-p','/run/wpa_supplicant','-i','wlan0','status'),
}
print(json.dumps(result))
'''

if __name__ == '__main__':
 password=getpass.getpass('SSH password: ')
 for ip in ('10.11.57.171','10.11.57.175'):
  r=python_remote(ip,password,SOURCE)
  print(ip,r['rc'],r['out'],flush=True)
