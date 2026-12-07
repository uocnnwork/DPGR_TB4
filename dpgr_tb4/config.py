"""Validated immutable run inputs; no robot IDs are embedded in the policy."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

import yaml


ID_RE = re.compile(r'[A-Za-z0-9_-]{1,48}\Z')


def load_yaml(path):
    path = Path(path).expanduser().resolve()
    data = yaml.safe_load(path.read_text())
    if not isinstance(data, dict) or data.get('schema_version') != 1:
        raise ValueError(f'unsupported configuration: {path}')
    return data, hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class Settings:
    robot_id: str
    run_id: str
    robot: dict
    robots: tuple
    arena: dict
    runtime: dict
    config_hashes: dict
    software: dict

    @classmethod
    def read(cls, robot_id, run_id, robots_path, arena_path, runtime_path):
        if not ID_RE.fullmatch(robot_id) or not ID_RE.fullmatch(run_id):
            raise ValueError('robot_id/run_id must be simple identifiers')
        robots, rh = load_yaml(robots_path)
        arena, ah = load_yaml(arena_path)
        runtime, th = load_yaml(runtime_path)
        gate = runtime.get('startup_gate', {})
        if gate.get('enabled'):
            if gate.get('mode', 'full_network') not in ('full_network', 'local_wfd', 'local_initial_group'):
                raise ValueError('startup_gate.mode must be full_network, local_wfd or local_initial_group')
            if (not runtime.get('radio', {}).get('auto_form_initial_group') or
                    not runtime.get('transport', {}).get('enabled') or
                    any(type(gate.get(key)) not in (int, float) or gate[key] <= 0
                        for key in ('stable_s', 'max_wait_s')) or
                    gate['max_wait_s'] <= gate['stable_s']):
                raise ValueError('startup_gate requires WFD, transport and valid wait limits')
        entries = robots.get('robots') or []
        if gate.get('enabled') and gate.get('observer_go_id') and not any(
                row.get('robot_id') == gate['observer_go_id'] and
                row.get('initial_role') == 'GO' for row in entries):
            raise ValueError('startup_gate.observer_go_id must be an initial GO')
        unique_ids = {r.get('robot_id') for r in entries}
        pair_smoke = (runtime.get('pair_smoke') is True and
                      unique_ids == {'R1', 'R2'} and len(entries) == 2)
        if not pair_smoke and (len(entries) != 5 or len(unique_ids) != 5):
            raise ValueError('five unique robots required outside R1-R2 pair smoke')
        robot = next((r for r in entries if r.get('robot_id') == robot_id), None)
        if robot is None:
            raise ValueError('robot_id absent from manifest')
        if runtime.get('transport', {}).get('enabled') and not all(
            runtime['transport'].get(k) for k in ('bind_interface', 'bind_address')):
            raise ValueError('transport requires verified WFD interface and address')
        if (runtime.get('transport', {}).get('enabled') and
            'auto' in (runtime['transport']['bind_interface'],
                       runtime['transport']['bind_address']) and
            not runtime.get('radio', {}).get('enabled')):
            raise ValueError('automatic WFD binding requires radio event adapter')
        if runtime.get('radio', {}).get('enabled') and not runtime['radio'].get('p2p_device'):
            raise ValueError('radio requires verified P2P device')
        tx_power_dbm = runtime.get('radio', {}).get('tx_power_dbm')
        if tx_power_dbm is not None and (type(tx_power_dbm) not in (int, float) or
                                         not 1 <= tx_power_dbm <= 30):
            raise ValueError('radio.tx_power_dbm must be in 1..30 dBm')
        if tx_power_dbm is not None and runtime.get('radio', {}).get('mode') != 'private':
            raise ValueError('radio.tx_power_dbm requires exclusive private radio mode')
        radio = runtime.get('radio', {})
        coverage = radio.get('virtual_coverage')
        if coverage is not None:
            if (not isinstance(coverage, dict) or
                    any(type(coverage.get(key)) not in (int, float)
                        for key in ('range_m', 'rejoin_m',
                                    'position_max_age_s')) or
                    not 0 < coverage['rejoin_m'] < coverage['range_m'] or
                    coverage['position_max_age_s'] <= 0 or
                    type(coverage.get('exit_samples')) is not int or
                    not 1 <= coverage['exit_samples'] <= 5 or
                    not robot.get('pose_topic') or
                    not arena.get('frame_id') or
                    not runtime.get('transport', {}).get('enabled') or
                    not radio.get('auto_form_initial_group') or
                    radio.get('mode') != 'private'):
                raise ValueError('virtual coverage needs valid geometry, pose and private WFD')
        if type(radio.get('invitation_rejoin_enabled', False)) is not bool:
            raise ValueError('radio.invitation_rejoin_enabled must be boolean')
        if (radio.get('invitation_rejoin_enabled') and
                radio.get('mode') != 'private'):
            raise ValueError('persistent invitation requires private WFD ownership')
        if type(radio.get('cross_run_profile_enabled', False)) is not bool:
            raise ValueError('radio.cross_run_profile_enabled must be boolean')
        if (radio.get('cross_run_profile_enabled') and
                (radio.get('mode') != 'private' or
                 not radio.get('invitation_rejoin_enabled'))):
            raise ValueError('cross-run profile requires private invitation mode')
        if type(radio.get('cross_run_no_pbc', False)) is not bool:
            raise ValueError('radio.cross_run_no_pbc must be boolean')
        if (radio.get('cross_run_no_pbc', False) and
                not radio.get('cross_run_profile_enabled', False)):
            raise ValueError('cross_run_no_pbc requires cross-run profile')
        link_min = radio.get('link_min_rssi_dbm')
        if link_min is not None and (type(link_min) not in (int, float) or
                                     not -95 <= link_min <= -20):
            raise ValueError('radio.link_min_rssi_dbm must be in -95..-20 dBm')
        for field, minimum, maximum in (('link_rssi_period_s', 1, 30),
                                        ('link_retry_cooldown_s', 5, 300)):
            value = radio.get(field)
            if value is not None and (type(value) not in (int, float) or
                                      not minimum <= value <= maximum):
                raise ValueError(f'radio.{field} outside supported range')
        if runtime.get('radio', {}).get('auto_form_initial_group'):
            if not runtime['radio'].get('enabled'):
                raise ValueError('initial WFD formation requires radio adapter')
            go_ids = {r.get('robot_id') for r in entries if r.get('initial_role') == 'GO'}
            for r in entries:
                if r.get('initial_role') == 'CLIENT' and r.get('initial_go_id') not in go_ids:
                    raise ValueError('client initial_go_id must identify an initial GO')
        payload_mode = runtime.get('job', {}).get('payload_mode', 'camera')
        if payload_mode not in ('camera', 'synthetic'):
            raise ValueError('job.payload_mode must be camera or synthetic')
        if payload_mode == 'synthetic':
            payload_bytes = runtime['job'].get('synthetic_payload_bytes', 65536)
            if (type(payload_bytes) is not int or payload_bytes < 1 or
                    payload_bytes > runtime['job']['max_image_bytes']):
                raise ValueError('job.synthetic_payload_bytes outside spool limit')
        if runtime.get('job', {}).get('enabled') and payload_mode == 'camera' and (not robot.get('camera_topic') or
            robot.get('camera_type') not in ('sensor_msgs/msg/Image',
                                             'sensor_msgs/msg/CompressedImage')):
            raise ValueError('image jobs require a measured camera topic/type')
        if runtime.get('features', {}).get('move') and not runtime['radio'].get('enabled'):
            raise ValueError('MOVE requires WFD control')
        if runtime.get('features', {}).get('role_change'):
            if not (runtime['features'].get('move') and
                    robot.get('pose_topic') and arena.get('frame_id') and
                    runtime['features'].get('relay') and coverage and
                    radio.get('mode') == 'private'):
                raise ValueError('coverage role changes require MOVE, pose, SD positions and private WFD')
            cp = runtime.get('coverage_policy')
            if (not isinstance(cp, dict) or
                    any(type(cp.get(key)) not in (int, float) or cp[key] <= 0
                        for key in ('margin_m', 'max_age_s', 'horizon_s',
                                    'minimum_gain_m', 'stable_s', 'dwell_s')) or
                    type(cp.get('max_group_robots')) is not int or
                    not 2 <= cp['max_group_robots'] <= len(entries) or
                    cp['margin_m'] >= coverage['range_m']):
                raise ValueError('coverage policy bounds invalid')
        live = runtime.get('live', {})
        if live.get('enabled'):
            if not (runtime.get('transport', {}).get('enabled') and
                    runtime.get('radio', {}).get('enabled')):
                raise ValueError('live camera control requires WFD transport and radio')
            if not live.get('token_file') or not 0 < live.get('fps', 0) <= 10:
                raise ValueError('live camera token and 0..10 fps are required')
        if runtime.get('features', {}).get('relay'):
            if not (runtime['features'].get('move') and
                    runtime.get('transport', {}).get('enabled') and
                    runtime.get('radio', {}).get('enabled')):
                raise ValueError('relay requires MOVE, WFD radio and transport')
            rc = runtime.get('relay', {})
            if any(type(rc.get(k)) not in (int, float) or rc[k] <= 0
                   for k in ('radio_range_m', 'safety_margin_m',
                             'min_time_budget_s', 'position_max_age_s')):
                raise ValueError('relay geometry/timing configuration invalid')
            if rc.get('trial_force_case4') and runtime.get('trial', {}).get(
                    'mode') != 'relay_smoke':
                raise ValueError('forced case 4 is permitted only in relay smoke')
        if runtime.get('features', {}).get('mobility') and not arena.get('polygon_m'):
            raise ValueError('mobility requires a measured arena')
        if runtime.get('features', {}).get('mobility'):
            minimum = arena.get('waypoint_min_step_m')
            maximum = arena.get('waypoint_max_step_m')
            if any(type(value) not in (int, float) for value in (minimum, maximum)) or not (
                    0 < minimum <= maximum):
                raise ValueError('mobility requires valid waypoint step bounds')
        map_hashes = {}
        if arena.get('map_yaml'):
            map_name = Path(arena['map_yaml'])
            candidates = ([map_name] if map_name.is_absolute() else [
                Path(arena_path).expanduser().resolve().parent.parent / map_name,
                Path.home() / 'DPGR_TB4' / map_name,
                Path(__file__).resolve().parents[1] / map_name,
            ])
            map_yaml = next((path for path in candidates if path.is_file()), None)
            if map_yaml is None:
                raise FileNotFoundError(f'selected arena map unavailable: {map_name}')
            # Arena receives an absolute path even when this module is imported
            # from a ROS install tree rather than the source checkout.
            arena['map_yaml'] = str(map_yaml.resolve())
            map_spec = yaml.safe_load(map_yaml.read_text())
            map_image = map_yaml.parent / map_spec['image']
            map_hashes = {
                'map_yaml': hashlib.sha256(map_yaml.read_bytes()).hexdigest(),
                'map_image': hashlib.sha256(map_image.read_bytes()).hexdigest(),
            }
        elif runtime.get('features', {}).get('mobility'):
            raise ValueError('mobility requires a selected occupancy map')
        if (type(runtime.get('run_duration_s')) not in (int, float) or
                (runtime['run_duration_s'] <= 0 and not
                 (runtime['run_duration_s'] == 0 and
                  runtime.get('live', {}).get('pilot_photo_enabled')))):
            raise ValueError('run_duration_s must be positive except manual-stop pilot')
        if (runtime.get('job', {}).get('enabled') and
                (type(runtime['job'].get('mean_interval_s')) not in (int, float) or
                 runtime['job']['mean_interval_s'] <= 0 or
                 type(runtime['job'].get('deadline_s')) not in (int, float) or
                 runtime['job']['deadline_s'] <= 0)):
            raise ValueError('job interval and deadline must be positive')
        return cls(robot_id, run_id, robot, tuple(entries), arena, runtime,
                   {'robots': rh, 'arena': ah, 'runtime': th, **map_hashes},
                   robots.get('software', {}))

    def manifest(self):
        return {'run_id': self.run_id, 'robot_id': self.robot_id,
                'config_sha256': self.config_hashes,
                'feature_flags': self.runtime.get('features', {}),
                'robot_identity': {'hostname': self.robot.get('hostname'),
                                   'serial': self.robot.get('serial')},
                'software': self.software,
                'code_revision': self.code_revision(),
                'code_sha256': self.code_hash()}

    @staticmethod
    def code_revision():
        # The operator must replace "unknown" in the run manifest if Git is absent.
        from subprocess import run
        p = run(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).resolve().parents[1],
                text=True, capture_output=True, check=False)
        return p.stdout.strip() if p.returncode == 0 else 'unknown'

    @staticmethod
    def code_hash():
        package = Path(__file__).resolve().parent
        digest = hashlib.sha256()
        for path in sorted(package.glob('*.py')):
            digest.update(path.name.encode() + b'\0')
            digest.update(path.read_bytes())
        return digest.hexdigest()


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
