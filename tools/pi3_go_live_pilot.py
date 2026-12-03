#!/usr/bin/env python3
"""Bounded uoc-03 GO pilot: Pi5 joins as a Client, then receives test JPEGs."""
import argparse
import hashlib
import http.client
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

BASE = Path('/home/uoc-03/DPGR_TB4')
STATE = BASE / 'state/pi3-go-live.json'
SOURCE = BASE / 'tools/pi3_go_live_pilot.py'
TOKEN_FILE = BASE / 'state/pi5-live-token'


def run(*args, check=True):
    p = subprocess.run(args, text=True, capture_output=True, timeout=15)
    if check and p.returncode:
        raise RuntimeError(f'{args[0]}: {(p.stderr or p.stdout).strip()[:250]}')
    return p.stdout.strip()


def wpa(interface, *args, check=True):
    answer = run('wpa_cli', '-i', interface, *args, check=check)
    if check and answer.startswith(('FAIL', 'UNKNOWN COMMAND')):
        raise RuntimeError(f'{args[0]}: {answer[:160]}')
    return answer


def group():
    current = None
    for line in run('iw', 'dev').splitlines():
        item = line.strip()
        if item.startswith('Interface '):
            current = item.split(maxsplit=1)[1]
        elif item == 'type P2P-GO' and current and re.fullmatch(r'p2p-wlan0-\d+', current):
            return current
    return None


def stop():
    if not STATE.exists():
        print(json.dumps({'event': 'NO_OWNED_GO'}))
        return
    state = json.loads(STATE.read_text())
    interface = state.get('interface') or group()
    if interface:
        wpa('p2p-dev-wlan0', 'p2p_group_remove', interface, check=False)
    former_name = state.get('former_device_name')
    if former_name:
        wpa('p2p-dev-wlan0', 'set', 'device_name', former_name, check=False)
    STATE.unlink(missing_ok=True)
    print(json.dumps({'event': 'GO_STOPPED', 'interface': interface}))


def start(run_id, seconds, frequency):
    if os.geteuid() != 0:
        raise RuntimeError('start requires sudo')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', run_id):
        raise ValueError('invalid run-id')
    if STATE.exists() or group():
        raise RuntimeError('another GO or reservation already exists')
    if wpa('p2p-dev-wlan0', 'ping') != 'PONG':
        raise RuntimeError('P2P control socket unavailable')
    name = 'DPGR-' + hashlib.sha256((run_id + ':R2').encode()).hexdigest()[:16]
    previous = wpa('p2p-dev-wlan0', 'get', 'device_name', check=False)
    if previous.startswith('FAIL'):
        previous = None
    STATE.parent.mkdir(parents=True, exist_ok=True)
    state = {'run_id': run_id, 'go_id': 'R2', 'device_name': name,
             'former_device_name': previous, 'interface': None,
             'started_utc_ns': time.time_ns()}
    STATE.write_text(json.dumps(state, indent=2) + '\n')
    unit = 'dpgr-pi3-go-' + hashlib.sha256(run_id.encode()).hexdigest()[:10]
    try:
        run('systemd-run', '--quiet', '--collect', '--unit=' + unit + '-restore',
            '--on-active=' + str(seconds + 30) + 's',
            '--timer-property=AccuracySec=1s', '/usr/bin/python3', str(SOURCE), 'stop')
        if run('systemctl', 'is-active', unit + '-restore.timer', check=False) != 'active':
            raise RuntimeError('restore timer not active')
        wpa('p2p-dev-wlan0', 'set', 'device_name', name)
        wpa('p2p-dev-wlan0', 'p2p_group_add', 'freq=' + str(frequency))
        deadline = time.monotonic() + 20
        interface = None
        while time.monotonic() < deadline:
            interface = group()
            if interface:
                break
            time.sleep(.3)
        if not interface:
            raise RuntimeError('GO interface did not form')
        run('ip', '-4', 'address', 'replace', '10.77.1.1/24', 'dev', interface)
        wpa(interface, 'wps_pbc')
        state['interface'] = interface
        STATE.write_text(json.dumps(state, indent=2) + '\n')
        print(json.dumps({'event': 'GO_READY', 'interface': interface,
                          'device_name': name, 'run_id': run_id,
                          'frequency_mhz': frequency,
                          'restore_timer': unit + '-restore.timer'}))
    except Exception:
        stop()
        raise


