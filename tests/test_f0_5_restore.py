from types import SimpleNamespace

import pytest

from dpgr_tb4.agent import Agent
from dpgr_tb4 import ops
from tools import txpower_restore


def test_txpower_restore_checks_driver_readback(monkeypatch):
    observations = iter((24.0, 31.0, 31.0))
    calls = []
    monkeypatch.setattr(txpower_restore, 'measured_dbm', lambda: next(observations))
    monkeypatch.setattr(txpower_restore.subprocess, 'run',
                        lambda argv, **_kw: (calls.append(argv) or
                                            SimpleNamespace(returncode=0, stderr='')))
    result = txpower_restore.restore_dbm(31.0)
    assert result['verified'] is True
    assert result['after_dbm'] == 31.0
    assert len(calls) == 1 and calls[0][-1] == 'auto'


def test_txpower_restore_fails_closed_if_readback_differs(monkeypatch):
    monkeypatch.setattr(txpower_restore, 'measured_dbm', lambda: 24.0)
    monkeypatch.setattr(txpower_restore.subprocess, 'run',
                        lambda *_a, **_kw: SimpleNamespace(returncode=0, stderr=''))
    result = txpower_restore.restore_dbm(31.0)
    assert result['verified'] is False
    assert len(result['commands']) == 2


def test_agent_stop_waits_for_owned_goal_cancel_ack(monkeypatch):
    events = []
    future = SimpleNamespace(done=lambda: True,
                             result=lambda: SimpleNamespace(goals_canceling=[object()]))
    goal = SimpleNamespace(cancel_goal_async=lambda: future)
    fake = SimpleNamespace(nav_client=object(), nav_pending=False, nav_goal=goal,
                           log=SimpleNamespace(event=lambda *a, **kw: events.append((a, kw))))
    monkeypatch.setattr('dpgr_tb4.agent.rclpy.spin_until_future_complete',
                        lambda *_a, **_kw: None)
    assert Agent._cancel_owned_goal(fake) is True
    assert events == [(('NAV2_CANCEL_ON_STOP',), {'confirmed': True})]


def test_stop_refuses_reused_pid(monkeypatch, tmp_path):
    path = tmp_path / 'dpgr-trial-R1.pid'
    path.write_text('12345\n')
    monkeypatch.setattr(ops, 'pid_path', lambda *_args: path)
    monkeypatch.setattr(ops, 'alive', lambda _pid: True)
    monkeypatch.setattr(ops.os, 'getpgid', lambda _pid: 12345)
    original = type(path).read_bytes
    monkeypatch.setattr(type(path), 'read_bytes',
                        lambda p: b'unrelated-process' if str(p).endswith('/cmdline')
                        else original(p))
    monkeypatch.setattr(ops.os, 'killpg', lambda *_args: pytest.fail('wrong PID killed'))
    result = ops.stop('trial', 'R1')
    assert result['reason'] == 'pid_ownership_mismatch'
    assert path.exists()
