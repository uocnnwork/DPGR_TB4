#!/usr/bin/env python3
"""Collect bounded F1.4 pair logs with remote SHA-256 verification."""
import argparse
import getpass
import hashlib
import json
from pathlib import Path
import shlex
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dpgr_tb4.ops import _transfer
from f1_4_remote import sudo_remote

ROOT = Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser()
    p.add_argument('run_id')
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--pair',choices=('r1r5','r2r5','r2r1','r5r1','r2r1r5'),default='r1r5')
    a=p.parse_args()
    out=a.out/a.run_id
    out.mkdir(parents=True,exist_ok=True)
    password=getpass.getpass('SSH password: ')
    result={}
    pairs={'r1r5':(('R1','10.11.57.171'),('R5','10.11.57.175')),
           'r2r5':(('R2','10.11.57.172'),('R5','10.11.57.175')),
           'r2r1':(('R2','10.11.57.172'),('R1','10.11.57.171')),
           'r5r1':(('R5','10.11.57.175'),('R1','10.11.57.171')),
           'r2r1r5':(('R2','10.11.57.172'),('R1','10.11.57.171'),
                     ('R5','10.11.57.175'))}
    for rid,ip in pairs[a.pair]:
        dest=out/rid
        dest.mkdir(exist_ok=True)
        # Agent trials run as root while owning wlan0. Release read access only
        # for this run's project-local logs; no global service or file is changed.
        remote_folder=f'/home/ubuntu/DPGR_TB4/logs/{a.run_id}/{rid}'
        access=sudo_remote(ip,password,['chown','-R','ubuntu:ubuntu',remote_folder],timeout=30)
        if access['rc']:
            result[rid]={'verified':False,'reason':'log_access_failed','detail':access['out'][-300:]}
            continue
        opts='-o StrictHostKeyChecking=accept-new -o UserKnownHostsFile='+shlex.quote(str(ROOT/'known_hosts'))
        src=f'ubuntu@{ip}:DPGR_TB4/logs/{a.run_id}/{rid}/'
        transfer=_transfer(['rsync','-a','-e','ssh '+opts,src,str(dest)+'/'],password,90)
        hashes={str(f.relative_to(dest)):hashlib.sha256(f.read_bytes()).hexdigest()
                for f in dest.rglob('*') if f.is_file()}
        remote_cmd='cd "$HOME/DPGR_TB4/logs/'+a.run_id+'/'+rid+'" && sha256sum *'
        verify=_transfer(['ssh','-o','StrictHostKeyChecking=accept-new','-o',
                         'UserKnownHostsFile='+str(ROOT/'known_hosts'),
                         f'ubuntu@{ip}',remote_cmd],password,20)
        remote_hashes={line.split()[-1]:line.split()[0] for line in verify.stdout.splitlines()
                       if len(line.split())==2 and len(line.split()[0])==64}
        result[rid]={'transfer_rc':transfer.returncode,'verify_rc':verify.returncode,
                     'file_count':len(hashes),'verified':bool(hashes) and hashes==remote_hashes,
                     'hashes':hashes}
    (out/'pair-collection.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))

if __name__=='__main__':main()
