"""Offline checks for the experiment profile and disjoint observer accounting."""
import json
import hashlib
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from full_experiment_offline import summarize
from pi5_gallery_receiver import Store
from run_pi5_selective_live import check_motion_audit, robot_manifest, runtimes
from dpgr_tb4.config import Settings


def test_full_experiment_profile_is_two_group_mobile_camera_network():
    import yaml
    root = Path(__file__).resolve().parents[1]
    study = yaml.safe_load((root / 'config/full_experiment.yaml').read_text())
    assert study['duration_s'] == 300
    assert study['observer_video_fps'] == 10
    assert study['virtual_coverage_range_m'] == 10
    arena = yaml.safe_load((root / 'config/arena.yaml').read_text())
    assert arena['max_linear_speed_mps'] == .1
    assert {rid: pose[:2] for rid, pose in arena['initial_pose'].items()} == {
        'R1': [-6.0, 7.0], 'R2': [-4.5, 8.0], 'R3': [-4.5, 6.0],
        'R4': [-4.5, 3.0], 'R5': [-2.5, 4.0]}
    for n in range(1, 6):
        profile = yaml.safe_load((root / f'config/nav2_full_experiment_r{n}.yaml').read_text())
        assert profile['controller_server']['ros__parameters']['FollowPath']['vx_max'] == .1
        assert profile['velocity_smoother']['ros__parameters']['max_velocity'][0] == .1
    robots = {r['robot_id']: r for r in yaml.safe_load(
        robot_manifest(full_experiment=True))['robots']}
    runtime = yaml.safe_load(runtimes(900, full_experiment=True)['R2'])
    assert {rid: r['initial_go_id'] for rid, r in robots.items()
            if r['initial_role'] == 'CLIENT'} == {'R3': 'R1', 'R4': 'R1', 'R5': 'R2'}
    assert {rid for rid, r in robots.items() if r['initial_role'] == 'GO'} == {'R1', 'R2'}
    assert all(robots[rid]['nav2_action'] and robots[rid]['pose_topic']
               for rid in robots)
    assert runtime['features']['mobility'] and runtime['features']['move']
    assert runtime['features']['relay'] and runtime['job']['enabled']
    assert runtime['features']['role_change']
    assert runtime['startup_gate'] == {'enabled': True, 'mode': 'local_initial_group',
                                       'stable_s': 1, 'max_wait_s': 300}
    assert runtime['radio']['virtual_coverage'] == {
        'range_m': 10, 'rejoin_m': 9.5,
        'position_max_age_s': 5, 'exit_samples': 1}
    assert runtime['radio']['tx_power_dbm'] is None
    assert runtime['radio']['initial_join_invitation_required'] is True
    assert runtime['radio']['cross_run_no_pbc'] is False
    assert runtime['job']['payload_mode'] == 'camera'
    assert runtime['live']['observer_photo_enabled']


def test_production_settings_accept_the_full_experiment_startup_mode(tmp_path):
    root = Path(__file__).resolve().parents[1]
    robots = tmp_path / 'robots.yaml'
    robots.write_text(robot_manifest(full_experiment=True))
    for robot_id, runtime_text in runtimes(300, full_experiment=True).items():
        runtime = tmp_path / f'{robot_id}.yaml'
        runtime.write_text(runtime_text)
        settings = Settings.read(robot_id, 'preflight-test', robots,
                                 root / 'config/arena.yaml', runtime)
        assert settings.runtime['startup_gate']['mode'] == 'local_initial_group'


def test_observer_media_is_logged_but_not_counted_as_main_delivery(tmp_path):
    store = Store(tmp_path / 'media/photos')
    store.add(b'\xff\xd8image\xff\xd9', 100, 'photo', 'R5', 'jpg', 'R5-100.jpg',
              'run-1', 'group-2')
    store.add(b'\xff\xd8video\xff\xd9', 200, 'video-frame', 'R5', 'jpg', '',
              'run-1', 'group-2')
    media = [json.loads(x) for x in (tmp_path / 'media/media-events.jsonl').read_text().splitlines()]
    rows = {'R1': [{'event': 'JOB_RELEASED', 'job_id': 'j1', 'robot_id': 'R1',
                    'destination': 'R5', 'utc_ns': 1000, 'capture_utc_ns': 900}],
            'R5': [{'event': 'IMAGE_RX_VERIFIED', 'job_id': 'j1', 'robot_id': 'R5',
                    'utc_ns': 2000}]}
    summary = summarize(rows, media, 'run-1')
    assert summary['main']['released'] == 1
    assert summary['main']['received_at_destination'] == 1
    assert summary['observer']['photo_pi5_receipts'] == 1
    assert summary['observer']['video_pi5_frames'] == 1
    assert {row['media_class'] for row in media} == {'observer_photo', 'observer_video'}


def test_observer_requires_matching_run_go_and_group(tmp_path):
    from dpgr_tb4.live import LiveCameraControl
    agent = Mock()
    agent.settings.robot_id = 'R2'
    agent.settings.run_id = 'run-1'
    agent.membership.get.return_value = Mock(role='GO', group_id='group-2')
    token = tmp_path / 'token'
    token.write_text('a-long-test-token-value')
    control = LiveCameraControl(agent, {'token_file': str(token)})
    control.group_id = 'group-2'
    reply = Mock(status=200)
    reply.read.return_value = json.dumps({'run_id': 'run-1', 'go_id': 'R2',
                                          'group_id': 'group-2'}).encode()
    with patch('dpgr_tb4.live.http.client.HTTPConnection') as connection:
        connection.return_value.getresponse.return_value = reply
        assert control.observer_present()
        reply.read.return_value = json.dumps({'run_id': 'run-1', 'go_id': 'R1',
                                              'group_id': 'group-2'}).encode()
        assert not control.observer_present()


def test_photo_goodput_ends_when_pi5_receives_full_photo():
    rows = {'R3': [
        {'event': 'OBS_PHOTO_TX_START', 'source': 'R3', 'capture_ns': 17,
         'utc_ns': 1_000_000_000, 'robot_id': 'R3'},
        {'event': 'OBS_PHOTO_DELIVERED', 'source': 'R3', 'capture_ns': 17,
         'utc_ns': 1_200_000_000, 'robot_id': 'R3', 'bytes': 100_000,
         'transfer_duration_ns': 200_000_000}]}
    media = [{'media_type': 'photo', 'source': 'R3', 'capture_ns': 17,
              'received_ns': 2_000_000_000, 'bytes': 100_000}]
    result = summarize(rows, media, 'run-1')['observer']
    assert result['photo_end_to_end_goodput_mbps_median'] == .8
    assert result['photo_source_hop_goodput_mbps_median'] == 4


def test_full_run_rejects_old_nav2_speed_profile(tmp_path):
    root = Path(__file__).resolve().parents[1]
    report = {'map_image_sha256': hashlib.sha256(
        (root / 'maps/map_r1.pgm').read_bytes()).hexdigest(),
              'robots': {f'R{n}': {'passed': True} for n in range(1, 6)}}
    path = tmp_path / 'motion-audit.json'
    path.write_text(json.dumps(report))
    with pytest.raises(RuntimeError, match='profile/speed not audited'):
        check_motion_audit(path, require_full_speed=True)
    for n in range(1, 6):
        profile = root / f'config/nav2_full_experiment_r{n}.yaml'
        report['robots'][f'R{n}'].update(
            nav2_profile_sha256=hashlib.sha256(profile.read_bytes()).hexdigest(),
            nav2_speed_mps=.1)
    path.write_text(json.dumps(report))
    check_motion_audit(path, require_full_speed=True)
