"""Read and restore the measured TX power of the sole TB4 WLAN PHY."""
import re
import shutil
import subprocess


IW = shutil.which('iw') or '/home/ubuntu/DPGR_TB4/pi_wfd_verify/bin/iw'


def measured_dbm():
    if not IW:
        raise RuntimeError('iw unavailable')
    result = subprocess.run([IW, 'dev', 'wlan0', 'info'], capture_output=True,
                            text=True, timeout=8, check=True)
    match = re.search(r'(?m)^\s*txpower\s+([0-9]+(?:\.[0-9]+)?)\s+dBm\s*$',
                      result.stdout)
    if not match:
        raise RuntimeError('wlan0 TX power not reported by driver')
    return float(match.group(1))


def restore_dbm(baseline):
    """Restore a measured level; never claim success from an iw exit code alone."""
    baseline = float(baseline)
    if not 0 <= baseline <= 40:
        raise ValueError('invalid baseline TX power')
    before = measured_dbm()
    result = {'baseline_dbm': baseline, 'before_dbm': before,
              'commands': []}
    if abs(before - baseline) > 0.11:
        for args in (['phy', 'phy0', 'set', 'txpower', 'auto'],
                     ['phy', 'phy0', 'set', 'txpower', 'fixed',
                      str(round(baseline * 100))]):
            cmd = subprocess.run([IW, *args], capture_output=True, text=True,
                                 timeout=8)
            result['commands'].append({'args': args, 'rc': cmd.returncode,
                                       'error': cmd.stderr.strip()[-160:]})
            if abs(measured_dbm() - baseline) <= 0.11:
                break
    result['after_dbm'] = measured_dbm()
    result['verified'] = abs(result['after_dbm'] - baseline) <= 0.11
    return result
