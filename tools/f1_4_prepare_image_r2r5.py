#!/usr/bin/env python3
"""Prepare a bounded, motion-free R5 camera JPEG -> R2 GO WFD trial."""
import argparse
import json
from pathlib import Path
import re
from f1_4_remote import password_prompt, python_remote

R2 = '10.11.57.172'
R5 = '10.11.57.175'


def source(run_id, three_node=False, r1_only=False, r5_go=False,
           ack_loss=False, disconnect_test=False, single_shot=False):
    return f'''
import json,pathlib,yaml
b=pathlib.Path('/home/ubuntu/DPGR_TB4')
src=b/'src/DPGR_TB4'
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip(chr(0)+'\\n')
rid={{'1000000034433c48':'R1','100000007cf13c87':'R2',
      '100000009477a2e3':'R5'}}[serial]
if rid=='R2':
 proof=b/'state/f2-1-rehearsal-20261119a-R2.restore.json'
 result=json.loads(proof.read_text())
 if result.get('passed') is not True or result.get('serial')!=serial:
  raise RuntimeError('R2 independent restore proof absent')
elif rid=='R1':
 proof=b/'runs/pi_wfd_verify/tb4-pi-parity-20261119-113517/r1-client/restore.json'
 result=json.loads(proof.read_text())
 summary=json.loads((proof.parent/'summary.json').read_text())
 if result.get('verified') is not True or summary.get('status')!='passed':
  raise RuntimeError('R1 independent restore proof absent')
else:
 proof=b/'runs/pi_wfd_verify/tb4-pi-parity-20261119-114030/r5-client/restore.json'
 result=json.loads(proof.read_text())
 if result.get('verified') is not True:
  raise RuntimeError('R5 independent restore proof absent')
run_id={run_id!r}
audit=b/'state'/(run_id+'-'+rid+'-restore-audit.json')
audit.write_text(json.dumps({{'robot_id':rid,'passed':True,
 'watchdog_verified':True,'evidence':str(proof)}},indent=2)+'\\n')
runtime=yaml.safe_load((src/'config/runtime.yaml').read_text())
runtime['run_duration_s']=(45 if rid=='R2' else 90) if {disconnect_test!r} else (120 if {single_shot!r} else 100)
if {single_shot!r}:
 runtime['trial']={{'stop_after_first_image':True}}
runtime['transport']['enabled']=True
if {disconnect_test!r}:
 runtime['transport']['socket_timeout_s']=2
if {ack_loss!r} and rid=='R2':
 runtime['transport']['test_drop_first_app_ack']=True
runtime['job']['enabled']=(rid=='R5' and not {r1_only!r})
runtime['job']['mean_interval_s']=4 if {disconnect_test!r} else 8
runtime['job']['deadline_s']=4 if {disconnect_test!r} else 65
if {single_shot!r}:
 runtime['job']['single_shot']=True
 runtime['job']['mean_interval_s']=1
 runtime['job']['deadline_s']=100
if rid=='R5':runtime['job']['trial_destination']={'R1' if (three_node or r5_go) else 'R2'!r}
runtime['radio'].update(enabled=True,auto_form_initial_group=True,
 mode='private',p2p_device='p2p-dev-wlan0',frequency_mhz=5200,
 discovery_mode='channel_hint',go_sd_holdoff_s=180)
runtime['features'].update(mobility=False,move=False,role_change=False)
runtime['safety']['restore_audit_path']=str(audit)
runtime['safety']['motion_verified']=False
cfg=b/'config'/(run_id+'-'+rid+'.yaml')
if cfg.exists():raise FileExistsError(cfg)
cfg.write_text(yaml.safe_dump(runtime,sort_keys=False))
robots=yaml.safe_load((src/'config/robots.yaml').read_text())
next(r for r in robots['robots'] if r['robot_id']=='R5')['initial_go_id']='R2'
if {three_node!r} or {r1_only!r} or {r5_go!r}:
 r1=next(r for r in robots['robots'] if r['robot_id']=='R1')
 r1['initial_role']='CLIENT';r1['initial_go_id']={'R5' if r5_go else 'R2'!r}
 for row in robots['robots']:
  if row.get('initial_role')=='CLIENT' and row.get('initial_go_id')=='R1':
   row['initial_go_id']='R2'
if {r5_go!r}:
 r5=next(r for r in robots['robots'] if r['robot_id']=='R5')
 r5['initial_role']='GO';r5.pop('initial_go_id',None)
trial_robots=b/'config'/(run_id+'-robots.yaml')
if trial_robots.exists():
 if yaml.safe_load(trial_robots.read_text())!=robots:raise FileExistsError(trial_robots)
else:trial_robots.write_text(yaml.safe_dump(robots,sort_keys=False))
print(json.dumps({{'robot':rid,'runtime':str(cfg),'robots':str(trial_robots),
 'proof':str(proof),'camera_job':rid=='R5',
 'destination':{'R1' if (three_node or r5_go) else 'R2'!r}}}))
'''


def main():
    p = argparse.ArgumentParser()
    p.add_argument('run_id')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--three-node', action='store_true',
                   help='R2 GO, R1/R5 clients; R5 sends JPEG to R1 via R2')
    p.add_argument('--r1-only', action='store_true',
                   help='R2 GO and R1 client only; isolate WFD join without camera traffic')
    p.add_argument('--r5-go', action='store_true',
                   help='R5 camera source GO and R1 image destination client')
    p.add_argument('--ack-loss', action='store_true',
                   help='R2 drops one application ACK after verified receipt')
    p.add_argument('--disconnect-test', action='store_true',
                   help='R2 GO stops early while R5 jobs continue with short deadlines')
    p.add_argument('--single-shot', action='store_true',
                   help='one fresh R5 JPEG to R2; both stop after verified receipt')
    a = p.parse_args()
    if sum((a.r1_only,a.three_node,a.r5_go)) > 1:
        p.error('choose only one topology')
    if (a.ack_loss or a.disconnect_test) and (a.r1_only or a.three_node or a.r5_go):
        p.error('fault run currently supports R2 GO/R5 Client pair only')
    if a.ack_loss and a.disconnect_test:
        p.error('run one fault at a time')
    if a.single_shot and (a.ack_loss or a.disconnect_test or a.three_node or a.r1_only or a.r5_go):
        p.error('--single-shot supports only the normal R2 GO/R5 client pair')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', a.run_id):
        p.error('unsafe run ID')
    a.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    ips = (R2, '10.11.57.171', R5) if a.three_node else ((R2, '10.11.57.171') if a.r1_only else (('10.11.57.171', R5) if a.r5_go else (R2, R5)))
    for ip in ips:
        result = python_remote(ip, password, source(a.run_id, a.three_node,
                                                    a.r1_only, a.r5_go,
                                                    a.ack_loss, a.disconnect_test,
                                                    a.single_shot), timeout=30)
        (a.out / (ip + '.json')).write_text(json.dumps(result, indent=2) + '\n')
        print(ip, result['rc'], result['out'][-500:], flush=True)
        if result['rc']:
            raise RuntimeError('preparation failed on ' + ip)


if __name__ == '__main__':
    main()
