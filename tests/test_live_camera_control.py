"""The robot's live lease is limited by membership and MOVE state."""
import json
from pathlib import Path
import urllib.error
import urllib.request
import pytest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading

from dpgr_tb4.live import LiveCameraControl
from dpgr_tb4.transport import GroupSnapshot, Membership


class FakeLog:
    def event(self, *_args, **_kwargs):
        pass


class FakeFrames:
    def wait_new(self, *_args):
        raise TimeoutError()


class FakeAgent:
    def __init__(self):
        self.settings = type('Settings', (), {'run_id': 'run1', 'robot_id': 'R2',
                            'robots': ({'robot_id': 'R2'}, {'robot_id': 'R5'})})()
        self.membership = Membership()
        self.membership.set(GroupSnapshot('GO', 'group1', 1, 'R2', '127.0.0.1',
                                          {'R2': '127.0.0.1', 'R5': '10.77.1.5'}))
        self.move_client = None
        self.move_outbound = None
        self.stop_event = type('Stop', (), {'is_set': lambda self: False})()
        self.frames = FakeFrames()
        self.log = FakeLog()


def test_roster_start_and_move_priority(tmp_path):
    token = tmp_path / 'token'
    token.write_text('long-enough-test-token')
    agent = FakeAgent()
    controller = LiveCameraControl(agent, {'token_file': str(token),
                                            'pi5_wfd_ip': '127.0.0.1', 'port': 0})
    try:
        controller.sync('127.0.0.1', 'group1')
        port = controller.server.server_port

        def request(path, body=None, secret='long-enough-test-token'):
            data = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(f'http://127.0.0.1:{port}{path}', data=data,
                                         headers={'X-DPGR-Token': secret})
            with urllib.request.urlopen(req, timeout=2) as response:
                return json.load(response)

        assert request('/roster')['members']['R5'] == '10.77.1.5'
        try:
            request('/roster', secret='bad')
            assert False, 'unauthenticated roster must be rejected'
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
        body = {'run_id': 'run1', 'group_id': 'group1'}
        assert request('/live/start', body)['active']
        assert controller.eligible()
        agent.move_outbound = {'client': 'R5'}
        assert 'R5' not in request('/roster')['members']
        assert controller.eligible()  # GO can still stream while its client moves.
        agent.move_outbound = None
        agent.move_client = object()
        assert not controller.eligible()
        agent.move_client = None
        agent.membership.set(GroupSnapshot('DISCONNECTED', '', 0, '', '', {}))
        assert not controller.eligible()
    finally:
        controller.stop()


def test_wired_go_control_listens_on_ethernet_too(tmp_path):
    token = tmp_path / 'token'
    token.write_text('long-enough-test-token')
    agent = FakeAgent()
    controller = LiveCameraControl(agent, {'token_file': str(token),
                                           'pi5_wfd_ip': '127.0.0.1',
                                           'wired_observer': True, 'port': 0})
    try:
        controller.sync('127.0.0.1', 'group1')
        assert controller.server.server_address[0] == '0.0.0.0'
        request = urllib.request.Request(
            f'http://127.0.0.1:{controller.server.server_port}/roster',
            headers={'X-DPGR-Token': 'long-enough-test-token'})
        with urllib.request.urlopen(request, timeout=2) as response:
            assert json.load(response)['go_id'] == 'R2'
    finally:
        controller.stop()


