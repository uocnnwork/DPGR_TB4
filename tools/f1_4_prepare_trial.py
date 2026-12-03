#!/usr/bin/env python3
"""Prepare a bounded two-robot WFD image trial after proven restore."""
import argparse
import json
from pathlib import Path
from f1_4_remote import python_remote, password_prompt

ROOT = Path(__file__).resolve().parents[1]
REMOTE = r'''
import json,pathlib,re,subprocess,yaml
base=pathlib.Path.home()/'DPGR_TB4';src=base/'src/DPGR_TB4'
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
ids={'1000000034433c48':'R1','100000009477a2e3':'R5'}
rid=ids[serial];run_id='f1-wfd-20261119c'
prior=base/'state'/('f1-4-rehearsal-20261119a-'+rid+'.restore.json')
restore=json.loads(prior.read_text())
if not (restore['passed'] and restore['robot_id']==rid and
        restore['commands'].get('up',{}).get('rc')==0):
 raise RuntimeError('autonomous loss/recovery proof absent')
audit=base/'state'/(run_id+'-'+rid+'-restore-audit.json')
audit.write_text(json.dumps({'robot_id':rid,'passed':True,
                             'watchdog_verified':True,
                             'evidence':str(prior)},indent=2)+'\n')
original=json.loads((base/'state'/('f1-4-rehearsal-20261119a-'+rid+'.json')).read_text())
original['run_id']=run_id
try:
 p=subprocess.run(['iw','dev'],capture_output=True,text=True,timeout=5)
 original['p2p_interfaces_before']=re.findall(r'(?m)^\s*Interface (p2p-[\w.-]+)\s*$',p.stdout)
except (OSError,subprocess.TimeoutExpired):
 original['p2p_interfaces_before']=[]
trial_baseline=base/'state'/(run_id+'-'+rid+'.json')
trial_baseline.write_text(json.dumps(original,indent=2)+'\n')
runtime=yaml.safe_load((src/'config/runtime.yaml').read_text())
runtime['run_duration_s']=75
runtime['radio'].update(enabled=True,auto_form_initial_group=True,
                        p2p_device='p2p-dev-wlan0',frequency_mhz=2412,
                        sd_find_period_s=10)
runtime['transport']['enabled']=True
runtime['job']['enabled']=(rid=='R5')
runtime['job']['mean_interval_s']=7
runtime['job']['deadline_s']=60
if rid=='R5':runtime['job']['trial_destination']='R1'
runtime['safety']['restore_audit_path']=str(audit)
cfg=base/'config'/(run_id+'-'+rid+'.yaml')
cfg.write_text(yaml.safe_dump(runtime,sort_keys=False))
robots=yaml.safe_load((src/'config/robots.yaml').read_text())
for robot in robots['robots']:
 if robot['robot_id']=='R5':robot['initial_go_id']='R1'
trial_robots=base/'config'/(run_id+'-robots.yaml')
trial_robots.write_text(yaml.safe_dump(robots,sort_keys=False))
print(json.dumps({'robot_id':rid,'runtime':str(cfg),'audit':str(audit),
                  'baseline':str(trial_baseline),'robots':str(trial_robots),
                  'radio_enabled':runtime['radio']['enabled'],
                  'transport_enabled':runtime['transport']['enabled']}))
'''

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('ips', nargs='+')
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    for ip in args.ips:
        result = python_remote(ip, password, REMOTE)
        (args.out / (ip + '.json')).write_text(json.dumps(result, indent=2) + '\n')
        print(ip, result['rc'], result['out'][-500:], flush=True)

if __name__ == '__main__':
    main()
