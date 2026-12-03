#!/usr/bin/env python3
"""Remove the exact orphan GO interface created by the bounded R1 trial."""
import getpass
from f1_4_remote import sudo_remote, python_remote

CHECK = r'''
import subprocess,json
p=subprocess.run(['iw','dev'],capture_output=True,text=True)
print(json.dumps({'orphan_present':'Interface p2p-wlan0-0' in p.stdout,
                  'p2p_go':'type P2P-GO' in p.stdout}))
'''

if __name__=='__main__':
 password=getpass.getpass('SSH/sudo password: ')
 ip='10.11.57.171'
 r=sudo_remote(ip,password,['iw','dev','p2p-wlan0-0','del'])
 print('delete_orphan',r['rc'],r['out'],flush=True)
 print('check',python_remote(ip,password,CHECK),flush=True)