def send_frames(seconds, fps):
    from PIL import Image, ImageDraw, ImageFont
    token = TOKEN_FILE.read_text().strip()
    if len(token) < 16:
        raise RuntimeError('invalid receiver token')
    interface = group()
    if not interface:
        raise RuntimeError('uoc-03 GO is not active')
    route = json.loads(run('ip', '-j', '-4', 'route', 'get', '10.77.1.100'))[0]
    if route.get('dev') != interface or route.get('prefsrc') != '10.77.1.1':
        raise RuntimeError('Pi5 route is not on the WFD GO interface')
    deadline, sequence, success = time.monotonic() + seconds, 0, 0
    while time.monotonic() < deadline and group() == interface:
        sequence += 1
        image = Image.new('RGB', (800, 450), (13, 27, 45))
        draw = ImageDraw.Draw(image)
        draw.rectangle((18, 18, 782, 432), outline=(54, 211, 153), width=4)
        draw.text((45, 45), 'DPGR WFD LIVE PILOT', fill=(245, 245, 245))
        draw.text((45, 120), f'uoc-03 GO  ->  Pi5 CLIENT', fill=(54, 211, 153))
        draw.text((45, 195), f'Frame #{sequence}', fill=(255, 209, 102))
        draw.text((45, 265), time.strftime('%Y-%m-%d %H:%M:%S'), fill=(245, 245, 245))
        draw.text((45, 335), 'Generated test frame; no camera on uoc-03',
                  fill=(170, 190, 210))
        data = BytesIO()
        image.save(data, format='JPEG', quality=78)
        connection = http.client.HTTPConnection('10.77.1.100', 8088, timeout=4)
        try:
            connection.request('POST', '/frame', body=data.getvalue(),
                               headers={'Content-Type': 'image/jpeg',
                                        'X-DPGR-Token': token,
                                        'X-DPGR-Media-Type': 'photo',
                                        'X-DPGR-Source': 'uoc-03',
                                        'X-Capture-Ns': str(time.time_ns())})
            response = connection.getresponse()
            response.read()
            if response.status == 204:
                success += 1
            else:
                print(json.dumps({'frame': sequence, 'http_status': response.status}), flush=True)
        except OSError as exc:
            print(json.dumps({'frame': sequence, 'error': str(exc)}), flush=True)
        finally:
            connection.close()
        if sequence % 10 == 0:
            print(json.dumps({'event': 'FRAME_PROGRESS', 'attempted': sequence,
                              'delivered': success}), flush=True)
        time.sleep(max(0, 1 / fps))
    print(json.dumps({'event': 'FRAME_SEND_DONE', 'attempted': sequence,
                      'delivered': success}), flush=True)


def send_files(directory, interval):
    """Send original PNG files as distinct photos at a fixed start interval."""
    files = sorted(Path(directory).glob('*.png'))
    if not files:
        raise RuntimeError('no PNG images in dataset directory')
    if not group():
        raise RuntimeError('uoc-03 GO is not active')
    route = json.loads(run('ip', '-j', '-4', 'route', 'get', '10.77.1.100'))[0]
    if route.get('prefsrc') != '10.77.1.1' or route.get('dev') != group():
        raise RuntimeError('Pi5 route is not on WFD')
    token = TOKEN_FILE.read_text().strip()
    if len(token) < 16:
        raise RuntimeError('invalid receiver token')
    delivered, total_bytes, next_at = 0, 0, time.monotonic()
    for number, path in enumerate(files, 1):
        time.sleep(max(0, next_at - time.monotonic()))
        next_at += interval
        data = path.read_bytes()
        connection = http.client.HTTPConnection('10.77.1.100', 8088, timeout=5)
        try:
            connection.request('POST', '/frame', body=data,
                               headers={'Content-Type': 'image/png',
                                        'X-DPGR-Token': token,
                                        'X-DPGR-Media-Type': 'photo',
                                        'X-DPGR-Source': 'uoc-03',
                                        'X-DPGR-Filename': path.name,
                                        'X-Capture-Ns': str(time.time_ns())})
            response = connection.getresponse()
            response.read()
            if response.status == 204:
                delivered += 1
                total_bytes += len(data)
            else:
                print(json.dumps({'event': 'FILE_REJECTED', 'number': number,
                                  'name': path.name, 'status': response.status}), flush=True)
        except OSError as exc:
            print(json.dumps({'event': 'FILE_FAILED', 'number': number,
                              'name': path.name, 'error': str(exc)}), flush=True)
        finally:
            connection.close()
        print(json.dumps({'event': 'FILE_PROGRESS', 'number': number,
                          'total': len(files), 'name': path.name,
                          'delivered': delivered}), flush=True)
    print(json.dumps({'event': 'FILE_SEND_DONE', 'attempted': len(files),
                      'delivered': delivered, 'bytes': total_bytes,
                      'interval_s': interval}), flush=True)


