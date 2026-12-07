"""The run must not enter private WFD with inactive Nav2 actions."""
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import run_pi5_selective_live as run
from dpgr_tb4.config import Settings


def test_nav2_gate_restarts_inactive_server(monkeypatch):
    monkeypatch.setattr(run, 'NODES', ('R1',))
    replies = iter(['inactive [2]', 'active [3]'])
    restarts = []
    monkeypatch.setattr(run, 'remote', lambda *_args, **_kwargs:
                        {'rc': 0, 'out': next(replies)})
    monkeypatch.setattr(run, 'sudo_remote', lambda *args, **_kwargs:
                        restarts.append(args[2]) or {'rc': 0})
    monkeypatch.setattr(run.time, 'sleep', lambda *_args: None)
    run.ensure_nav2_active('test-password')
    assert restarts == [['systemctl', 'restart', 'dpgr-preflight-nav-r1.service']]


def test_nav2_gate_stops_when_restart_fails(monkeypatch):
    monkeypatch.setattr(run, 'NODES', ('R1',))
    monkeypatch.setattr(run, 'remote', lambda *_args, **_kwargs:
                        {'rc': 0, 'out': 'inactive [2]'})
    monkeypatch.setattr(run, 'sudo_remote', lambda *_args, **_kwargs:
                        {'rc': 1})
    with pytest.raises(RuntimeError, match='Nav2 restart failed'):
        run.ensure_nav2_active('test-password')


def test_nav2_gate_checks_only_mobile_robot(monkeypatch):
    checked = []
    def probe(ip, *_args, **_kwargs):
        checked.append(ip)
        return {'rc': 0, 'out': 'active [3]'}
    monkeypatch.setattr(run, 'remote', probe)
    run.ensure_nav2_active('test-password', ('R5',))
    assert checked == [run.base.ROBOTS['R5']['ip']]


def test_gallery_gate_requires_reachable_page(monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise OSError('connection refused')

    monkeypatch.setattr(run, 'urlopen', unavailable)
    with pytest.raises(RuntimeError, match='open_pi5_web.py'):
        run.check_local_gallery()


def test_only_r5_moves_in_full_experiment():
    profiles = run.runtimes(600, full_experiment=True, mobile_robot='R5')
    for rid, encoded in profiles.items():
        profile = yaml.safe_load(encoded)
        assert profile['features']['mobility'] is (rid == 'R5')
        assert profile['safety']['motion_verified'] is (rid == 'R5')
        assert profile['features']['move'] is True
        assert profile['features']['role_change'] is True
        assert profile['job']['payload_mode'] == 'camera'


def test_stationary_nodes_keep_virtual_coverage_with_pose(tmp_path):
    robots = tmp_path / 'robots.yaml'
    robots.write_text(run.robot_manifest(full_experiment=True))
    for rid, encoded in run.runtimes(600, full_experiment=True,
                                     mobile_robot='R5').items():
        runtime = tmp_path / f'{rid}.yaml'
        runtime.write_text(encoded)
        settings = Settings.read(rid, 'r5_only_test', robots,
                                 run.ROOT / 'config/arena.yaml', runtime)
        assert settings.runtime['features']['mobility'] is (rid == 'R5')
        assert settings.runtime['radio']['virtual_coverage']['range_m'] == 10


def test_full_stationary_profile_retains_jobs_and_role_decisions(tmp_path):
    robots = tmp_path / 'robots.yaml'
    robots.write_text(run.robot_manifest(full_experiment=True))
    for rid, encoded in run.runtimes(900, stationary=True,
                                     full_experiment=True).items():
        runtime = tmp_path / f'{rid}.yaml'
        runtime.write_text(encoded)
        settings = Settings.read(rid, 'static_full_test', robots,
                                 run.ROOT / 'config/arena.yaml', runtime)
        assert settings.runtime['features']['mobility'] is False
        assert settings.runtime['job']['enabled'] is True
        assert settings.runtime['features']['role_change'] is True
        assert settings.runtime['run_duration_s'] == 900
