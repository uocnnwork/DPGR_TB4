#!/usr/bin/env python3
"""Send one pre-captured TB4 JPEG through the static WFD pilot, without jobs."""
import argparse
import hashlib
import http.client
import json
from pathlib import Path
import time


GO_IP = '10.77.1.1'
PI5_IP = '10.77.1.100'


def request(ip, port, path, token, data=None, headers=None):
    connection = http.client.HTTPConnection(ip, port, timeout=4)
    try:
        all_headers = {'X-DPGR-Token': token, **(headers or {})}
        connection.request('GET' if data is None else 'POST', path,
                           body=data, headers=all_headers)
        response = connection.getresponse()
        body = response.read(2048)
        return response.status, body
    finally:
        connection.close()


def send(robot_id, run_id, image, token_file, wait_s):
    jpeg = image.read_bytes()
    if (not 4 <= len(jpeg) <= 1_000_000 or
            not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9')):
        raise ValueError('invalid JPEG payload')
    sidecar = image.with_suffix('.json')
    if not sidecar.exists():
        sidecar = Path(str(image) + '.json')
    meta = json.loads(sidecar.read_text())
    if hashlib.sha256(jpeg).hexdigest() != meta['sha256']:
        raise ValueError('pre-captured JPEG hash changed')
    stamp = int(meta.get('capture_ns') or meta.get('capture_utc_ns') or 0)
    if stamp <= 0:
        raise ValueError('missing capture timestamp')
    token = token_file.read_text().strip()
    if len(token) < 16:
        raise ValueError('invalid live token')
    filename = f'{robot_id}-{run_id}.jpg'
    headers = {
        'Content-Type': 'image/jpeg', 'X-DPGR-Media-Type': 'photo',
        'X-DPGR-Source': robot_id, 'X-DPGR-Filename': filename,
        'X-Capture-Ns': str(stamp), 'X-DPGR-Run-Id': run_id,
    }
    deadline = time.monotonic() + wait_s
    attempts, last_error = 0, ''
    while time.monotonic() < deadline:
        attempts += 1
        try:
            if robot_id == 'R2':
                status, _ = request(PI5_IP, 8088, '/frame', token,
                                    jpeg, headers)
                if status == 204:
                    return {'robot_id': robot_id, 'delivered': True,
                            'bytes': len(jpeg), 'sha256': meta['sha256'],
                            'attempts': attempts, 'path': 'GO-to-Pi5'}
                last_error = f'Pi5 HTTP {status}'
            else:
                status, body = request(GO_IP, 42372, '/roster', token)
                if status != 200:
                    raise OSError(f'GO roster HTTP {status}')
                roster = json.loads(body)
                if (roster.get('run_id') != run_id or
                        robot_id not in roster.get('members', {})):
                    raise OSError('robot is not yet in GO roster')
                headers['X-DPGR-Group-Id'] = roster['group_id']
                status, _ = request(GO_IP, 42372, '/photo/relay', token,
                                    jpeg, headers)
                if status == 200:
                    return {'robot_id': robot_id, 'delivered': True,
                            'bytes': len(jpeg), 'sha256': meta['sha256'],
                            'attempts': attempts, 'path': 'Client-GO-Pi5'}
                last_error = f'GO relay HTTP {status}'
        except (OSError, ValueError, KeyError) as exc:
            last_error = f'{type(exc).__name__}: {exc}'[:160]
        time.sleep(3)
    return {'robot_id': robot_id, 'delivered': False, 'attempts': attempts,
            'error': last_error}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--robot-id', required=True, choices=[f'R{i}' for i in range(1, 6)])
    p.add_argument('--run-id', required=True)
    p.add_argument('--image', type=Path, required=True)
    p.add_argument('--token-file', type=Path, default=Path('/home/ubuntu/DPGR_TB4/state/pi5-live-token'))
    p.add_argument('--wait-s', type=int, default=180)
    args = p.parse_args()
    result = send(args.robot_id, args.run_id, args.image,
                  args.token_file, args.wait_s)
    path = Path('/home/ubuntu/DPGR_TB4/logs') / args.run_id / args.robot_id / 'static-photo-result.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)
    return 0 if result['delivered'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
