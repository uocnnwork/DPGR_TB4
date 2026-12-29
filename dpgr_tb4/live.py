"""Optional in-group camera control, bound only to the current WFD address.

Pi5 asks the GO for its current roster and controls one robot directly over
that WFD group. A short lease and group-identity check stop streaming when a
client leaves, a MOVE begins, or the browser stops renewing the request.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
from pathlib import Path
import random
import threading
import time


def experiment_active(agent):
    event = getattr(agent, 'experiment_started', None)
    return event is None or event.is_set()


class LiveCameraControl:
    def __init__(self, agent, config):
        self.agent = agent
        self.config = config
        self.token = Path(config['token_file']).expanduser().read_text().strip()
        if len(self.token) < 16:
            raise ValueError('live control token is too short')
        self.lock = threading.RLock()
        self.server = None
        self.server_thread = None
        self.sender_thread = None
        self.address = None
        self.group_id = None
        self.lease_until = 0.0
        self.last_capture_ns = 0
        self.sent = 0
        self.via_go = False
        self.proxy_target = None
        self.proxy_lease_until = 0.0
        self.photo_thread = None

    def _control_request(self, ip, path, body):
        connection = http.client.HTTPConnection(ip, int(self.config.get('port', 42372)), timeout=2)
        try:
            connection.request('POST', path, body=json.dumps(body).encode(), headers={
                'Content-Type': 'application/json', 'X-DPGR-Token': self.token})
            response = connection.getresponse()
            payload = response.read(512)
            if response.status != 200:
                raise OSError(f'client control returned {response.status}: {payload[:80]!r}')
            return json.loads(payload)
        finally:
            connection.close()

    def proxy_command(self, action, body):
        """GO forwards Pi5's selection to a client, avoiding P2P client isolation."""
        if not experiment_active(self.agent):
            raise ValueError('initial groups are not ready')
        roster = self.roster()
        rid = body.get('robot_id')
        if not roster or rid == self.agent.settings.robot_id or rid not in roster['members']:
            raise ValueError('target is not an associated client in this group')
        if body.get('run_id') != roster['run_id'] or body.get('group_id') != roster['group_id']:
            raise ValueError('group identity changed')
        if action != 'start':
            with self.lock:
                if self.proxy_target != rid or self.proxy_lease_until <= time.monotonic():
                    raise ValueError('selection lease expired')
        target = roster['members'][rid]
        forwarded = {'run_id': body['run_id'], 'group_id': body['group_id'], 'via_go': True}
        if action == 'stop':
            with self.lock:
                self.proxy_target = None
                self.proxy_lease_until = 0
        result = self._control_request(target, '/live/' + action, forwarded)
        if action != 'stop':
            with self.lock:
                self.proxy_target = rid
                self.proxy_lease_until = time.monotonic() + 6
        return result

    def proxy_frame(self, peer_ip, headers, jpeg):
        state = self.agent.membership.get()
        with self.lock:
            rid, lease = self.proxy_target, self.proxy_lease_until
        roster = self.roster()
        coverage_ok = getattr(self.agent, '_coverage_data_allowed', lambda peer=None: True)
        if (state.role != 'GO' or not roster or rid is None or
                not coverage_ok(rid) or
                time.monotonic() >= lease or roster['members'].get(rid) != peer_ip or
                headers.get('X-DPGR-Source') != rid or
                headers.get('X-DPGR-Run-Id') != roster['run_id'] or
                headers.get('X-DPGR-Group-Id') != roster['group_id'] or
                not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9')):
            raise ValueError('frame is not from the selected in-group client')
        connection = http.client.HTTPConnection(
            self.config.get('pi5_wfd_ip', '10.77.1.100'),
            int(self.config.get('pi5_port', 8088)), timeout=2)
        try:
            connection.request('POST', '/frame', body=jpeg, headers={
                'Content-Type': 'image/jpeg', 'X-DPGR-Token': self.token,
                'X-DPGR-Media-Type': 'video-frame', 'X-DPGR-Source': rid,
                'X-DPGR-Run-Id': roster['run_id'],
                'X-DPGR-Group-Id': roster['group_id'],
                'X-Capture-Ns': headers.get('X-Capture-Ns', '0')})
            response = connection.getresponse()
            response.read()
            if response.status != 204:
                raise OSError(f'Pi5 rejected relayed frame: {response.status}')
        finally:
            connection.close()

    def proxy_photo(self, peer_ip, headers, jpeg):
        """Forward one verified in-group Client snapshot to Pi5's gallery."""
        roster = self.roster()
        rid = headers.get('X-DPGR-Source')
        coverage_ok = getattr(self.agent, '_coverage_data_allowed', lambda peer=None: True)
        filename = headers.get('X-DPGR-Filename', '')
        if (not roster or not coverage_ok(rid) or rid not in roster['members'] or
                rid == self.agent.settings.robot_id or
                roster['members'][rid] != peer_ip or
                headers.get('X-DPGR-Run-Id') != roster['run_id'] or
                headers.get('X-DPGR-Group-Id') != roster['group_id'] or
                not filename.startswith(rid + '-') or
                not filename.endswith('.jpg') or len(filename) > 100 or
                not jpeg.startswith(b'\xff\xd8') or
                not jpeg.endswith(b'\xff\xd9')):
            raise ValueError('photo is not from a verified in-group client')
        connection = http.client.HTTPConnection(
            self.config.get('pi5_wfd_ip', '10.77.1.100'),
            int(self.config.get('pi5_port', 8088)), timeout=4)
        try:
            connection.request('POST', '/frame', body=jpeg, headers={
                'Content-Type': 'image/jpeg', 'X-DPGR-Token': self.token,
                'X-DPGR-Media-Type': 'photo', 'X-DPGR-Source': rid,
                'X-DPGR-Filename': filename,
                'X-Capture-Ns': headers.get('X-Capture-Ns', '0'),
                'X-DPGR-Run-Id': roster['run_id'],
                'X-DPGR-Group-Id': roster['group_id']})
            response = connection.getresponse()
            response.read()
            if response.status != 204:
                raise OSError(f'Pi5 rejected photo: {response.status}')
            if self.config.get('observer_photo_enabled'):
                self.agent.log.event('OBS_PHOTO_RELAYED', source=rid,
                                     bytes=len(jpeg),
                                     capture_ns=headers.get('X-Capture-Ns', '0'),
                                     media_class='observer_photo')
        finally:
            connection.close()

    def observer_present(self):
        """Check Pi5's authenticated view of this GO and group, not merely its IP."""
        state = self.agent.membership.get()
        if state.role != 'GO' or state.group_id != self.group_id:
            return False
        connection = http.client.HTTPConnection(
            self.config.get('pi5_wfd_ip', '10.77.1.100'),
            int(self.config.get('pi5_port', 8088)), timeout=1.5)
        try:
            connection.request('GET', '/observer',
                               headers={'X-DPGR-Token': self.token})
            response = connection.getresponse()
            if response.status != 200:
                response.read(1024)
                return False
            row = json.loads(response.read(1024))
            return (row.get('run_id') == self.agent.settings.run_id and
                    row.get('go_id') == self.agent.settings.robot_id and
                    row.get('group_id') == state.group_id)
        except (OSError, ValueError, http.client.HTTPException):
            return False
        finally:
            connection.close()

    def eligible(self):
        state = self.agent.membership.get()
        with self.lock:
            group_id = self.group_id
            lease_until = self.lease_until
        coverage_ok = getattr(self.agent, '_coverage_data_allowed', lambda peer=None: True)
        return (experiment_active(self.agent) and
                self.server is not None and state.group_id == group_id and
                state.role in ('GO', 'CLIENT') and
                coverage_ok() and
                time.monotonic() < lease_until and
                self.agent.move_client is None and
                not self.agent.stop_event.is_set())

    def roster(self):
        state = self.agent.membership.get()
        if state.role != 'GO' or state.group_id != self.group_id:
            return None
        moving = ((self.agent.move_outbound or {}).get('client')
                  if isinstance(self.agent.move_outbound, dict) else None)
        return {'run_id': self.agent.settings.run_id,
                'go_id': self.agent.settings.robot_id,
                'group_id': state.group_id,
                'selected': (self.proxy_target if self.proxy_lease_until > time.monotonic()
                             else self.agent.settings.robot_id if self.eligible() else None),
                'members': {rid: ip for rid, ip in state.members.items()
                            if experiment_active(self.agent) and
                            ip and rid != moving and
                            rid in {r['robot_id'] for r in self.agent.settings.robots} and
                            getattr(self.agent, '_coverage_data_allowed',
                                    lambda peer=None: True)(rid)}}

    def sync(self, address, group_id):
        if self.server is not None and (self.address, self.group_id) == (address, group_id):
            return
        self.stop()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def send_json(self, code, value):
                data = json.dumps(value).encode()
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(data)

            def authorized(self):
                state = owner.agent.membership.get()
                allowed = {owner.config.get('pi5_wfd_ip', '10.77.1.100')}
                if state.role == 'CLIENT' and state.go_ip:
                    allowed.add(state.go_ip)
                return (self.client_address[0] in allowed and
                        self.headers.get('X-DPGR-Token') == owner.token)

            def do_GET(self):
                roster = owner.roster() if self.path in ('/roster', '/observer-ready') else None
                member_request = (roster is not None and
                                  self.headers.get('X-DPGR-Token') == owner.token and
                                  self.client_address[0] in roster['members'].values())
                if not self.authorized() and not member_request:
                    self.send_json(403, {'error': 'forbidden'})
                elif self.path == '/roster':
                    self.send_json(200 if roster else 409,
                                   roster or {'error': 'not_go'})
                elif self.path == '/observer-ready':
                    self.send_json(200 if roster else 409,
                                   {'ready': owner.observer_present() if roster else False,
                                    'group_id': owner.group_id,
                                    'selected': roster.get('selected') if roster else None,
                                    'members': roster.get('members', {}) if roster else {}})
                else:
                    self.send_json(404, {'error': 'not_found'})

            def do_POST(self):
                if self.path == '/pilot/stop':
                    if not self.authorized():
                        self.send_json(403, {'error': 'forbidden'})
                        return
                    try:
                        body = json.loads(self.rfile.read(min(int(self.headers.get('Content-Length', '0')), 512)))
                    except (ValueError, json.JSONDecodeError):
                        self.send_json(400, {'error': 'invalid_body'})
                        return
                    if (not owner.config.get('pilot_photo_enabled') or
                            body.get('run_id') != owner.agent.settings.run_id):
                        self.send_json(409, {'error': 'wrong_run'})
                        return
                    state = owner.agent.membership.get()
                    if state.role == 'GO':
                        if self.client_address[0] != owner.config.get('pi5_wfd_ip', '10.77.1.100'):
                            self.send_json(403, {'error': 'Pi5 only'})
                            return
                        roster = owner.roster()
                        results = {}
                        targets = dict(roster['members'])
                        # Fixed robot WFD addresses also reach clients whose
                        # roster announcement has not yet arrived at the GO.
                        for rid in owner.config.get('pilot_robot_ids', ()):
                            if rid == owner.agent.settings.robot_id:
                                continue
                            targets.setdefault(rid, f'10.77.1.{int(rid[1:]) + 1}')
                        for rid, ip in targets.items():
                            if rid == owner.agent.settings.robot_id:
                                continue
                            try:
                                results[rid] = owner._control_request(ip, '/pilot/stop', body)
                            except (OSError, ValueError) as exc:
                                results[rid] = {'error': type(exc).__name__}
                        threading.Timer(3, setattr, args=(owner.agent, 'stop_requested', True)).start()
                        self.send_json(200, {'stop_sent': results})
                    else:
                        threading.Timer(1, setattr, args=(owner.agent, 'stop_requested', True)).start()
                        self.send_json(200, {'stopping': True})
                    return
                if self.path == '/photo/relay':
                    if self.headers.get('X-DPGR-Token') != owner.token:
                        self.send_json(403, {'error': 'forbidden'})
                        return
                    try:
                        size = int(self.headers.get('Content-Length', '0'))
                        if not 4 <= size <= 1_000_000:
                            raise ValueError('invalid photo length')
                        owner.proxy_photo(self.client_address[0], self.headers,
                                          self.rfile.read(size))
                    except (ValueError, OSError) as exc:
                        self.send_json(409, {'error': str(exc)[:120]})
                        return
                    self.send_json(200, {'ok': True})
                    return
                if self.path == '/live/frame':
                    if self.headers.get('X-DPGR-Token') != owner.token:
                        self.send_json(403, {'error': 'forbidden'})
                        return
                    try:
                        size = int(self.headers.get('Content-Length', '0'))
                        if not 4 <= size <= 1_000_000:
                            raise ValueError('invalid frame length')
                        owner.proxy_frame(self.client_address[0], self.headers,
                                          self.rfile.read(size))
                    except (ValueError, OSError) as exc:
                        self.send_json(409, {'error': str(exc)[:120]})
                        return
                    self.send_json(200, {'ok': True})
                    return
                if not self.authorized():
                    self.send_json(403, {'error': 'forbidden'})
                    return
                if self.path not in ('/live/start', '/live/stop', '/live/renew',
                                     '/live/proxy/start', '/live/proxy/stop',
                                     '/live/proxy/renew'):
                    self.send_json(404, {'error': 'not_found'})
                    return
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 2 <= size <= 512:
                        raise ValueError('invalid body length')
                    body = json.loads(self.rfile.read(size))
                except (ValueError, json.JSONDecodeError):
                    self.send_json(400, {'error': 'invalid_body'})
                    return
                state = owner.agent.membership.get()
                valid = (body.get('run_id') == owner.agent.settings.run_id and
                         body.get('group_id') == owner.group_id == state.group_id and
                         state.role in ('GO', 'CLIENT'))
                if not valid:
                    self.send_json(409, {'error': 'group_changed'})
                    return
                if self.path.startswith('/live/proxy/'):
                    if self.client_address[0] != owner.config.get('pi5_wfd_ip', '10.77.1.100'):
                        self.send_json(403, {'error': 'Pi5 only'})
                        return
                    try:
                        result = owner.proxy_command(self.path.rsplit('/', 1)[-1], body)
                    except (ValueError, OSError) as exc:
                        self.send_json(409, {'error': str(exc)[:120]})
                        return
                    self.send_json(200, result)
                    return
                if self.path == '/live/stop':
                    with owner.lock:
                        owner.lease_until = 0
                        owner.via_go = False
                    self.send_json(200, {'active': False})
                    return
                if not experiment_active(owner.agent):
                    self.send_json(409, {'error': 'initial_groups_not_ready'})
                    return
                if owner.agent.move_client is not None:
                    self.send_json(409, {'error': 'moving'})
                    return
                with owner.lock:
                    if self.path == '/live/renew' and owner.lease_until <= time.monotonic():
                        self.send_json(409, {'error': 'lease_expired'})
                        return
                    owner.lease_until = time.monotonic() + 6
                    owner.via_go = bool(body.get('via_go') and state.role == 'CLIENT')
                    if owner.sender_thread is None or not owner.sender_thread.is_alive():
                        owner.sender_thread = threading.Thread(
                            target=owner.send_loop, args=(owner.group_id,), daemon=True)
                        owner.sender_thread.start()
                self.send_json(200, {'active': True})

            def log_message(self, *_args):
                pass

        # A wired observer reaches the GO through eth0, while WFD Clients
        # continue to use the same control server on the GO group address.
        bind_address = ('0.0.0.0' if self.agent.membership.get().role == 'GO' and
                        self.config.get('wired_observer') else address)
        self.server = ThreadingHTTPServer((bind_address, int(self.config.get('port', 42372))), Handler)
        self.address, self.group_id = address, group_id
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        if (self.config.get('pilot_photo_enabled') or
                self.config.get('observer_photo_enabled')):
            self.photo_thread = threading.Thread(target=self.photo_loop, args=(group_id,), daemon=True)
            self.photo_thread.start()

    def photo_loop(self, group_id):
        """Send newly captured camera frames at randomized intervals, except selected video."""
        rid = self.agent.settings.robot_id
        rng = random.Random(time.time_ns() ^ hash(rid))
        while self.group_id == group_id and not self.agent.stop_event.is_set():
            interval = rng.uniform(float(self.config.get('photo_min_interval_s', 9)),
                                   float(self.config.get('photo_max_interval_s', 18)))
            if self.agent.stop_event.wait(interval):
                break
            if not experiment_active(self.agent):
                continue
            state = self.agent.membership.get()
            if state.group_id != group_id or state.role not in ('GO', 'CLIENT'):
                continue
            if not getattr(self.agent, '_coverage_data_allowed',
                           lambda peer=None: True)():
                continue
            if self.eligible() or self.agent.move_client is not None:
                continue
            try:
                raw_transport = bool(self.config.get('raw_transport'))
                if state.role == 'GO':
                    if self.config.get('observer_photo_enabled') and not self.observer_present():
                        continue
                    if self.proxy_target and self.proxy_lease_until > time.monotonic():
                        selected = self.proxy_target
                    else:
                        selected = None
                    if selected == rid:
                        continue
                    target, port, path = self.config.get('pi5_wfd_ip', '10.77.1.100'), int(self.config.get('pi5_port', 8088)), '/frame'
                else:
                    target, port, path = state.go_ip, int(self.config.get('port', 42372)), '/photo/relay'
                    connection = http.client.HTTPConnection(target, port, timeout=2)
                    try:
                        connection.request('GET', '/observer-ready' if
                                           self.config.get('observer_photo_enabled') else '/roster',
                                           headers={'X-DPGR-Token': self.token})
                        response = connection.getresponse()
                        roster = json.loads(response.read(2048)) if response.status == 200 else {}
                    finally:
                        connection.close()
                    if self.config.get('observer_photo_enabled'):
                        if (roster.get('group_id') != group_id or not roster.get('ready') or
                                roster.get('selected') == rid or
                                rid not in roster.get('members', {})):
                            continue
                    elif (roster.get('group_id') != group_id or
                          roster.get('selected') == rid or
                          rid not in roster.get('members', {})):
                        continue
                trigger = time.time_ns()
                if raw_transport:
                    if state.role != 'GO':
                        continue  # RAW pilot is restricted to the single-GO test.
                    payload, stamp, width, height, step = self.agent.raw_frames.wait_new(trigger, 2)
                    target, port, path = self.config.get('pi5_wfd_ip', '10.77.1.100'), int(self.config.get('pi5_port', 8088)), '/raw-frame'
                else:
                    payload, stamp = self.agent.frames.wait_new(trigger, 2)
                if (time.time_ns() - stamp > 2_000_000_000 or
                        self.eligible() or self.group_id != group_id):
                    continue
                filename = f'{rid}-{self.agent.settings.run_id}-{stamp}' + ('.raw' if raw_transport else '.jpg')
                headers = {'Content-Type': 'application/octet-stream' if raw_transport else 'image/jpeg',
                           'X-DPGR-Token': self.token,
                           'X-DPGR-Media-Type': 'photo', 'X-DPGR-Source': rid,
                           'X-DPGR-Filename': filename, 'X-Capture-Ns': str(stamp),
                           'X-DPGR-Run-Id': self.agent.settings.run_id,
                           'X-DPGR-Group-Id': group_id}
                if raw_transport:
                    headers.update({'X-Frame-Width': str(width), 'X-Frame-Height': str(height),
                                    'X-Frame-Step': str(step), 'X-Frame-Encoding': 'bgr8'})
                connection = http.client.HTTPConnection(target, port, timeout=4)
                try:
                    started_ns = time.monotonic_ns()
                    if self.config.get('observer_photo_enabled'):
                        self.agent.log.event('OBS_PHOTO_TX_START', source=rid,
                                             bytes=len(payload), capture_ns=stamp,
                                             group_id=group_id,
                                             media_class='observer_photo')
                    connection.request('POST', path, body=payload, headers=headers)
                    response = connection.getresponse()
                    response.read()
                    expected = 204 if state.role == 'GO' else 200
                    if response.status != expected:
                        raise OSError(f'photo HTTP {response.status}')
                    if self.config.get('pilot_photo_enabled'):
                        self.agent.log.event('PILOT_PHOTO_SENT', bytes=len(payload),
                                             capture_ns=stamp,
                                             format='raw-bgr8' if raw_transport else 'jpeg')
                    if self.config.get('observer_photo_enabled'):
                        self.agent.log.event('OBS_PHOTO_DELIVERED', source=rid,
                                             bytes=len(payload), capture_ns=stamp,
                                             group_id=group_id,
                                             transfer_duration_ns=time.monotonic_ns()-started_ns,
                                             media_class='observer_photo')
                finally:
                    connection.close()
            except (OSError, TimeoutError, ValueError, KeyError) as exc:
                self.agent.log.event(
                    'OBS_PHOTO_FAILED' if self.config.get('observer_photo_enabled')
                    else 'PILOT_PHOTO_FAILED', reason=type(exc).__name__,
                    media_class='observer_photo' if self.config.get('observer_photo_enabled')
                    else 'pilot_photo')

    def send_loop(self, group_id):
        fps = float(self.config.get('fps', 2))
        interval = 1 / fps
        last_sent = 0.0
        connection = None
        connection_endpoint = None
        while self.group_id == group_id and self.eligible():
            try:
                raw_transport = bool(self.config.get('raw_transport'))
                if raw_transport:
                    payload, stamp, width, height, step = self.agent.raw_frames.wait_new(
                        self.last_capture_ns + 1, 1)
                else:
                    payload, stamp = self.agent.frames.wait_new(self.last_capture_ns + 1, 1)
            except TimeoutError:
                continue
            self.last_capture_ns = stamp
            if (self.group_id != group_id or not self.eligible() or
                    time.time_ns() - stamp > 2_000_000_000):
                continue
            delay = last_sent + interval - time.monotonic()
            if delay > 0 and self.agent.stop_event.wait(delay):
                break
            if self.group_id != group_id or not self.eligible():
                break
            try:
                if raw_transport:
                    if len(payload) > 4_000_000:
                        raise ValueError('RAW frame exceeds test limit')
                elif self.config.get('native_jpeg'):
                    if (len(payload) > 1_000_000 or
                            not payload.startswith(b'\xff\xd8') or
                            not payload.endswith(b'\xff\xd9')):
                        raise ValueError('native JPEG frame is invalid')
                else:
                    import cv2
                    import numpy as np
                    image = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if image is None:
                        raise ValueError('JPEG decode failed')
                    display_width = int(self.config.get('width', 480))
                    if image.shape[1] > display_width:
                        display_height = round(image.shape[0] * display_width / image.shape[1])
                        image = cv2.resize(image, (display_width, display_height))
                    ok, encoded = cv2.imencode('.jpg', image, [
                        cv2.IMWRITE_JPEG_QUALITY, int(self.config.get('jpeg_quality', 65))])
                    if not ok or len(encoded) > 1_000_000:
                        raise ValueError('live JPEG encode or size failed')
                    payload = encoded.tobytes()
            except Exception as exc:
                self.agent.log.event('LIVE_FRAME_ENCODE_FAILED', reason=type(exc).__name__)
                continue
            state = self.agent.membership.get()
            with self.lock:
                via_go = self.via_go
            endpoint = (state.go_ip if via_go else self.config.get('pi5_wfd_ip', '10.77.1.100'),
                        int(self.config.get('port', 42372) if via_go else
                            self.config.get('pi5_port', 8088)))
            if connection is None or connection_endpoint != endpoint:
                if connection is not None:
                    connection.close()
                connection = http.client.HTTPConnection(*endpoint, timeout=2)
                connection_endpoint = endpoint
            try:
                headers = {
                    'Content-Type': 'application/octet-stream' if raw_transport else 'image/jpeg',
                    'X-DPGR-Token': self.token,
                    'X-DPGR-Media-Type': 'video-frame',
                    'X-DPGR-Source': self.agent.settings.robot_id,
                    'X-DPGR-Run-Id': self.agent.settings.run_id,
                    'X-DPGR-Group-Id': self.group_id,
                    'X-Capture-Ns': str(stamp)}
                if raw_transport:
                    headers.update({'X-Frame-Width': str(width), 'X-Frame-Height': str(height),
                                    'X-Frame-Step': str(step), 'X-Frame-Encoding': 'bgr8'})
                connection.request('POST', '/raw-frame' if raw_transport else
                                   '/live/frame' if via_go else '/frame',
                                   body=payload, headers=headers)
                response = connection.getresponse()
                response.read()
                if response.status == (204 if raw_transport else 200 if via_go else 204):
                    self.sent += 1
                    last_sent = time.monotonic()
                    self.agent.log.event('OBS_VIDEO_FRAME_SENT',
                                         source=self.agent.settings.robot_id,
                                         bytes=len(payload), capture_ns=stamp,
                                         group_id=self.group_id, via_go=via_go,
                                         media_class='observer_video')
                else:
                    self.agent.log.event('LIVE_FRAME_REJECTED', status=response.status)
            except (OSError, http.client.HTTPException) as exc:
                self.agent.log.event('LIVE_FRAME_FAILED', reason=type(exc).__name__)
                connection.close()
                connection = None
                connection_endpoint = None
        if connection is not None:
            connection.close()
        self.agent.log.event('LIVE_STREAM_STOPPED', frames_sent=self.sent)

    def stop(self):
        with self.lock:
            self.lease_until = 0
            server = self.server
            self.server = None
            self.group_id = None
            self.via_go = False
            self.proxy_target = None
            self.proxy_lease_until = 0
        if server is not None:
            server.shutdown()
            server.server_close()
        if self.server_thread:
            self.server_thread.join(timeout=2)
            self.server_thread = None
        if self.sender_thread:
            self.sender_thread.join(timeout=3)
            self.sender_thread = None
        if self.photo_thread:
            self.photo_thread.join(timeout=3)
            self.photo_thread = None
