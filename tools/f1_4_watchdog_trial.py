#!/usr/bin/env python3
"""Stage and inspect transient independent restore timers for F1.4."""
import argparse
import json
from pathlib import Path
import shlex
from f1_4_remote import python_remote, sudo_remote, password_prompt

ROOT = Path(__file__).resolve().parents[1]
REMOTE_BASELINE = r'''
import json,pathlib,subprocess,time
base=pathlib.Path.home()/'DPGR_TB4';serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
ids={'1000000034433c48':'R1','100000009477a2e3':'R5'}
rid=ids[serial];run_id='f1-4-rehearsal-20261119a'
def out(args):
 p=subprocess.run(args,capture_output=True,text=True,timeout=8,check=True)
 return p.stdout.strip()
uuid=out(['nmcli','-g','GENERAL.CON-UUID','device','show','wlan0'])
ip=json.loads(out(['ip','-j','-4','addr','show','dev','wlan0']))[0]['addr_info'][0]['local']
if ip!='10.11.57.'+str(170+int(rid[1:])):raise RuntimeError('unexpected management address')
folder=base/'state';folder.mkdir(parents=True,exist_ok=True)
file=folder/(run_id+'-'+rid+'.json')
if file.exists():raise FileExistsError(file)
record={'robot_id':rid,'run_id':run_id,'serial':serial,'management_uuid':uuid,
        'management_ip':ip,'utc_ns':time.time_ns()}
file.write_text(json.dumps(record,indent=2)+'\n')
print(json.dumps({'baseline':str(file),'robot_id':rid,'uuid':uuid,'ip':ip}))
'''

def main():
    p = argparse.ArgumentParser()
    p.add_argument('stage', choices=('baseline', 'arm', 'check', 'disconnect'))
    p.add_argument('--delay-s', type=int, default=20)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('ips', nargs='+')
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    for ip in args.ips:
        rid = 'R' + str(int(ip.rsplit('.', 1)[1]) - 170)
        run_id = 'f1-4-rehearsal-20261119a'
        baseline = f'/home/ubuntu/DPGR_TB4/state/{run_id}-{rid}.json'
        if args.stage == 'baseline':
            result = python_remote(ip, password, REMOTE_BASELINE)
        elif args.stage == 'arm':
            unit = f'dpgr-f14-{rid.lower()}-restore-b'
            result = sudo_remote(ip, password, [
                'systemd-run', '--collect', '--unit=' + unit,
                '--on-active=' + str(args.delay_s) + 's',
                '--timer-property=AccuracySec=1s',
                '/usr/bin/python3',
                '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py',
                baseline], timeout=30)
        elif args.stage == 'disconnect':
            try:
                result = sudo_remote(ip, password,
                                     ['nmcli', 'device', 'disconnect', 'wlan0'], timeout=20)
            except (TimeoutError, OSError) as exc:
                # The SSH connection is expected to drop once wlan0 is down.
                result = {'rc': None, 'out': type(exc).__name__}
        else:
            source = ('import json,pathlib,subprocess; '
                      f'p=pathlib.Path({baseline!r}).with_suffix(".restore.json"); '
                      'print(json.dumps({"restore_exists":p.exists(),'
                      '"restore":json.loads(p.read_text()) if p.exists() else None}))')
            result = python_remote(ip, password, source)
        (args.out / f'{args.stage}-{rid}.json').write_text(json.dumps(result, indent=2) + '\n')
        print(ip, args.stage, result['rc'], result['out'][-500:], flush=True)

if __name__ == '__main__':
    main()