def test_go_proxies_selected_client_and_rejects_move(tmp_path, monkeypatch):
    token = tmp_path / 'token'
    token.write_text('long-enough-test-token')
    agent = FakeAgent()
    controller = LiveCameraControl(agent, {'token_file': str(token),
                                           'pi5_wfd_ip': '127.0.0.1', 'port': 0})
    sent = []
    controller._control_request = lambda ip, path, body: (
        sent.append((ip, path, body)) or {'active': path != '/live/stop'})

    class FakeResponse:
        status = 204

        def read(self):
            return b''

    class FakeConnection:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, method, path, body, headers):
            sent.append((method, path, body, headers))

        def getresponse(self):
            return FakeResponse()

        def close(self):
            pass

    try:
        controller.sync('127.0.0.1', 'group1')
        body = {'run_id': 'run1', 'group_id': 'group1', 'robot_id': 'R5'}
        request = urllib.request.Request(
            f'http://127.0.0.1:{controller.server.server_port}/live/proxy/start',
            data=json.dumps(body).encode(),
            headers={'X-DPGR-Token': 'long-enough-test-token'})
        with urllib.request.urlopen(request, timeout=2) as response:
            assert json.load(response)['active']
        assert sent[-1] == ('10.77.1.5', '/live/start',
                            {'run_id': 'run1', 'group_id': 'group1', 'via_go': True})
        monkeypatch.setattr('dpgr_tb4.live.http.client.HTTPConnection', FakeConnection)
        controller.proxy_frame('10.77.1.5', {
            'X-DPGR-Source': 'R5', 'X-DPGR-Run-Id': 'run1',
            'X-DPGR-Group-Id': 'group1', 'X-Capture-Ns': '123'}, b'\xff\xd8abc\xff\xd9')
        assert sent[-1][1] == '/frame'
        with pytest.raises(ValueError):
            controller.proxy_frame('10.77.1.6', {
                'X-DPGR-Source': 'R5', 'X-DPGR-Run-Id': 'run1',
                'X-DPGR-Group-Id': 'group1'}, b'\xff\xd8abc\xff\xd9')
        agent.move_outbound = {'client': 'R5'}
        with pytest.raises(ValueError):
            controller.proxy_command('renew', body)
        with pytest.raises(ValueError):
            controller.proxy_frame('10.77.1.5', {
                'X-DPGR-Source': 'R5', 'X-DPGR-Run-Id': 'run1',
                'X-DPGR-Group-Id': 'group1'}, b'\xff\xd8abc\xff\xd9')
    finally:
        controller.stop()


def test_client_frame_reaches_pi5_through_go(tmp_path):
    received = []

    class Pi5Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, self.headers.get('X-DPGR-Source'),
                             self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(204)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def log_message(self, *_args):
            pass

    pi5 = ThreadingHTTPServer(('127.0.0.1', 0), Pi5Handler)
    thread = threading.Thread(target=pi5.serve_forever, daemon=True)
    thread.start()
    token = tmp_path / 'token'
    token.write_text('long-enough-test-token')
    agent = FakeAgent()
    agent.membership.set(GroupSnapshot('GO', 'group1', 1, 'R2', '127.0.0.1',
                                       {'R2': '127.0.0.1', 'R5': '127.0.0.1'}))
    controller = LiveCameraControl(agent, {'token_file': str(token),
                                           'pi5_wfd_ip': '127.0.0.1', 'pi5_port': pi5.server_port,
                                           'port': 0})
    controller._control_request = lambda *_args: {'active': True}
    try:
        controller.sync('127.0.0.1', 'group1')
        port = controller.server.server_port
        body = {'run_id': 'run1', 'group_id': 'group1', 'robot_id': 'R5'}
        request = urllib.request.Request(
            f'http://127.0.0.1:{port}/live/proxy/start',
            data=json.dumps(body).encode(),
            headers={'X-DPGR-Token': 'long-enough-test-token'})
        with urllib.request.urlopen(request, timeout=2) as response:
            assert json.load(response)['active']
        frame = b'\xff\xd8small-jpeg\xff\xd9'
        request = urllib.request.Request(
            f'http://127.0.0.1:{port}/live/frame', data=frame, headers={
                'X-DPGR-Token': 'long-enough-test-token', 'X-DPGR-Source': 'R5',
                'X-DPGR-Run-Id': 'run1', 'X-DPGR-Group-Id': 'group1',
                'X-Capture-Ns': '123'})
        with urllib.request.urlopen(request, timeout=2) as response:
            assert json.load(response)['ok']
        assert received == [('/frame', 'R5', frame)]
    finally:
        controller.stop()
        pi5.shutdown()
        pi5.server_close()
        thread.join(timeout=2)
