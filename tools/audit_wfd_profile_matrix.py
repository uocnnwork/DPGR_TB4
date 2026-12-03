#!/usr/bin/env python3
"""Verify robot-to-GO WFD profiles without copying or printing credentials."""
import argparse
import base64
import json
from pathlib import Path

from f1_4_remote import password_prompt, sudo_remote
from f2_1_trial import ROOT, ROBOTS


def inspect(ip, password, robot_id):
    source = f'''
import json,pathlib,re,stat,subprocess
base=pathlib.Path('/home/ubuntu/DPGR_TB4')
directory=base/'state/profiles'
profiles={{}}
for go in ('R1','R2','R3','R4','R5'):
    path=directory/({robot_id!r}+'-'+go+'.conf')
    if not path.exists():
        profiles[go]={{'present':False}}
        continue
    data=path.read_text()
    profiles[go]={{'present':True,
        'mode':oct(stat.S_IMODE(path.stat().st_mode)),
        'network_count':len(re.findall(r'(?m)^network=\\{{',data)),
        'bytes':path.stat().st_size}}
marker=base/'state/private-wfd-active.json'
management=subprocess.run(['nmcli','-g','GENERAL.STATE,GENERAL.CON-UUID',
                           'device','show','wlan0'],capture_output=True,
                          text=True,timeout=8)
ipv4=subprocess.run(['ip','-j','-4','addr','show','dev','wlan0'],
                    capture_output=True,text=True,timeout=8)
addresses=[a['local'] for row in json.loads(ipv4.stdout) for a in
           row.get('addr_info',[]) if a.get('family')=='inet']
print(json.dumps({{'robot_id':{robot_id!r},'profiles':profiles,
                  'private_session_active':marker.exists(),
                  'management_state':management.stdout.strip(),
                  'management_addresses':addresses}},sort_keys=True))
'''
    encoded = base64.b64encode(source.encode()).decode()
    result = sudo_remote(ip, password,
        ['python3', '-c', f'exec(__import__("base64").b64decode("{encoded}"))'])
    if result['rc'] != 0:
        return {'robot_id': robot_id, 'error': result['out'][-300:]}
    return json.loads(result['out'].strip().splitlines()[-1].removeprefix('SUDO_'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path,
                        default=ROOT / 'runs/enroll_profiles_20261202/matrix_audit.json')
    args = parser.parse_args()
    password = password_prompt()
    results = {rid: inspect(info['ip'], password, rid)
               for rid, info in ROBOTS.items()}
    matrix_complete = all(
        not row.get('error') and not row.get('private_session_active') and
        row.get('management_state', '').startswith('100 (connected)') and
        len(row.get('management_state', '').splitlines()) >= 2 and
        ROBOTS[rid]['ip'] in row.get('management_addresses', []) and
        all(row['profiles'][go].get('present') and
            row['profiles'][go].get('mode') == '0o600' and
            row['profiles'][go].get('network_count') == 1
            for go in ROBOTS)
        for rid, row in results.items())
    report = {'matrix_complete': matrix_complete, 'robots': results}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(0 if matrix_complete else 2)


if __name__ == '__main__':
    main()
