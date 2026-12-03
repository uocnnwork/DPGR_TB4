#!/usr/bin/env python3
"""Verify F0.5 management-radio baseline again after a sequential reboot."""
import argparse
import json
from pathlib import Path
import time

from f0_5_watchdog import inspect, ip_for, SERIALS
from f1_4_remote import password_prompt, sudo_remote


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('robots', nargs='+', choices=sorted(SERIALS))
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    password = password_prompt()
    for rid in args.robots:
        prior = json.loads((args.out / ('prepare-' + rid + '.json')).read_text())['baseline']
        exercised = json.loads((args.out / ('exercise-' + rid + '.json')).read_text())
        if not exercised['passed']:
            raise RuntimeError(rid + ': watchdog exercise not passed')
        ip = ip_for(rid)
        report = {'robot_id': rid, 'run_id': args.run_id,
                  'started_utc_ns': time.time_ns()}
        try:
            try:
                response = sudo_remote(ip, password, ['systemctl', 'reboot'], timeout=8)
                report['reboot_command'] = response
            except (TimeoutError, OSError) as exc:
                report['reboot_command'] = {'connection_lost': type(exc).__name__}
            for _ in range(30):
                time.sleep(5)
                try:
                    state = inspect(ip, password, rid, args.run_id)
                except (RuntimeError, TimeoutError, OSError):
                    continue
                if state['boot_id'] != prior['boot_id']:
                    report['after'] = state
                    break
            else:
                raise RuntimeError('new boot not reachable within 150 seconds')
            report['passed'] = (state['restore']['passed'] and
                state['uuid'] == prior['management_uuid'] and
                prior['management_ip'] in state['ip'] and
                abs(state['txpower_dbm'] - prior['txpower_dbm']) <= 0.11 and
                state['wlan_managed'] == 'yes' and
                state['shared_supplicant'] == 'active' and
                not state['private_marker'])
        except Exception as exc:
            report['passed'] = False
            report['error'] = str(exc)
        report['finished_utc_ns'] = time.time_ns()
        (args.out / ('reboot-check-' + rid + '.json')).write_text(
            json.dumps(report, indent=2) + '\n')
        print(json.dumps({'robot_id': rid, 'passed': report['passed'],
                          'error': report.get('error')}), flush=True)
        if not report['passed']:
            raise SystemExit(2)


if __name__ == '__main__':
    main()
