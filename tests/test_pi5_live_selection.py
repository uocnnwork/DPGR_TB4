"""The Pi5 may control only a robot in the currently joined GO group."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from pi5_live_control import LiveSelection
from pi5_gallery_receiver import PAGE, Store


def test_current_group_selection_and_departure(tmp_path):
    state = tmp_path / 'gateway.json'
    state.write_text(json.dumps({'run_id': 'run1', 'go_id': 'R2',
                                 'group_interface': 'p2p-wlan0-0'}))
    control = LiveSelection(state, 'long-enough-test-token')
    row = {'run_id': 'run1', 'go_id': 'R2', 'group_id': 'group1',
           'members': {'R2': '10.77.1.1', 'R5': '10.77.1.5'}}
    calls = []

    def request(ip, path, data=None):
        calls.append((ip, path, data))
        return row if path == '/roster' else {'active': True}

    control._request = request
    assert control.peers()['available'] == ['R2', 'R5']
    with pytest.raises(ValueError):
        control.select('R3')
    assert control.select('R5')['selected'] == 'R5'
    assert calls[-1][:2] == ('10.77.1.1', '/live/proxy/start')
    assert control.accepts('R5', 'run1', 'group1')
    assert not control.accepts('R3', 'run1', 'group1')
    assert not control.accepts('R5', 'run1', 'old-group')
    assert control.peers()['selected'] == 'R5'
    assert calls[-1][:2] == ('10.77.1.1', '/live/proxy/renew')
    row['members'].pop('R5')
    assert control.peers()['selected'] is None
    assert not control.accepts('R5', 'run1', 'group1')
    assert control.select('R2')['selected'] == 'R2'
    assert calls[-1][:2] == ('10.77.1.1', '/live/start')


def test_group_identity_and_video_cache(tmp_path):
    state = tmp_path / 'gateway.json'
    state.write_text(json.dumps({'run_id': 'run1', 'go_id': 'R2',
                                 'group_interface': 'p2p-wlan0-0'}))
    control = LiveSelection(state, 'long-enough-test-token')
    control._request = lambda *_args: {'run_id': 'other', 'go_id': 'R2',
                                      'group_id': 'group1', 'members': {'R2': '10.77.1.1'}}
    assert control.peers()['available'] == []
    store = Store(tmp_path / 'photos')
    store.add(b'\xff\xd8test\xff\xd9', 123, 'video-frame', 'R5', 'jpg', '')
    assert store.status()['video_ready']
    store.clear_video()
    assert not store.status()['video_ready']
    assert not (tmp_path / 'video/latest.jpg').exists()
    page = PAGE.decode()
    assert 'Chọn camera trong cụm' in page and "n<=5" in page
    assert 'DejaVu Sans' in page


def test_wired_observer_controls_go_over_ethernet(tmp_path):
    state = tmp_path / 'gateway.json'
    state.write_text(json.dumps({'run_id': 'wired1', 'go_id': 'R4',
                                 'transport': 'ethernet', 'group_interface': 'eth0',
                                 'go_address': '192.168.250.1'}))
    control = LiveSelection(state, 'long-enough-test-token')
    calls = []

    def request(ip, path, data=None):
        calls.append((ip, path))
        return ({'run_id': 'wired1', 'go_id': 'R4', 'group_id': 'group1',
                 'members': {'R4': '10.77.1.1', 'R1': '10.77.1.2'}}
                if path == '/roster' else {'active': True})

    control._request = request
    assert control.peers()['available'] == ['R1', 'R4']
    assert control.select('R1')['selected'] == 'R1'
    assert calls[-1] == ('192.168.250.1', '/live/proxy/start')
    assert calls[0] == ('192.168.250.1', '/roster')
