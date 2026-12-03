#!/usr/bin/env python3
"""Bounded, one-robot-at-a-time F0.5 management Wi-Fi restore exercise."""
import argparse
import base64
import json
from pathlib import Path
import time

from f1_4_remote import password_prompt, python_remote, remote, sudo_remote

ROOT = Path(__file__).resolve().parents[1]
SERIALS = {
    'R1': '1000000034433c48', 'R2': '100000007cf13c87',
    'R3': '100000001e29ae6f', 'R4': '100000006fcd8c34',
    'R5': '100000009477a2e3',
}


def ip_for(rid):
    return '10.11.57.' + str(170 + int(rid[1:]))


def source_capture(rid, run_id):
    return f'''
import json,pathlib,subprocess,re,time,shutil
root=pathlib.Path.home()/'DPGR_TB4'
def out(*args):
 return subprocess.run(args,capture_output=True,text=True,timeout=10,check=True).stdout.strip()
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\\x00\\n')
if serial!={SERIALS[rid]!r}:raise RuntimeError('serial mismatch')
if (root/'state/private-wfd-active.json').exists():raise RuntimeError('DPGR private radio active')
uuid=out('nmcli','-g','GENERAL.CON-UUID','device','show','wlan0')
ip=json.loads(out('ip','-j','-4','addr','show','dev','wlan0'))[0]['addr_info'][0]['local']
if ip!={ip_for(rid)!r}:raise RuntimeError('management IP mismatch')
if out('nmcli','-g','GENERAL.NM-MANAGED','device','show','wlan0')!='yes':raise RuntimeError('wlan0 not managed')
if out('systemctl','is-active','wpa_supplicant')!='active':raise RuntimeError('shared supplicant inactive')
iw=shutil.which('iw') or str(root/'pi_wfd_verify/bin/iw')
info=out(iw,'dev','wlan0','info')
power=re.search(r'(?m)^\\s*txpower\\s+([0-9]+(?:\\.[0-9]+)?)\\s+dBm\\s*$',info)
if not power:raise RuntimeError('TX power unavailable')
prior=re.findall(r'(?m)^\\s*Interface (p2p-[\\w.-]+)\\s*$',out(iw,'dev'))
state=root/'state';state.mkdir(parents=True,exist_ok=True)
baseline=state/({run_id!r}+'-'+{rid!r}+'.json')
if baseline.exists():raise FileExistsError(baseline)
record={{'robot_id':{rid!r},'run_id':{run_id!r},'serial':serial,'management_uuid':uuid,
 'management_ip':ip,'txpower_dbm':float(power.group(1)),
 'p2p_interfaces_before':prior,'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
 'created_utc_ns':time.time_ns()}}
baseline.write_text(json.dumps(record,indent=2)+'\\n')
print(json.dumps(record))
'''


def deploy(ip, password):
    for name in ('txpower_restore.py', 'f1_4_restore.py'):
        content = base64.b64encode((ROOT / 'tools' / name).read_bytes()).decode()
        script = ('import base64,pathlib; '
                  "p=pathlib.Path.home()/'DPGR_TB4/src/DPGR_TB4/tools'/" + repr(name) + '; '
                  'p.parent.mkdir(parents=True,exist_ok=True); '
                  'p.write_bytes(base64.b64decode(' + repr(content) + ')); '
                  'print(str(p))')
        result = python_remote(ip, password, script)
        if result['rc'] != 0:
            raise RuntimeError(name + ' deployment failed: ' + result['out'][-300:])


