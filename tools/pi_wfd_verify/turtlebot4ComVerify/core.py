"""Configuration and durable evidence for the two-Pi Wi-Fi Direct pilot."""
import datetime
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time

import yaml


def load(path):
    data = yaml.safe_load(Path(path).read_text())
    if not isinstance(data, dict):
        raise ValueError('YAML must contain a mapping')
    required = {'run_id', 'node_id', 'role', 'interface', 'frequency_mhz', 'subnet'}
    missing = required - data.keys()
    if missing:
        raise ValueError('Missing: ' + ', '.join(sorted(missing)))
    allowed = required | {'p2p_device', 'start_delay_s', 'runtime_s', 'restore_grace_s', 'port',
                          'output_root', 'start_at_utc', 'join_timeout_s', 'acceptance',
                          'handoff_after_s', 'peer_id', 'handoff_find_mode', 'metadata',
                          'rejoin_after_s', 'persistent_invite_delay_s', 'study',
                          'traffic', 'measurement', 'strategy', 'continuous', 'p4',
                          'tx_power_dbm'}
    unknown = data.keys() - allowed
    if unknown:
        raise ValueError('Unknown settings: ' + ', '.join(sorted(unknown)))
    for key in ('run_id', 'node_id', 'interface'):
        if not isinstance(data[key], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', data[key]):
            raise ValueError('Invalid ' + key)
    data.setdefault('p2p_device', 'p2p-dev-' + data['interface'])
    if not isinstance(data['p2p_device'], str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,32}', data['p2p_device']):
        raise ValueError('Invalid p2p_device')
    if data['role'] not in ('go', 'client'):
        raise ValueError('role must be go or client')
    data.setdefault('acceptance', 'two_pi')
    if data['acceptance'] not in ('two_pi', 'go_only', 'rotate_once', 'metadata_go_go',
                                  'persistent_rejoin', 'f2_sequence', 'continuous_random',
                                  'p4_pilot'):
        raise ValueError('Invalid acceptance mode')
    if data['acceptance'] in ('go_only', 'metadata_go_go') and data['role'] != 'go':
        raise ValueError(data['acceptance'] + ' acceptance requires role go')
    if data['acceptance'] in ('two_pi', 'rotate_once', 'metadata_go_go', 'persistent_rejoin',
                              'f2_sequence', 'continuous_random', 'p4_pilot'):
        if (not isinstance(data.get('peer_id'), str) or
                not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', data['peer_id']) or
                data['peer_id'] == data['node_id']):
            raise ValueError(data['acceptance'] + ' requires a distinct peer_id')
    if not isinstance(data['frequency_mhz'], int) or isinstance(data['frequency_mhz'], bool):
        raise ValueError('frequency_mhz must be an integer')
    if not 2400 <= data['frequency_mhz'] <= 6000:
        raise ValueError('frequency_mhz outside Wi-Fi bands')
    if 'tx_power_dbm' in data:
        power = data['tx_power_dbm']
        if type(power) not in (int, float) or not math.isfinite(power) or not 1 <= power <= 30:
            raise ValueError('tx_power_dbm must be finite dBm in 1..30')
    data.setdefault('handoff_find_mode', 'default')
    if data['handoff_find_mode'] not in ('default', 'social'):
        raise ValueError('handoff_find_mode must be default or social')
    if (data['handoff_find_mode'] == 'social' and
            data['frequency_mhz'] not in (2412, 2437, 2462)):
        raise ValueError('social discovery requires a social-channel GO frequency')
    net = ipaddress.ip_network(data['subnet'], strict=True)
    if net.version != 4 or net.prefixlen != 24 or not net.is_private:
        raise ValueError('subnet must be a private IPv4 /24')
    data['subnet'] = str(net)
    defaults = {'start_delay_s': 30, 'runtime_s': 90, 'restore_grace_s': 15,
                'join_timeout_s': 50, 'handoff_after_s': 10,
                'rejoin_after_s': 65, 'persistent_invite_delay_s': 2,
                'port': 47770, 'output_root': 'runs'}
    for key, value in defaults.items():
        data.setdefault(key, value)
    for key in ('start_delay_s', 'runtime_s', 'restore_grace_s',
                'join_timeout_s', 'handoff_after_s', 'rejoin_after_s'):
        value = data[key]
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 < value <= 3600:
            raise ValueError(key + ' must be positive seconds <= 3600')
    if data['start_delay_s'] < 10 or data['runtime_s'] < 30 or data['restore_grace_s'] < 10:
        raise ValueError('Need start_delay_s >= 10, runtime_s >= 30, restore_grace_s >= 10')
    if data['acceptance'] == 'rotate_once' and data['runtime_s'] < 2 * data['join_timeout_s'] + data['handoff_after_s'] + 20:
        raise ValueError('rotate_once runtime_s must allow two joins, handoff and post-switch probes')
    if data['acceptance'] == 'persistent_rejoin':
        delay = data['persistent_invite_delay_s']
        if (not isinstance(delay, (int, float)) or isinstance(delay, bool) or
                not 0 <= delay <= 30 or delay >= data['join_timeout_s'] - 10):
            raise ValueError('persistent_invite_delay_s must be 0..30 s and leave 10 s before join timeout')
        if data['rejoin_after_s'] < data['join_timeout_s'] + 10:
            raise ValueError('rejoin_after_s must allow initial join and UDP probes')
        if data['runtime_s'] < data['rejoin_after_s'] + data['join_timeout_s'] + 20:
            raise ValueError('persistent_rejoin runtime_s must allow reconnection and UDP probes')
    if not isinstance(data['port'], int) or not 1024 <= data['port'] <= 65535:
        raise ValueError('port must be 1024..65535')
    if 'start_at_utc' in data:
        if not isinstance(data['start_at_utc'], str):
            raise ValueError('start_at_utc must be a quoted ISO-8601 string')
        dt = datetime.datetime.fromisoformat(data['start_at_utc'].replace('Z', '+00:00'))
        if dt.tzinfo is None:
            raise ValueError('start_at_utc requires timezone')
        data['start_at_utc'] = dt.astimezone(datetime.timezone.utc).isoformat()
    if data['acceptance'] == 'metadata_go_go':
        _metadata_settings(data)
    elif 'metadata' in data:
        raise ValueError('metadata settings require metadata_go_go acceptance')
    if data['acceptance'] in ('f2_sequence', 'p4_pilot'):
        from .f2_strategy import validate_strategy
        data['strategy'] = validate_strategy(data.get('strategy'), data)
    elif 'strategy' in data:
        raise ValueError('strategy settings require f2_sequence acceptance')
    if data['acceptance'] == 'continuous_random':
        _continuous_settings(data)
    elif 'continuous' in data:
        raise ValueError('continuous settings require continuous_random acceptance')
    if data['acceptance'] == 'p4_pilot':
        _p4_settings(data)
    elif 'p4' in data:
        raise ValueError('p4 settings require p4_pilot acceptance')
    _study_settings(data)
    _traffic_settings(data)
    _measurement_settings(data)
    return data


def _p4_settings(data):
    settings = data.get('p4')
    required = {'protocol_file', 'proposal_ms', 'quiesce_ms', 'cutover_ms',
                'invite_ms', 'finish_ms'}
    if not isinstance(settings, dict) or set(settings) != required:
        raise ValueError('p4_pilot requires complete timing/protocol settings')
    if not isinstance(settings['protocol_file'], str) or not settings['protocol_file']:
        raise ValueError('p4.protocol_file required')
    values = [settings[k] for k in ('proposal_ms', 'quiesce_ms', 'cutover_ms',
                                    'invite_ms', 'finish_ms')]
    if any(type(v) is not int for v in values) or not 0 < values[0] < values[1] < values[2] < values[3] < values[4]:
        raise ValueError('p4 times must be strictly increasing integer milliseconds')
    if values[4] + 5000 > data['runtime_s'] * 1000:
        raise ValueError('p4 finish must leave runtime cleanup guard')
    if data['strategy']['attempts'] != 2 or data['strategy']['credentials'] != 'persistent_reuse':
        raise ValueError('p4 pilot requires two-attempt persistent profile strategy')


def _continuous_settings(data):
    if ((data['node_id'], data['peer_id'], data['role']) not in
            (('pi-go', 'pi-client', 'go'),
             ('pi-client', 'pi-go', 'client'))):
        raise ValueError('continuous_random currently requires pi-go/uoc02 and pi-client/uoc03')
    settings = data.get('continuous')
    required = {'seed', 'cycles', 'period_s', 'first_cutover_s', 'addressing'}
    if (not isinstance(settings, dict) or not required <= set(settings) or
            set(settings) - required - {'invitation_guard_s', 'same_go_route'}):
        raise ValueError('continuous requires seed, cycles, period_s, first_cutover_s, addressing')
    if type(settings['seed']) is not int or not 0 <= settings['seed'] <= 2**31-1:
        raise ValueError('continuous.seed must be a nonnegative integer')
    if type(settings['cycles']) is not int or not 1 <= settings['cycles'] <= 30:
        raise ValueError('continuous.cycles must be 1..30')
    for key in ('period_s', 'first_cutover_s'):
        value = settings[key]
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError('continuous.' + key + ' must be finite seconds')
    if settings['period_s'] < data['join_timeout_s'] + 20 or settings['period_s'] > 600:
        raise ValueError('continuous.period_s must allow join timeout plus 20 s, <=600 s')
    if settings['first_cutover_s'] < data['join_timeout_s'] + 20:
        raise ValueError('continuous.first_cutover_s must allow initial association')
    if settings['addressing'] not in ('static', 'dhcp'):
        raise ValueError('continuous.addressing must be static or dhcp')
    guard = settings.get('invitation_guard_s', 2.0)
    if (type(guard) not in (int, float) or not math.isfinite(guard) or
            not 0.5 <= guard <= 4.0):
        raise ValueError('continuous.invitation_guard_s must be 0.5..4.0 seconds')
    if settings.get('same_go_route', 'invitation') not in ('invitation', 'recreate'):
        raise ValueError('continuous.same_go_route must be invitation or recreate')
    end = settings['first_cutover_s'] + (settings['cycles'] - 1) * settings['period_s']
    if data['runtime_s'] < end + data['join_timeout_s'] + 15:
        raise ValueError('continuous runtime_s must cover final reconnection and probe')
    if not data.get('start_at_utc'):
        raise ValueError('continuous_random requires a shared UTC start')


def _measurement_settings(data):
    supplied = data.get('measurement', {})
    keys = {'probe_interval_s', 'stable_probes', 'stable_window_s',
            'supplicant_debug', 'capture_iw_events'}
    if not isinstance(supplied, dict) or supplied.keys() - keys:
        raise ValueError('Invalid/unknown measurement settings')
    interval = supplied.get('probe_interval_s', 1.0)
    stable = supplied.get('stable_probes', 3)
    window = supplied.get('stable_window_s', 5.0)
    if type(interval) not in (int, float) or not math.isfinite(interval) or not .02 <= interval <= 2:
        raise ValueError('measurement.probe_interval_s must be 0.02..2 s')
    if type(stable) is not int or not 2 <= stable <= 20:
        raise ValueError('measurement.stable_probes must be 2..20')
    if (type(window) not in (int, float) or not math.isfinite(window) or
            not .1 <= window <= 30 or window < interval * (stable - 1)):
        raise ValueError('measurement.stable_window_s must contain the probe streak')
    for key in ('supplicant_debug', 'capture_iw_events'):
        if type(supplied.get(key, False)) is not bool:
            raise ValueError('measurement.' + key + ' must be boolean')
    data['measurement'] = {'probe_interval_s': float(interval),
                           'stable_probes': stable, 'stable_window_s': float(window),
                           'supplicant_debug': supplied.get('supplicant_debug', False),
                           'capture_iw_events': supplied.get('capture_iw_events', False)}


def _study_settings(data):
    supplied = data.get('study', {})
    keys = {'cohort', 'condition_id', 'trial', 'distance_m', 'environment',
            'participants', 'execution_order', 'random_seed'}
    if not isinstance(supplied, dict) or supplied.keys() - keys:
        raise ValueError('Invalid/unknown study settings')
    if supplied.get('cohort', 'unlabelled') not in ('calibration', 'evaluation', 'unlabelled'):
        raise ValueError('study.cohort must be calibration, evaluation or unlabelled')
    for key in ('condition_id', 'environment'):
        value = supplied.get(key, 'unspecified')
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', value):
            raise ValueError('Invalid study.' + key)
    trial = supplied.get('trial', 1)
    if type(trial) is not int or not 1 <= trial <= 100000:
        raise ValueError('study.trial must be an integer in 1..100000')
    for key in ('execution_order', 'random_seed'):
        value = supplied.get(key)
        if value is not None and (type(value) is not int or not 0 <= value <= 2**31 - 1):
            raise ValueError('study.' + key + ' must be a nonnegative integer')
    distance = supplied.get('distance_m')
    if distance is not None and (type(distance) not in (int, float) or
                                 not math.isfinite(distance) or not 0 <= distance <= 1000):
        raise ValueError('study.distance_m must be a finite distance in 0..1000')
    participants = supplied.get('participants', [])
    if (not isinstance(participants, list) or len(participants) > 64 or
            len(set(str(item) for item in participants)) != len(participants) or
            any(not isinstance(item, str) or
                not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', item) for item in participants)):
        raise ValueError('study.participants must list unique node IDs')
    if participants and data['node_id'] not in participants:
        raise ValueError('study.participants must include node_id')
    data['study'] = dict(cohort=supplied.get('cohort', 'unlabelled'),
                         condition_id=supplied.get('condition_id', 'unspecified'),
                         trial=trial, distance_m=distance,
                         environment=supplied.get('environment', 'unspecified'),
                         participants=sorted(participants),
                         execution_order=supplied.get('execution_order'),
                         random_seed=supplied.get('random_seed'))


def _traffic_settings(data):
    supplied = data.get('traffic', {})
    if not isinstance(supplied, dict) or supplied.keys() - {'offered_kbps', 'payload_bytes'}:
        raise ValueError('Invalid/unknown traffic settings')
    rate = supplied.get('offered_kbps', 0)
    payload = supplied.get('payload_bytes', 512)
    if type(rate) not in (int, float) or not math.isfinite(rate) or not 0 <= rate <= 256:
        raise ValueError('traffic.offered_kbps must be in 0..256')
    if type(payload) is not int or not 256 <= payload <= 1400:
        raise ValueError('traffic.payload_bytes must be an integer in 256..1400')
    if data['acceptance'] in ('go_only', 'metadata_go_go') and rate:
        raise ValueError('UDP traffic load requires a GO-client acceptance mode')
    data['traffic'] = {'offered_kbps': rate, 'payload_bytes': payload}


def _metadata_settings(data):
    defaults = {'interval_s': 3, 'response_timeout_s': 12, 'find_window_s': 5,
                'find_period_s': 8, 'find_mode': 'social', 'min_exchanges': 3,
                'max_silence_s': 25, 'max_payload_bytes': 768, 'initiate': True,
                'continuous_find': False,
                'state': {'x_m': 0.0, 'y_m': 0.0, 'vx_mps': 0.0, 'vy_mps': 0.0}}
    supplied = data.get('metadata', {})
    if not isinstance(supplied, dict) or supplied.keys() - defaults.keys():
        raise ValueError('Invalid/unknown metadata settings')
    settings = {**defaults, **supplied}
    if type(settings['initiate']) is not bool:
        raise ValueError('metadata.initiate must be boolean')
    if type(settings['continuous_find']) is not bool:
        raise ValueError('metadata.continuous_find must be boolean')
    for key in ('interval_s', 'response_timeout_s', 'find_period_s', 'max_silence_s'):
        value = settings[key]
        if (not isinstance(value, (int, float)) or isinstance(value, bool) or
                not math.isfinite(value) or not 0.5 <= value <= 120):
            raise ValueError('metadata.' + key + ' must be finite seconds in 0.5..120')
    for key, lower, upper in (('find_window_s', 1, 30), ('min_exchanges', 1, 1000),
                              ('max_payload_bytes', 512, 1200)):
        value = settings[key]
        if type(value) is not int or not lower <= value <= upper:
            raise ValueError('Invalid metadata.' + key)
    if settings['find_period_s'] <= settings['find_window_s']:
        raise ValueError('metadata.find_period_s must exceed find_window_s')
    if settings['response_timeout_s'] <= settings['find_period_s']:
        raise ValueError('metadata.response_timeout_s must exceed find_period_s')
    if settings['max_silence_s'] < settings['response_timeout_s']:
        raise ValueError('metadata.max_silence_s must cover response_timeout_s')
    if settings['find_mode'] not in ('default', 'social'):
        raise ValueError('Invalid metadata.find_mode')
    if settings['find_mode'] == 'social' and data['frequency_mhz'] not in (2412, 2437, 2462):
        raise ValueError('metadata social discovery requires a social-channel GO frequency')
    state = settings['state']
    if not isinstance(state, dict) or set(state) != set(defaults['state']):
        raise ValueError('metadata.state must contain x_m, y_m, vx_mps, vy_mps')
    if any(not isinstance(v, (int, float)) or isinstance(v, bool) or
           not math.isfinite(v) or abs(v) > 1e6 for v in state.values()):
        raise ValueError('metadata.state must contain finite numbers within +/-1e6')
    if data['runtime_s'] <= data['join_timeout_s'] + settings['response_timeout_s']:
        raise ValueError('metadata runtime_s must allow GO setup and a response window')
    data['metadata'] = settings
    # Validate the configured payload budget before a radio-changing launch.
    from .metadata import encode_tlv
    sample = {'v': 1, 'run': data['run_id'], 'src': data['node_id'], 'dst': data['peer_id'],
              'boot': '0' * 16, 'kind': 'response', 'seq': 999999, 'nonce': '0' * 16,
              'role': 'go', 'group': {'go': '02:00:00:00:00:00', 'epoch': '0' * 16,
                                     'frequency_mhz': data['frequency_mhz']},
              'state_source': 'configured_test_values', 'state': state}
    encode_tlv(sample, 255, True, settings['max_payload_bytes'])


def atomic(path, value):
    path = Path(path)
    temp = path.with_suffix(path.suffix + '.tmp')
    with temp.open('w') as stream:
        os.fchmod(stream.fileno(), 0o600)
        owner = path.parent.stat()
        os.fchown(stream.fileno(), owner.st_uid, owner.st_gid)
        json.dump(value, stream, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)


def run(args, timeout=15, check=True):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=timeout)
    output = result.stdout.strip()
    if check and result.returncode:
        raise RuntimeError(f'{args[0]} {args[1] if len(args)>1 else ""} failed '
                           f'(exit={result.returncode}): {output[:500]}')
    return output


class Log:
    def __init__(self, folder, node_id):
        self.folder = Path(folder)
        self.node_id = node_id
        self.observer = None

    def event(self, event, **data):
        row = {'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
               'mono_ns': time.monotonic_ns(), 'run_id': self.folder.parent.name,
               'node_id': self.node_id, 'event': event, **data}
        line = json.dumps(row, separators=(',', ':'), ensure_ascii=False)
        fd = os.open(self.folder / 'session.log', os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            owner = self.folder.stat()
            os.fchown(fd, owner.st_uid, owner.st_gid)
            os.write(fd, (line + '\n').encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        if self.observer is not None:
            self.observer(row)
