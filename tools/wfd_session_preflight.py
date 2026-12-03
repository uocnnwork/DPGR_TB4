"""Recover only a pre-reboot DPGR reservation on verified management Wi-Fi."""
import json

from f1_4_remote import python_remote, sudo_remote


def ensure_private_wfd_idle(ip, password, robot_id, serial):
    script = r'''
import json, os, pathlib, subprocess, time
base=pathlib.Path('/home/ubuntu/DPGR_TB4')
marker=base/'state/private-wfd-active.json'
result={'marker':False}
if marker.exists():
    path=pathlib.Path(json.loads(marker.read_text())['manifest']).resolve()
    if not path.is_relative_to(base/'state'):
        raise RuntimeError('private WFD manifest outside project state')
    data=json.loads(path.read_text())
    actual=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
    if actual != EXPECTED_SERIAL or data.get('serial') != actual or data.get('robot_id') != EXPECTED_ROBOT:
        raise RuntimeError('private WFD identity mismatch')
    boot=time.time()-float(pathlib.Path('/proc/uptime').read_text().split()[0])
    created=data.get('created_utc_ns',0)/1e9
    if not 0 < created < boot-60:
        raise RuntimeError('private WFD reservation is from this boot or has unknown age; inspect its owner before restoring')
    for proc in pathlib.Path('/proc').glob('[0-9]*'):
        if proc.name == str(os.getpid()): continue
        try: cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
        except OSError: continue
        if str(base) in cmd and (data['run_id'] in cmd or data['wpa_config'] in cmd):
            raise RuntimeError('private WFD owner still running: PID '+proc.name)
    def output(args):
        return subprocess.check_output(args,text=True,timeout=10).strip()
    uuid=output(['nmcli','-g','GENERAL.CON-UUID','device','show','wlan0'])
    addresses=json.loads(output(['ip','-j','-4','addr','show','dev','wlan0']))
    ips=[a['local'] for dev in addresses for a in dev.get('addr_info',[])]
    if uuid != data['management_uuid'] or data['management_ip'] != EXPECTED_IP or EXPECTED_IP not in ips:
        raise RuntimeError('management Wi-Fi does not match old manifest; explicit recovery required')
    result={'marker':True,'manifest':str(path),'old_run_id':data['run_id']}
print('DPGR_PREFLIGHT='+json.dumps(result))
'''
    prefix = (f'EXPECTED_SERIAL={serial!r}\nEXPECTED_ROBOT={robot_id!r}\n'
              f'EXPECTED_IP={ip!r}\n')
    probe = python_remote(ip, password, prefix + script, timeout=35)
    if probe['rc'] != 0:
        raise RuntimeError(f'{robot_id}: WFD ownership check failed: {probe["out"][-1000:]}')
    rows = [line.split('=', 1)[1] for line in probe['out'].splitlines()
            if line.startswith('DPGR_PREFLIGHT=')]
    if len(rows) != 1:
        raise RuntimeError(f'{robot_id}: missing WFD ownership result')
    state = json.loads(rows[0])
    if state['marker']:
        restored = sudo_remote(ip, password, [
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/wfd_private_restore.py',
            state['manifest']], timeout=110)
        if restored['rc'] != 0:
            raise RuntimeError(f'{robot_id}: old WFD recovery failed: {restored["out"][-1000:]}')
        print(f'{robot_id}: recovered pre-reboot WFD reservation {state["old_run_id"]}', flush=True)
        state['restore'] = restored
    return state