def send_video_files(directory, fps):
    """Replay JPEGs once as transient live-video frames over the WFD link."""
    files = sorted(Path(directory).glob('*.jpg'))
    if not files:
        raise RuntimeError('no JPEG frames in video directory')
    interface = group()
    if not interface:
        raise RuntimeError('uoc-03 GO is not active')
    route = json.loads(run('ip', '-j', '-4', 'route', 'get', '10.77.1.100'))[0]
    if route.get('prefsrc') != '10.77.1.1' or route.get('dev') != interface:
        raise RuntimeError('Pi5 route is not on WFD')
    token = TOKEN_FILE.read_text().strip()
    if len(token) < 16:
        raise RuntimeError('invalid receiver token')
    delivered, total_bytes, next_at = 0, 0, time.monotonic()
    for number, path in enumerate(files, 1):
        time.sleep(max(0, next_at - time.monotonic()))
        next_at += 1 / fps
        data = path.read_bytes()
        connection = http.client.HTTPConnection('10.77.1.100', 8088, timeout=5)
        try:
            connection.request('POST', '/frame', body=data,
                               headers={'Content-Type': 'image/jpeg',
                                        'X-DPGR-Token': token,
                                        'X-DPGR-Media-Type': 'video-frame',
                                        'X-DPGR-Source': 'uoc-03',
                                        'X-DPGR-Filename': path.name,
                                        'X-Capture-Ns': str(time.time_ns())})
            response = connection.getresponse()
            response.read()
            if response.status == 204:
                delivered += 1
                total_bytes += len(data)
            else:
                print(json.dumps({'event': 'VIDEO_REJECTED', 'number': number,
                                  'name': path.name, 'status': response.status}), flush=True)
        except OSError as exc:
            print(json.dumps({'event': 'VIDEO_FAILED', 'number': number,
                              'name': path.name, 'error': str(exc)}), flush=True)
        finally:
            connection.close()
        if number % 10 == 0 or number == len(files):
            print(json.dumps({'event': 'VIDEO_PROGRESS', 'number': number,
                              'total': len(files), 'delivered': delivered}), flush=True)
    print(json.dumps({'event': 'VIDEO_SEND_DONE', 'attempted': len(files),
                      'delivered': delivered, 'bytes': total_bytes,
                      'fps': fps}), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action', required=True)
    s = sub.add_parser('start')
    s.add_argument('--run-id', required=True)
    s.add_argument('--seconds', type=int, default=600)
    s.add_argument('--frequency-mhz', type=int, default=5220)
    t = sub.add_parser('send-frames')
    t.add_argument('--seconds', type=int, default=450)
    t.add_argument('--fps', type=float, default=2)
    f = sub.add_parser('send-files')
    f.add_argument('--directory', type=Path, required=True)
    f.add_argument('--interval-s', type=float, default=2)
    v = sub.add_parser('send-video-files')
    v.add_argument('--directory', type=Path, required=True)
    v.add_argument('--fps', type=float, default=2)
    sub.add_parser('stop')
    sub.add_parser('status')
    a = p.parse_args()
    if a.action == 'start':
        if not 60 <= a.seconds <= 3600:
            p.error('seconds must be 60..3600')
        start(a.run_id, a.seconds, a.frequency_mhz)
    elif a.action == 'stop':
        if os.geteuid() != 0:
            p.error('stop requires sudo')
        stop()
    elif a.action == 'send-frames':
        if not 1 <= a.seconds <= 3600 or not 0 < a.fps <= 5:
            p.error('invalid send interval')
        send_frames(a.seconds, a.fps)
    elif a.action == 'send-files':
        if not 0.2 <= a.interval_s <= 60:
            p.error('invalid image interval')
        send_files(a.directory, a.interval_s)
    elif a.action == 'send-video-files':
        if not 0 < a.fps <= 5:
            p.error('fps must be 0..5')
        send_video_files(a.directory, a.fps)
    else:
        print(json.dumps({'group': group(),
                          'reservation': json.loads(STATE.read_text()) if STATE.exists() else None}))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        raise SystemExit(1)
