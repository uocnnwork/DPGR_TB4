#!/usr/bin/env python3
"""Prepare a camera-free DPGR agent trial using the Pi-verified 5 GHz WFD path."""
import argparse
import json
from pathlib import Path
from f1_4_remote import python_remote, password_prompt

ROOT = Path(__file__).resolve().parents[1]
PROOF = 'tb4-pi-parity-20261119-114030'
SERIALS = {'1000000034433c48': ('R1', 'r1-go'),
           '100000009477a2e3': ('R5', 'r5-client')}


def source(run_id):
    return f'''
import json,pathlib,re,subprocess,yaml
base=pathlib.Path('/home/ubuntu/DPGR_TB4')
src=base/'src/DPGR_TB4'
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\\x00\\n')
lookup={SERIALS!r}
rid,node=lookup[serial]
proof=base/'runs/pi_wfd_verify'/{PROOF!r}/node
summary=json.loads((proof/'summary.json').read_text())
restore=json.loads((proof/'restore.json').read_text())
if summary.get('status')!='passed' or not restore.get('verified'):
 raise RuntimeError('Pi-parity WFD proof absent on this robot')
run_id={run_id!r}
audit=base/'state'/(run_id+'-'+rid+'-restore-audit.json')
audit.write_text(json.dumps({{'robot_id':rid,'passed':True,
 'watchdog_verified':True,'evidence':str(proof)}},indent=2)+'\\n')
runtime=yaml.safe_load((src/'config/runtime.yaml').read_text())
runtime['run_duration_s']=75
runtime['job']['enabled']=False
runtime['transport']['enabled']=True
runtime['radio'].update(enabled=True,auto_form_initial_group=True,
 mode='private',p2p_device='p2p-dev-wlan0',frequency_mhz=5200,
 discovery_mode='channel_hint',sd_find_period_s=15)
runtime['safety']['restore_audit_path']=str(audit)
cfg=base/'config'/(run_id+'-'+rid+'.yaml')
cfg.write_text(yaml.safe_dump(runtime,sort_keys=False))
robots=yaml.safe_load((src/'config/robots.yaml').read_text())
for robot in robots['robots']:
 if robot['robot_id']=='R5':robot['initial_go_id']='R1'
trial_robots=base/'config'/(run_id+'-robots.yaml')
trial_robots.write_text(yaml.safe_dump(robots,sort_keys=False))
print(json.dumps({{'robot_id':rid,'runtime':str(cfg),'robots':str(trial_robots),
 'proof':str(proof),'camera_jobs':False,'frequency_mhz':5200}}))
'''


def main():
    p = argparse.ArgumentParser()
    p.add_argument('run_id')
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    if not __import__('re').fullmatch(r'[A-Za-z0-9_-]{1,48}', args.run_id):
        raise ValueError('unsafe run ID')
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    for ip in ('10.11.57.171', '10.11.57.175'):
        result = python_remote(ip, password, source(args.run_id), timeout=45)
        (args.out / (ip + '.json')).write_text(json.dumps(result, indent=2) + '\n')
        print(ip, result['rc'], result['out'][-700:], flush=True)
        if result['rc']:
            raise RuntimeError('remote preparation failed: ' + ip)


if __name__ == '__main__':
    main()
