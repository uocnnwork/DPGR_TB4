#!/usr/bin/env python3
"""Copy a versioned DPGR source snapshot only under ~/DPGR_TB4 on TB4 hosts."""
import argparse
import getpass
import hashlib
import io
import json
from pathlib import Path
import pexpect
import re
import shlex
import tarfile
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = ('dpgr_tb4', 'launch', 'config', 'resource', 'tools', 'tests',
           'scenarios', 'maps',
           'evidence/f2_3_20261122/f23-move-20261122c',
           'package.xml', 'setup.py', 'setup.cfg')


def snapshot(path):
    with tarfile.open(path, 'w:gz') as archive:
        for p in [*(ROOT / item for item in INCLUDE), *sorted(ROOT.glob('*.md'))]:
            paths = [p] if p.is_file() else sorted(p.rglob('*'))
            for file in paths:
                if not file.is_file() or '__pycache__' in file.parts or file.suffix == '.pyc':
                    continue
                data = file.read_bytes()
                info = tarfile.TarInfo('DPGR_TB4/' + str(file.relative_to(ROOT)))
                info.size = len(data)
                info.mode = 0o755 if file.stat().st_mode & 0o111 else 0o644
                # Fresh extraction time makes incremental colcon/setuptools
                # rebuild changed Python modules instead of retaining copies.
                info.mtime = int(time.time())
                archive.addfile(info, io.BytesIO(data))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def authenticated(argv, password):
    child=pexpect.spawn(argv[0],argv[1:],encoding='utf-8',timeout=45)
    child.setecho(False)
    try:
        choice=child.expect(['[Pp]assword:',pexpect.EOF,pexpect.TIMEOUT])
        if choice==0:
            child.sendline(password)
            child.expect(pexpect.EOF)
        # A one-character lab password can also occur inside a SHA-256 digest.
        # Redact only an echoed password line, not every matching character.
        out=re.sub(r'(?m)^\s*' + re.escape(password) + r'\s*$',
                   '[REDACTED]', child.before).strip()
        child.close()
        return child.exitstatus,out[-1500:]
    except Exception as e:
        child.close(force=True)
        return None,str(e)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--user',default='ubuntu')
    p.add_argument('ips',nargs='+')
    a=p.parse_args()
    a.out.mkdir(parents=True,exist_ok=True)
    import os
    password=os.environ.get('DPGR_SSH_PASSWORD') or getpass.getpass('SSH password: ')
    known=ROOT/'known_hosts'
    opts=['-o','PreferredAuthentications=password','-o','PubkeyAuthentication=no',
          '-o','StrictHostKeyChecking=accept-new','-o',f'UserKnownHostsFile={known}',
          '-o','ConnectTimeout=7']
    with tempfile.TemporaryDirectory(prefix='dpgr-f0-') as temp:
        archive=Path(temp)/'source.tar.gz'
        digest=snapshot(archive)
        filename=f'source-{digest[:12]}.tar.gz'
        for ip in a.ips:
            target=f'{a.user}@{ip}'
            # Reimaged robots do not yet have the project staging directory.
            rc,output=authenticated(['ssh',*opts,target,
                'mkdir -p "$HOME/DPGR_TB4/tmp" "$HOME/DPGR_TB4/src" '
                '"$HOME/DPGR_TB4/config" "$HOME/DPGR_TB4/state" '
                '"$HOME/DPGR_TB4/logs" "$HOME/DPGR_TB4/spool"'],password)
            if rc != 0:
                result={'ip':ip,'archive_sha256':digest,'deployed':False,
                        'remote_root':'~/DPGR_TB4/src/DPGR_TB4','detail':output}
                (a.out/(ip+'.json')).write_text(json.dumps(result,indent=2)+'\n')
                print(ip,'FAILED',output[-200:],flush=True)
                continue
            scp=['scp',*opts,str(archive),f'{target}:DPGR_TB4/tmp/{filename}']
            rc,output=authenticated(scp,password)
            if rc==0:
                remote=(f'mkdir -p "$HOME/DPGR_TB4/src" && '
                        f'tar -xzf "$HOME/DPGR_TB4/tmp/{filename}" '
                        f'-C "$HOME/DPGR_TB4/src" && '
                        f'sha256sum "$HOME/DPGR_TB4/tmp/{filename}"')
                rc,output=authenticated(['ssh',*opts,target,remote],password)
            result={'ip':ip,'archive_sha256':digest,'deployed':rc==0 and digest in output,
                    'remote_root':'~/DPGR_TB4/src/DPGR_TB4','detail':output}
            (a.out/(ip+'.json')).write_text(json.dumps(result,indent=2)+'\n')
            print(ip,'DEPLOYED' if result['deployed'] else 'FAILED',output[-200:],flush=True)


if __name__=='__main__':main()