def inspect(ip, password, rid, run_id):
    path = f'/home/ubuntu/DPGR_TB4/state/{run_id}-{rid}.restore.json'
    source = f'''
import json,pathlib,subprocess,re,shutil
p=pathlib.Path({path!r})
if not p.exists():raise RuntimeError('restore report missing')
r=json.loads(p.read_text());root=pathlib.Path.home()/'DPGR_TB4'
def out(*args):
 return subprocess.run(args,capture_output=True,text=True,timeout=10,check=True).stdout.strip()
iw=shutil.which('iw') or str(root/'pi_wfd_verify/bin/iw')
info=out(iw,'dev','wlan0','info')
power=re.search(r'(?m)^\\s*txpower\\s+([0-9]+(?:\\.[0-9]+)?)\\s+dBm\\s*$',info)
print(json.dumps({{'restore':r,'ssh_reachable':True,
 'uuid':out('nmcli','-g','GENERAL.CON-UUID','device','show','wlan0'),
 'ip':out('ip','-4','-brief','addr','show','wlan0'),
 'wlan_managed':out('nmcli','-g','GENERAL.NM-MANAGED','device','show','wlan0'),
 'shared_supplicant':out('systemctl','is-active','wpa_supplicant'),
 'private_marker':(root/'state/private-wfd-active.json').exists(),
 'txpower_dbm':float(power.group(1)) if power else None,
 'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip()}}))
'''
    result = python_remote(ip, password, source, timeout=35)
    if result['rc'] != 0:
        raise RuntimeError('inspection failed: ' + result['out'][-300:])
    return json.loads(result['out'].strip().splitlines()[-1])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=('prepare', 'exercise', 'reboot-check'))
    parser.add_argument('robot_id', choices=sorted(SERIALS))
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--tx-test-dbm', type=float)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rid, ip, password = args.robot_id, ip_for(args.robot_id), password_prompt()
    report = {'robot_id': rid, 'stage': args.stage, 'run_id': args.run_id,
              'started_utc_ns': time.time_ns()}
    try:
        if args.stage == 'prepare':
            deploy(ip, password)
            response = python_remote(ip, password, source_capture(rid, args.run_id))
            if response['rc'] != 0:
                raise RuntimeError(response['out'][-500:])
            report['baseline'] = json.loads(response['out'].strip().splitlines()[-1])
            report['passed'] = True
        elif args.stage == 'exercise':
            unit = 'dpgr-f05-' + rid.lower() + '-' + args.run_id[-10:]
            baseline = f'/home/ubuntu/DPGR_TB4/state/{args.run_id}-{rid}.json'
            armed = sudo_remote(ip, password, ['systemd-run', '--collect',
                '--unit=' + unit, '--on-active=20s',
                '--timer-property=AccuracySec=1s',
                '/usr/bin/python3',
                '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py',
                baseline], timeout=20)
            if armed['rc'] != 0:
                raise RuntimeError('timer arm failed: ' + armed['out'][-300:])
            active = remote(ip, password, 'systemctl is-active ' + unit + '.timer')
            if active['rc'] != 0 or 'active' not in active['out']:
                raise RuntimeError('timer inactive')
            if args.tx_test_dbm is not None:
                if not 1 <= args.tx_test_dbm <= 30:
                    raise ValueError('TX test level must be in 1..30 dBm')
                base = json.loads((args.out / ('prepare-' + rid + '.json')).read_text())['baseline']
                if args.tx_test_dbm >= base['txpower_dbm'] - 1:
                    raise ValueError('TX test level not below measured baseline')
                iw = '/usr/sbin/iw' if rid in ('R1', 'R2', 'R3') else \
                     '/home/ubuntu/DPGR_TB4/pi_wfd_verify/bin/iw'
                set_result = sudo_remote(ip, password, [iw, 'phy', 'phy0',
                    'set', 'txpower', 'fixed', str(round(args.tx_test_dbm * 100))],
                    timeout=10)
                report['tx_set'] = set_result
                if set_result['rc'] != 0:
                    raise RuntimeError('driver refused reduced TX power')
                readback = python_remote(ip, password,
                    'import subprocess;print(subprocess.run(' +
                    repr([iw, 'dev', 'wlan0', 'info']) +
                    ',capture_output=True,text=True).stdout)')
                report['tx_readback'] = readback['out'][-500:]
                if f'txpower {args.tx_test_dbm:.2f} dBm' not in readback['out']:
                    raise RuntimeError('driver did not apply reduced TX power')
            try:
                report['disconnect'] = sudo_remote(ip, password,
                    ['nmcli', 'device', 'disconnect', 'wlan0'], timeout=7)
            except (TimeoutError, OSError) as exc:
                report['disconnect'] = {'expected_ssh_drop': type(exc).__name__}
            time.sleep(23)
            for _ in range(12):
                try:
                    state = inspect(ip, password, rid, args.run_id)
                    break
                except (RuntimeError, TimeoutError, OSError):
                    time.sleep(5)
            else:
                raise RuntimeError('SSH/restore did not recover within bounded wait')
            report['after'] = state
            base = json.loads((args.out / ('prepare-' + rid + '.json')).read_text())['baseline']
            report['passed'] = (state['restore']['passed'] and
                state['restore']['txpower']['verified'] and
                state['uuid'] == base['management_uuid'] and
                base['management_ip'] in state['ip'] and
                state['wlan_managed'] == 'yes' and
                state['shared_supplicant'] == 'active' and
                not state['private_marker'] and
                abs(state['txpower_dbm'] - base['txpower_dbm']) <= 0.11)
        else:
            state = inspect(ip, password, rid, args.run_id)
            base = json.loads((args.out / ('prepare-' + rid + '.json')).read_text())['baseline']
            report['after'] = state
            report['passed'] = (state['boot_id'] != base['boot_id'] and
                state['restore']['passed'] and
                state['uuid'] == base['management_uuid'] and
                base['management_ip'] in state['ip'] and
                state['wlan_managed'] == 'yes' and
                state['shared_supplicant'] == 'active' and
                not state['private_marker'] and
                abs(state['txpower_dbm'] - base['txpower_dbm']) <= 0.11)
    except Exception as exc:
        report['passed'] = False
        report['error'] = str(exc)
    report['finished_utc_ns'] = time.time_ns()
    (args.out / (args.stage + '-' + rid + '.json')).write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'stage': args.stage, 'robot_id': rid,
                      'passed': report['passed'], 'error': report.get('error')}))
    raise SystemExit(0 if report['passed'] else 2)


if __name__ == '__main__':
    main()
