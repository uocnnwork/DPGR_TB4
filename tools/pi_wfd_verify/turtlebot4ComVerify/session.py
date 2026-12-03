"""Exclusive radio pilot with an independently scheduled systemd restore."""
import datetime
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time

from .control import Control, discovered_peer, normalize_event, peer_is_group_owner, safe_event
from .core import Log, atomic, run
from .debug_capture import iw_hint, strip_supplicant_timestamp, supplicant_hint
from .evidence import snapshot
from .latency_trace import PhaseTrace
from .network import Network


def _root():
    if os.geteuid() != 0:
        raise RuntimeError('Run launch/restore with sudo')


def _lock(interface):
    path = '/run/lock/tcv-' + interface + '.lock'
    fd = open(path, 'w')
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def _reservation(interface):
    return Path('/run/lock/tcv-' + interface + '.session')


def _ifindex(interface):
    try:
        return socket.if_nametoindex(interface)
    except OSError:
        return None


def _token(run_id):
    return hashlib.sha256(run_id.encode()).hexdigest()[:8]


def _unit_running(state):
    return state in ('active', 'activating', 'deactivating', 'reloading')


def _frequency_allowed(frequency):
    info = run(['iw', 'list'])
    row = re.search(r'^\s*\*\s*' + str(frequency) + r'(?:\.0)? MHz[^\n]*', info, re.M)
    return bool(row and not any(x in row.group().lower() for x in ('disabled', 'no ir')))


def _preflight(config):
    executables = ['nmcli', 'iw', 'ip', 'systemctl', 'systemd-run', 'wpa_supplicant']
    static = ((config['acceptance'] in ('f2_sequence', 'p4_pilot') and
               config['strategy']['addressing'] == 'static') or
              (config['acceptance'] == 'continuous_random' and
               config['continuous']['addressing'] == 'static'))
    if config['acceptance'] != 'metadata_go_go' and not static:
        executables += ['dnsmasq', 'udhcpc']
    for executable in executables:
        if not shutil.which(executable):
            raise RuntimeError('Missing executable: ' + executable)
    interface = config['interface']
    if _ifindex(interface) is None:
        raise RuntimeError('Interface absent: ' + interface)
    modes = run(['iw', 'list'])
    if '* P2P-GO' not in modes or '* P2P-client' not in modes:
        raise RuntimeError('Driver does not advertise both P2P roles')
    if not _frequency_allowed(config['frequency_mhz']):
        raise RuntimeError('Requested frequency is not enabled by iw list')
    if re.search(r'\btype P2P-(GO|client)\b', run(['iw', 'dev'])):
        raise RuntimeError('Existing P2P group detected; inspect its owner first')
    if run(['systemctl', 'is-active', 'NetworkManager.service'], check=False) != 'active':
        raise RuntimeError('This restore backend requires active NetworkManager')
    if run(['systemctl', 'is-active', 'wpa_supplicant@' + interface + '.service'], check=False) == 'active':
        raise RuntimeError('Per-interface supplicant service is active; unsupported handoff')
    if run(['systemctl', 'is-active', 'iwd.service'], check=False) == 'active':
        raise RuntimeError('iwd owns Wi-Fi; unsupported handoff')
    original_uuid = run(['nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', interface])
    if not re.fullmatch(r'[0-9a-fA-F-]{36}', original_uuid):
        raise RuntimeError('No active NetworkManager Wi-Fi profile to restore')
    if run(['nmcli', '-g', 'GENERAL.NM-MANAGED', 'device', 'show', config['p2p_device']],
           check=False) != 'yes':
        raise RuntimeError('P2P device is absent or not managed by NetworkManager')
    routes = json.loads(run(['ip', '-j', '-4', 'route', 'show', 'table', 'all']))
    experiment_net = ipaddress.ip_network(config['subnet'])
    for route in routes:
        destination = route.get('dst', 'default')
        if destination != 'default' and experiment_net.overlaps(ipaddress.ip_network(destination, strict=False)):
            raise RuntimeError('Experiment subnet overlaps route: ' + destination)
    supplicant_active = run(['systemctl', 'is-active', 'wpa_supplicant.service'], check=False) == 'active'
    if not supplicant_active:
        raise RuntimeError('Shared wpa_supplicant.service is not active; ownership is unknown')
    return original_uuid, supplicant_active


def launch(config, allow_disconnect=False, config_path=None):
    _root()
    if not allow_disconnect:
        raise RuntimeError('Add --allow-wifi-disconnect to acknowledge that SSH over wlan0 will drop until the systemd restore timer returns Wi-Fi')
    interface = config['interface']
    with _lock(interface):
        reservation = _reservation(interface)
        if reservation.exists():
            raise RuntimeError('Previous session reserved: ' + reservation.read_text())
        folder = (Path(config['output_root']).expanduser().resolve() /
                  config['run_id'] / config['node_id'])
        if folder.exists():
            raise RuntimeError('Result folder exists; choose a new run_id: ' + str(folder))
        original_uuid, supplicant_active = _preflight(config)
        delay = config['start_delay_s']
        if config.get('start_at_utc'):
            start = datetime.datetime.fromisoformat(config['start_at_utc'])
            delay = start.timestamp() - time.time()
            if not 10 <= delay <= 86400:
                raise RuntimeError('start_at_utc must be 10 s to 24 h in the future')
        config = dict(config, start_delay_s=delay, output_root=str(Path(config['output_root']).resolve()))
        folder.mkdir(parents=True, mode=0o700)
        os.chown(folder, int(os.environ.get('SUDO_UID', '0')), int(os.environ.get('SUDO_GID', '0')))
        suffix = _token(config['run_id'] + config['node_id'])
        unit = 'tcv-' + suffix
        original_power = None
        if 'tx_power_dbm' in config:
            power_info = run(['iw', 'dev', interface, 'info'])
            power_match = re.search(r'(?m)^\s*txpower\s+([0-9.]+)\s+dBm\s*$', power_info)
            if not power_match:
                raise RuntimeError('Cannot read original TX power')
            original_power = float(power_match.group(1))
        manifest = {'config': config, 'original_uuid': original_uuid,
                    'supplicant_service_active': supplicant_active,
                    'original_tx_power_dbm': original_power,
                    'worker_unit': unit + '-worker', 'restore_unit': unit + '-restore',
                    'start_mono': time.monotonic() + delay,
                    'deadline_mono': time.monotonic() + delay + config['runtime_s'],
                    'group': None, 'group_ifindex': None}
        atomic(folder / 'manifest.json', manifest)
        atomic(folder / 'evidence.json', snapshot(config, config_path))
        log = Log(folder, config['node_id'])
        log.event('PREFLIGHT', interface=interface, original_uuid=original_uuid,
                  frequency_mhz=config['frequency_mhz'])
        root = str(Path(__file__).resolve().parents[1])
        env_path = root + (':' + os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else '')
        base = ['systemd-run', '--quiet', '--collect', '--property=Type=exec',
                '--setenv=PYTHONPATH=' + env_path,
                '--setenv=PATH=' + os.environ.get('PATH', '/usr/sbin:/usr/bin:/sbin:/bin')]
        entry = [sys.executable, '-m', 'turtlebot4ComVerify.cli']
        restore_after = delay + config['runtime_s'] + config['restore_grace_s']
        try:
            run(base + ['--unit=' + manifest['restore_unit'],
                        '--on-active=' + str(restore_after) + 's',
                        '--property=TimeoutStartSec=240s',
                        '--timer-property=AccuracySec=1s',
                        *entry, 'restore', str(folder)], timeout=15)
            reservation.write_text(str(folder))
            log.event('RESTORE_ARMED', after_s=restore_after,
                      unit=manifest['restore_unit'] + '.timer')
            run(base + ['--unit=' + manifest['worker_unit'],
                        '--property=KillMode=control-group',
                        '--property=TimeoutStopSec=5',
                        '--property=StandardOutput=append:' + str(folder / 'worker-console.log'),
                        '--property=StandardError=append:' + str(folder / 'worker-console.log'),
                        *entry, 'worker', str(folder)], timeout=15)
        except Exception:
            if reservation.exists():
                restore(folder)
            raise
    print('Scheduled: ' + str(folder))
    print(f'Radio handoff after {delay:.1f}s; restore watchdog after {restore_after:.1f}s.')


def _capture(process, log, radio_events, debug=False):
    for line in process.stdout:
        raw, daemon_timestamp = strip_supplicant_timestamp(line.rstrip())
        normalized = normalize_event(raw)
        event_name = normalized.split()[0] if normalized else ''
        selected_event = (event_name in {
            'P2P-DEVICE-FOUND', 'P2P-GROUP-STARTED', 'P2P-GROUP-REMOVED',
            'P2P-GROUP-FORMATION-FAILURE', 'P2P-INVITATION-RESULT',
            'P2P-INVITATION-RECEIVED', 'P2P-FIND-STOPPED',
            'AP-STA-CONNECTED', 'AP-STA-DISCONNECTED',
            'WPS-SUCCESS', 'WPS-FAIL', 'WPS-STARTED',
            'CTRL-EVENT-EAP-STARTED', 'CTRL-EVENT-CONNECTED',
            'CTRL-EVENT-DISCONNECTED', 'CTRL-EVENT-ASSOC'} or
            event_name.startswith(('P2P-GO-NEG-', 'P2P-PROV-DISC-')))
        # Debug mode can contain key material in arbitrary lines. Only known
        # event lines and categorical hints may enter the persistent log.
        if not debug or selected_event:
            log.event('SUPPLICANT_OUTPUT', text=safe_event(raw)[:900])
        elif hint := supplicant_hint(raw):
            log.event('SUPPLICANT_DEBUG_HINT', category=hint,
                      daemon_timestamp=daemon_timestamp)
        raw = normalized
        if raw.startswith(('P2P-DEVICE-FOUND ', 'P2P-GROUP-STARTED ',
                           'P2P-GROUP-REMOVED ', 'P2P-GROUP-FORMATION-FAILURE ',
                           'P2P-INVITATION-RESULT ', 'P2P-INVITATION-RECEIVED ',
                           'AP-STA-CONNECTED ', 'P2P-SERV-DISC-REQ ',
                           'P2P-SERV-DISC-RESP ', 'P2P-FIND-STOPPED',
                           'WPS-SUCCESS', 'WPS-FAIL', 'WPS-STARTED',
                           'CTRL-EVENT-EAP-STARTED', 'CTRL-EVENT-CONNECTED',
                           'CTRL-EVENT-DISCONNECTED', 'CTRL-EVENT-ASSOC',
                           'AP-STA-DISCONNECTED', 'P2P-GO-NEG-',
                           'P2P-PROV-DISC-')):
            radio_events.put(raw)


def _capture_iw(process, log):
    for line in process.stdout:
        category = iw_hint(line)
        if category:
            log.event('IW_EVENT', category=category)
    log.event('IW_CAPTURE_EXITED', exit_code=process.poll())


def _drain_radio_events(radio_events):
    result = []
    while True:
        try:
            result.append(radio_events.get_nowait())
        except queue.Empty:
            return result


def _event_identity(raw):
    parts = raw.split()
    name = parts[0] if parts else ''
    if name in ('P2P-GROUP-STARTED', 'P2P-GROUP-REMOVED') and len(parts) > 1:
        return name, parts[1]
    if name == 'P2P-DEVICE-FOUND':
        peer = discovered_peer(raw)
        if peer:
            return name, peer[0]
    return name, raw


def _persistent_network_id(list_networks):
    """Return the sole in-memory P2P persistent profile; never log credentials."""
    ids = []
    for row in list_networks.splitlines()[1:]:
        columns = row.split('\t')
        if len(columns) >= 4 and '[P2P-PERSISTENT]' in columns[3]:
            ids.append(columns[0])
    if len(ids) != 1 or not ids[0].isdigit():
        raise RuntimeError('Expected exactly one P2P persistent profile; found ' + str(len(ids)))
    return ids[0]


def _role_profile_inventory(command, control_dir, p2p_device):
    """Count in-memory profiles on both control sockets without logging secrets.

    A profile's presence does not establish that it works after a role swap.
    """
    result = {}
    for label, control in (('parent', command), ('p2p_device', None)):
        if label == 'p2p_device':
            control = Control(control_dir, p2p_device)
        try:
            rows = control.request('LIST_NETWORKS').splitlines()[1:]
            columns = [row.split('\t') for row in rows if row.strip()]
            result[label] = {'total': len(columns),
                             'persistent': sum(len(row) >= 4 and
                                               '[P2P-PERSISTENT]' in row[3]
                                               for row in columns)}
        finally:
            if label == 'p2p_device':
                control.close()
    return result


def _persistent_profile(control_dir, interface, p2p_device, command,
                        require_p2p_device=False):
    """Look for the profile on the P2P-device before the parent interface.

    wpa_supplicant stores a client's P2P credentials on its P2P-device.
    LIST_NETWORKS on wlan0 can therefore be empty even when the group event
    says [PERSISTENT]. Do not expose SSIDs or credentials in diagnostics.
    """
    p2p = Control(control_dir, p2p_device)
    try:
        p2p_listing = p2p.request('LIST_NETWORKS')
    finally:
        p2p.close()
    try:
        return p2p_device, _persistent_network_id(p2p_listing)
    except RuntimeError as exc:
        if require_p2p_device:
            raise RuntimeError('Persistent profile absent on P2P-device; '
                               'refusing to remove the working group') from exc
    try:
        return interface, _persistent_network_id(command.request('LIST_NETWORKS'))
    except RuntimeError as exc:
        raise RuntimeError('No P2P persistent profile on P2P-device or parent interface') from exc


def _scheduled_remote_removal(raw, role, persistent_mode, rejoin_started, now,
                              start_mono, rejoin_after_s):
    """Accept the old GO closing the group near the agreed rejoin time."""
    return (persistent_mode and not rejoin_started and role == 'client' and
            'reason=GO_ENDING_SESSION' in raw and
            now >= start_mono + rejoin_after_s - 2)


def _wait_control(directory, interface, process, deadline):
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError('Private wpa_supplicant exited; inspect SUPPLICANT_OUTPUT')
        control = None
        try:
            control = Control(directory, interface)
            if control.request('PING') == 'PONG':
                return control
        except (OSError, TimeoutError, RuntimeError):
            pass
        if control:
            control.close()
        time.sleep(0.2)
    raise RuntimeError('Private wpa_supplicant control not ready')


def worker(folder):
    _root()
    folder = Path(folder)
    manifest = json.loads((folder / 'manifest.json').read_text())
    config = manifest['config']
    log = Log(folder, config['node_id'])
    log.observer = PhaseTrace(folder, config['run_id'], config['node_id'], config['role'])
    stopping = False

    def signal_stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, signal_stop)
    signal.signal(signal.SIGINT, signal_stop)
    while time.monotonic() < manifest['start_mono'] and not stopping:
        time.sleep(0.1)
    if stopping:
        return False
    phase = 'handoff'
    private = iw_process = None
    command = monitor = group_control = group_monitor = p2p_command = p2p_monitor = None
    network = Network(config, folder, log)
    group = None
    group_role = None
    group_started_mono = None
    peer_connected_mono = None
    joined = False
    current_role = config['role']
    switched = False
    pre_stats = None
    pre_passed = False
    switch_start_mono = None
    last_pre_delivery_mono = None
    post_ip_logged = False
    post_data_logged = False
    post_verified_logged = False
    promote_nonce = None
    promote_last_sent = 0
    promote_attempts = 0
    promote_first_sent = None
    promotion_received = False
    old_group_name = None
    ignore_old_remove_until = 0
    last_find = 0
    join_requested = 0
    last_radio_check = 0
    last_group_control_retry = 0
    group_control_unresponsive_since = None
    radio_events = queue.SimpleQueue()
    recent_events = {}
    persistent_mode = config['acceptance'] == 'persistent_rejoin'
    rejoin_started = False
    old_delivery = None
    rejoin_start_mono = None
    rejoin_group_mono = None
    initial_passed = False
    invitation_sent = False
    rejoin_peer_found = False
    peer_device_address = None
    persistent_id = None
    persistent_control_interface = None
    persistent_event = False
    rejoin_result = {}

    def switch_role():
        nonlocal command, group_control, group_monitor, network, group, group_role, current_role
        nonlocal switched, pre_stats, pre_passed, switch_start_mono, phase
        nonlocal last_find, join_requested, formation_deadline, post_ip_logged
        nonlocal old_group_name, ignore_old_remove_until
        nonlocal last_pre_delivery_mono
        nonlocal last_group_control_retry, group_control_unresponsive_since
        if switched or not group or not network.interface:
            raise RuntimeError('Role switch requested without an active old group')
        phase = 'role_switch'
        pre_passed = joined and network.passed()
        pre_stats = {'role': current_role, 'sent': network.sent,
                     'received': network.received, 'acks': network.acks,
                     'ip': network.address, 'group': group}
        last_pre_delivery_mono = network.last_delivery or None
        switch_start_mono = time.monotonic()
        old_group, old_role = group, current_role
        new_role = 'client' if old_role == 'go' else 'go'
        log.event('ROLE_SWITCH_START', old_role=old_role, new_role=new_role,
                  old_group=old_group, pre_passed=pre_passed)
        try:
            log.event('ROLE_PROFILE_INVENTORY', stage='before_switch',
                      profiles=_role_profile_inventory(command, control_dir,
                                                       config['p2p_device']))
        except (OSError, TimeoutError, RuntimeError) as exc:
            log.event('ROLE_PROFILE_INVENTORY_UNAVAILABLE', stage='before_switch',
                      error=str(exc))
        network.stop()
        if group_control:
            group_control.close()
            group_control = None
        if group_monitor:
            group_monitor.close()
            group_monitor = None
        if _ifindex(old_group) is not None:
            try:
                log.event('GROUP_REMOVE_REQUESTED', interface=old_group,
                          control_interface=config['interface'])
                command.request('P2P_GROUP_REMOVE ' + old_group, timeout=3)
            except TimeoutError:
                log.event('GROUP_REMOVE_PENDING', interface=old_group)
                command.close()
                command = _wait_control(control_dir, config['interface'],
                                        private, time.monotonic() + 5)
            except RuntimeError as exc:
                # The other Pi may already be removing the same group. The
                # interface-disappearance check below is authoritative.
                log.event('GROUP_REMOVE_REJECTED_PENDING', interface=old_group,
                          error=str(exc))
        remove_deadline = time.monotonic() + 8
        while _ifindex(old_group) is not None and time.monotonic() < remove_deadline:
            time.sleep(0.1)
        if _ifindex(old_group) is not None:
            raise RuntimeError('Old P2P group remained after role-switch request')
        # Drain notifications from the removed group before another group can reuse its name.
        for raw in monitor.events() + _drain_radio_events(radio_events):
            if raw.startswith('P2P-DEVICE-FOUND '):
                radio_events.put(raw)
            else:
                log.event('OLD_GROUP_EVENT', detail=safe_event(raw)[:400])
        old_group_name = old_group
        ignore_old_remove_until = time.monotonic() + 3
        recent_events.clear()
        group = group_role = None
        manifest['group'] = manifest['group_ifindex'] = None
        atomic(folder / 'manifest.json', manifest)
        try:
            log.event('ROLE_PROFILE_INVENTORY', stage='after_old_group_remove',
                      profiles=_role_profile_inventory(command, control_dir,
                                                       config['p2p_device']))
        except (OSError, TimeoutError, RuntimeError) as exc:
            log.event('ROLE_PROFILE_INVENTORY_UNAVAILABLE',
                      stage='after_old_group_remove', error=str(exc))
        current_role = new_role
        network = Network(dict(config, role=new_role), folder, log)
        last_group_control_retry = 0
        group_control_unresponsive_since = None
        switched = True
        post_ip_logged = False
        last_find = join_requested = 0
        formation_deadline = min(manifest['deadline_mono'] - 10,
                                 time.monotonic() + config['join_timeout_s'])
        if new_role == 'go':
            try:
                log.event('GROUP_CREATE_REQUESTED', control_interface=config['interface'])
                command.request('P2P_GROUP_ADD freq=' + str(config['frequency_mhz']), timeout=3)
                log.event('NEW_GO_CREATE_ACCEPTED', requested_frequency_mhz=config['frequency_mhz'])
            except TimeoutError:
                log.event('NEW_GO_CREATE_PENDING', requested_frequency_mhz=config['frequency_mhz'])
                command.close()
                command = _wait_control(control_dir, config['interface'],
                                        private, time.monotonic() + 5)
        else:
            # The former client keeps its original device_name; this exact name
            # identifies it as the intended new GO during rediscovery.
            find_mode = config['handoff_find_mode']
            find_command = ('P2P_FIND type=social' if find_mode == 'social'
                            else 'P2P_FIND')
            try:
                log.event('DISCOVERY_REQUESTED', control_interface=config['interface'])
                command.request(find_command, timeout=3)
            except TimeoutError:
                log.event('NEW_GO_DISCOVERY_PENDING', mode=find_mode)
                command.close()
                command = _wait_control(control_dir, config['interface'],
                                        private, time.monotonic() + 5)
            last_find = time.monotonic()
            log.event('NEW_GO_DISCOVERY_START', mode=find_mode)
        log.event('ROLE_SWITCH_COMMANDS_SENT', new_role=current_role)
    try:
        log.event('EXPERIMENT_START', role=config['role'])
        run(['nmcli', 'device', 'set', config['p2p_device'], 'managed', 'no'], timeout=10)
        log.event('P2P_DEVICE_UNMANAGED', interface=config['p2p_device'])
        run(['nmcli', 'device', 'set', config['interface'], 'managed', 'no'], timeout=10)
        log.event('WLAN_UNMANAGED', interface=config['interface'])
        if run(['nmcli', '-g', 'GENERAL.NM-MANAGED', 'device', 'show', config['interface']]) != 'no':
            raise RuntimeError('NetworkManager did not release wlan0')
        run(['systemctl', 'stop', 'wpa_supplicant.service'], timeout=20)
        log.event('SHARED_SUPPLICANT_STOPPED')
        if _unit_running(run(['systemctl', 'is-active', 'wpa_supplicant.service'], check=False)):
            raise RuntimeError('Shared supplicant still running after handoff')
        if 'tx_power_dbm' in config:
            target = float(config['tx_power_dbm'])
            run(['iw', 'phy', 'phy0', 'set', 'txpower', 'fixed', str(round(target * 100))], timeout=5)
            info = run(['iw', 'dev', config['interface'], 'info'], timeout=5)
            match = re.search(r'(?m)^\s*txpower\s+([0-9.]+)\s+dBm\s*$', info)
            observed = float(match.group(1)) if match else None
            log.event('TX_POWER_APPLIED', requested_dbm=target, observed_dbm=observed)
            if observed is None or abs(observed - target) > 0.11:
                raise RuntimeError('Reduced TX power not confirmed after radio handoff')
        # AF_UNIX socket paths have a short limit; keep the ctrl directory in /run.
        control_dir = Path('/run') / ('tcv-' + _token(config['run_id'] + config['node_id']))
        control_dir.mkdir(mode=0o700)
        manifest['control_dir'] = str(control_dir)
        atomic(folder / 'manifest.json', manifest)
        private_config = folder / 'wpa.conf'
        name = 'TCV-' + _token(config['run_id']) + '-' + config['role']
        if config['acceptance'] in ('f2_sequence', 'continuous_random', 'p4_pilot'):
            name = 'TCV-' + _token(config['run_id']) + '-' + _token(config['node_id'])
        if config['acceptance'] == 'metadata_go_go':
            from .metadata import device_name
            name = device_name(config['run_id'], config['node_id'])
        private_config.write_text('ctrl_interface=' + str(control_dir) + '\n'
                                  'update_config=0\n'
                                  'device_name=' + name + '\n'
                                  'device_type=1-0050F204-1\n'
                                  'p2p_group_idle=0\n')
        private_config.chmod(0o600)
        debug = config.get('measurement', {}).get('supplicant_debug', False)
        supplicant_args = ['wpa_supplicant', '-i', config['interface'], '-D', 'nl80211',
                           '-c', str(private_config)]
        if debug:
            supplicant_args += ['-t', '-d']
        private = subprocess.Popen(supplicant_args, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)
        threading.Thread(target=_capture, args=(private, log, radio_events, debug),
                         daemon=True).start()
        phase = 'supplicant_attach'
        command = _wait_control(control_dir, config['interface'], private, time.monotonic() + 15)
        monitor = Control(control_dir, config['interface'], monitor=True)
        log.event('PRIVATE_SUPPLICANT_READY', pid=private.pid)
        if config.get('measurement', {}).get('capture_iw_events', False):
            iw_process = subprocess.Popen(['iw', 'event', '-t'], stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, text=True)
            threading.Thread(target=_capture_iw, args=(iw_process, log), daemon=True).start()
            log.event('IW_CAPTURE_STARTED')
        if config['acceptance'] == 'metadata_go_go':
            from .metadata import run_pilot
            phase = 'metadata_go_go'
            return run_pilot(config, folder, manifest, log, private, control_dir,
                             monitor, radio_events, lambda: stopping)
        if config['acceptance'] == 'f2_sequence':
            from .f2_runner import run_f2
            phase = 'f2_sequence'
            p2p_command = _wait_control(control_dir, config['p2p_device'],
                                        private, time.monotonic() + 10)
            p2p_monitor = Control(control_dir, config['p2p_device'], monitor=True)
            return run_f2(config, folder, manifest, log, command, monitor, p2p_command,
                          p2p_monitor, radio_events, private, lambda: stopping)
        if config['acceptance'] == 'p4_pilot':
            from protocol_p4.pilot import run_p4_pilot
            phase = 'p4_pilot'
            p2p_command = _wait_control(control_dir, config['p2p_device'],
                                        private, time.monotonic() + 10)
            p2p_monitor = Control(control_dir, config['p2p_device'], monitor=True)
            return run_p4_pilot(config, folder, manifest, log, command, monitor,
                                p2p_command, p2p_monitor, radio_events, private,
                                lambda: stopping)
        if config['acceptance'] == 'continuous_random':
            from .continuous_runner import run_continuous
            phase = 'continuous_random'
            p2p_command = _wait_control(control_dir, config['p2p_device'],
                                        private, time.monotonic() + 10)
            p2p_monitor = Control(control_dir, config['p2p_device'], monitor=True)
            return run_continuous(config, folder, manifest, log, command, monitor,
                                  p2p_command, p2p_monitor, radio_events, private,
                                  lambda: stopping)
        phase = 'group_formation'
        _p2p_ready = _wait_control(control_dir, config['p2p_device'],
                                   private, time.monotonic() + 10)
        _p2p_ready.close()
        p2p_monitor = Control(control_dir, config['p2p_device'], monitor=True)
        log.event('P2P_MONITOR_READY', interface=config['p2p_device'])
        if persistent_mode:
            p2p_command = _wait_control(control_dir, config['p2p_device'],
                                        private, time.monotonic() + 10)
            log.event('PERSISTENT_CONTROL_READY', interface=config['p2p_device'],
                      event_interface=config['p2p_device'])
            command.request('SET persistent_reconnect 1')
            p2p_command.request('SET persistent_reconnect 1')
            log.event('PERSISTENT_RECONNECT_ENABLED',
                      interfaces=[config['interface'], config['p2p_device']])
        if config['role'] == 'go':
            group_command = p2p_command if persistent_mode else command
            log.event('GROUP_CREATE_REQUESTED',
                      control_interface=(config['p2p_device'] if persistent_mode
                                         else config['interface']))
            group_command.request('P2P_GROUP_ADD ' + ('persistent ' if persistent_mode else '') +
                                  'freq=' + str(config['frequency_mhz']))
            log.event('GROUP_CREATE_ACCEPTED', requested_frequency_mhz=config['frequency_mhz'],
                      control_interface=(config['p2p_device'] if persistent_mode
                                         else config['interface']))
        deadline = manifest['deadline_mono']
        formation_deadline = min(deadline - 10, time.monotonic() + config['join_timeout_s'])
        while time.monotonic() < deadline and not stopping:
            if private.poll() is not None:
                raise RuntimeError('Private wpa_supplicant exited')
            now = time.monotonic()
            expected_remote_remove = False
            observed = ([(raw, 'parent_monitor') for raw in monitor.events()] +
                        [(raw, 'p2p_device_monitor') for raw in
                         (p2p_monitor.events() if p2p_monitor else [])] +
                        [(raw, 'group_monitor') for raw in
                         (group_monitor.events() if group_monitor else [])] +
                        [(raw, 'stdout_capture') for raw in _drain_radio_events(radio_events)])
            for raw, event_source in observed:
                    log.event('RADIO_OBSERVED', source=event_source,
                              detail=safe_event(raw)[:900])
                    name = raw.split()[0] if raw else ''
                    identity = _event_identity(raw)
                    if recent_events.get(identity, -float('inf')) > now - 2:
                        continue
                    recent_events[identity] = now
                    log.event('RADIO_EVENT', source=event_source, name=name,
                              detail=safe_event(raw)[:700])
                    if name == 'P2P-GROUP-REMOVED' and group and len(raw.split()) > 1 and raw.split()[1] == group:
                        if persistent_mode and rejoin_started and _ifindex(group) is None:
                            log.event('OLD_GROUP_REMOVED', interface=group)
                            continue
                        if _scheduled_remote_removal(
                                raw, current_role, persistent_mode, rejoin_started, now,
                                manifest['start_mono'], config['rejoin_after_s']):
                            expected_remote_remove = True
                            log.event('EXPECTED_GO_GROUP_REMOVAL', interface=group)
                            continue
                        if (switched and group == old_group_name and
                                now < ignore_old_remove_until and _ifindex(group) is not None):
                            log.event('STALE_OLD_GROUP_REMOVED', interface=group)
                            continue
                        raise RuntimeError('P2P group removed before experiment ended')
                    if name == 'AP-STA-CONNECTED' and current_role == 'go' and not switched:
                        peer_connected_mono = now
                        log.event('INITIAL_PEER_ASSOCIATED')
                    if name == 'P2P-GROUP-STARTED':
                        parts = raw.split()
                        if len(parts) < 3:
                            raise RuntimeError('Malformed group-started event')
                        group, group_role = parts[1:3]
                        group_started_mono = now
                        if persistent_mode and rejoin_started:
                            rejoin_group_mono = now
                            persistent_event = '[PERSISTENT]' in raw
                            log.event('REJOIN_GROUP_STARTED', persistent=persistent_event,
                                      elapsed_s=round(now - rejoin_start_mono, 3))
                        if group_role.lower() != current_role:
                            raise RuntimeError('Unexpected negotiated role: ' + group_role)
                        if group == config['interface']:
                            raise RuntimeError('Group on management interface is unsupported')
                        match = re.search(r'\bfreq=(\d+)', raw)
                        actual = int(match.group(1)) if match else None
                        manifest['group'] = group
                        manifest['group_ifindex'] = _ifindex(group)
                        atomic(folder / 'manifest.json', manifest)
                        log.event('GROUP_STARTED', interface=group, role=group_role,
                                  frequency_mhz=actual, ifindex=manifest['group_ifindex'])
                    if persistent_mode and name == 'P2P-INVITATION-RESULT':
                        log.event('INVITATION_RESULT', detail=safe_event(raw)[:300])
                        if rejoin_started and 'status=0' not in raw:
                            raise RuntimeError('Persistent invitation rejected: ' + safe_event(raw)[:200])
                    if (persistent_mode and rejoin_started and current_role == 'go' and
                            name == 'P2P-INVITATION-RECEIVED' and 'unknown-network' in raw):
                        raise RuntimeError('Persistent invitation rejected by GO: unknown-network')
                    if (persistent_mode and rejoin_started and current_role == 'client'
                            and name == 'P2P-DEVICE-FOUND'):
                        peer = discovered_peer(raw)
                        if peer and peer[0] == peer_device_address:
                            rejoin_peer_found = True
                            log.event('REJOIN_PEER_FOUND', peer=peer_device_address)
                    if name == 'P2P-GROUP-FORMATION-FAILURE' and current_role == 'client':
                        last_find = 0
                        log.event('JOIN_FORMATION_FAILED', detail=safe_event(raw)[:400])
                    if current_role == 'client' and name == 'P2P-DEVICE-FOUND' and not group and not (persistent_mode and rejoin_started):
                        peer = discovered_peer(raw)
                        expected_suffix = 'client' if switched else 'go'
                        expected_name = 'TCV-' + _token(config['run_id']) + '-' + expected_suffix
                        if (not peer or peer[1] != expected_name or
                                not peer_is_group_owner(raw) or now - join_requested <= 10):
                            continue
                        address = peer[0]
                        if persistent_mode and not rejoin_started:
                            peer_device_address = address
                        join_requested = now
                        try:
                            connect = 'P2P_CONNECT ' + address + ' pbc '
                            if persistent_mode:
                                connect += 'persistent '
                            connect += 'join'
                            if persistent_mode:
                                connect += ' freq=' + str(config['frequency_mhz'])
                            log.event('JOIN_REQUESTED', peer=address,
                                      control_interface=config['interface'])
                            command.request(connect, timeout=3)
                            log.event('JOIN_REQUEST_ACCEPTED', peer=address)
                        except TimeoutError as exc:
                            # The control reply can time out while the radio operation is
                            # still proceeding. Keep listening for group/formation events;
                            # a new P2P_FIND here may interrupt the pending join.
                            log.event('JOIN_REQUEST_PENDING', peer=address, error=str(exc))
                            command.close()
                            command = _wait_control(control_dir, config['interface'],
                                                    private, time.monotonic() + 3)
                        except RuntimeError as exc:
                            log.event('JOIN_REQUEST_FAILED', peer=address, error=str(exc))
                            last_find = 0
            if (persistent_mode and not rejoin_started and
                    (now >= manifest['start_mono'] + config['rejoin_after_s'] or
                     expected_remote_remove)):
                if not network.passed():
                    raise RuntimeError('Initial UDP was not healthy at scheduled rejoin')
                phase = 'persistent_rejoin'
                initial_passed = True
                old_delivery = network.last_delivery
                persistent_control_interface, persistent_id = _persistent_profile(
                    control_dir, config['interface'], config['p2p_device'], command,
                    require_p2p_device=True)
                log.event('PERSISTENT_PROFILE_READY', network_id=persistent_id,
                          control_interface=persistent_control_interface)
                rejoin_start_mono = time.monotonic()
                old_group = group
                log.event('PERSISTENT_REJOIN_START', group=old_group)
                network.stop()
                if group_control:
                    group_control.close()
                    group_control = None
                if group_monitor:
                    group_monitor.close()
                    group_monitor = None
                try:
                    if _ifindex(old_group) is not None:
                        log.event('GROUP_REMOVE_REQUESTED', interface=old_group,
                                  control_interface=config['interface'])
                        command.request('P2P_GROUP_REMOVE ' + old_group, timeout=3)
                except TimeoutError:
                    command.close()
                    command = _wait_control(control_dir, config['interface'],
                                            private, time.monotonic() + 5)
                except RuntimeError as exc:
                    # The peer may have already ended the shared group. Treat
                    # the command reply as inconclusive and check the live
                    # interface below before deciding whether removal failed.
                    log.event('GROUP_REMOVE_REJECTED_PENDING', interface=old_group,
                              error=str(exc))
                until = time.monotonic() + 8
                while _ifindex(old_group) is not None and time.monotonic() < until:
                    time.sleep(.1)
                if _ifindex(old_group) is not None:
                    raise RuntimeError('Old P2P group did not disappear')
                for raw in (monitor.events() + (p2p_monitor.events() if p2p_monitor else []) +
                            _drain_radio_events(radio_events)):
                    log.event('OLD_GROUP_EVENT', detail=safe_event(raw)[:300])
                recent_events.clear()
                group = group_role = None
                manifest['group'] = manifest['group_ifindex'] = None
                atomic(folder / 'manifest.json', manifest)
                network = Network(config, folder, log)
                rejoin_started = True
                formation_deadline = min(deadline - 10, time.monotonic() + config['join_timeout_s'])
                last_find = join_requested = 0
                if current_role == 'go':
                    p2p_command.request('P2P_LISTEN')
                    log.event('INVITATION_LISTEN_START', control_interface=config['p2p_device'])
                else:
                    if not peer_device_address:
                        raise RuntimeError('Initial GO device address was not learned')
                    log.event('DISCOVERY_REQUESTED', control_interface=config['p2p_device'])
                    p2p_command.request(
                        'P2P_FIND freq=' + str(config['frequency_mhz']) + ' delay=500'
                        if config['frequency_mhz'] >= 5000 else 'P2P_FIND type=social')
                    last_find = time.monotonic()
                    log.event('INVITATION_DISCOVERY_START', peer=peer_device_address,
                              control_interface=config['p2p_device'])
            if group and not group_control and now - last_group_control_retry >= 2:
                last_group_control_retry = now
                if _ifindex(group) is None:
                    raise RuntimeError('Group interface disappeared before control was ready')
                trial = None
                try:
                    trial = Control(control_dir, group)
                    if trial.request('PING') == 'PONG':
                        fresh_monitor = Control(control_dir, group, monitor=True)
                        if group_monitor:
                            group_monitor.close()
                        group_monitor = fresh_monitor
                        group_control = trial
                        log.event('GROUP_CONTROL_READY', interface=group)
                        if group_control_unresponsive_since is not None:
                            log.event('GROUP_CONTROL_RECOVERED', interface=group,
                                      after_s=round(time.monotonic() - group_control_unresponsive_since, 3))
                            group_control_unresponsive_since = None
                except (OSError, TimeoutError, RuntimeError) as exc:
                    if trial and trial is not group_control:
                        trial.close()
                    log.event('GROUP_CONTROL_RETRY', error=str(exc))
                if group_control and not network.interface:
                    if current_role == 'go' and not (persistent_mode and rejoin_started):
                        group_control.request('WPS_PBC')
                        log.event('WPS_PBC_ARMED')
                    network.start(group)
                    log.event('RADIO_READY', interface=group, role=group_role)
            if (current_role == 'client' and not group and not last_find
                    and now - join_requested > 10):
                log.event('DISCOVERY_REQUESTED', control_interface=config['interface'])
                command.request(
                    'P2P_FIND freq=' + str(config['frequency_mhz']) + ' delay=500'
                    if persistent_mode and config['frequency_mhz'] >= 5000
                    else 'P2P_FIND')
                last_find = now
                log.event('DISCOVERY_START')
            if network.interface:
                network.tick()
                joined = joined or network.passed()
                if persistent_mode and rejoin_started and network.first_delivery and not rejoin_result:
                    rejoin_result = {
                        'rejoin_group_s': (round(rejoin_group_mono - rejoin_start_mono, 3)
                                           if rejoin_group_mono else None),
                        'rejoin_data_s': round(network.first_delivery - rejoin_start_mono, 3),
                        'blackout_s': (round(network.first_delivery - old_delivery, 3)
                                       if old_delivery else None),
                        'post_group_to_data_s': (round(network.first_delivery - rejoin_group_mono, 3)
                                                 if rejoin_group_mono else None),
                    }
                    log.event('PERSISTENT_DATA_RESUMED', **rejoin_result)
                if config['acceptance'] == 'rotate_once':
                    for message, source in network.pop_control():
                        if (not switched and current_role == 'client'
                                and message['kind'] == 'promote'
                                and message.get('sender') == config['peer_id']):
                            promotion_received = True
                            log.event('PROMOTE_RECEIVED', nonce=message['nonce'], source=source)
                            for attempt in range(3):
                                try:
                                    network.send_control('promote_ack', message['nonce'],
                                                         config['peer_id'], network.gateway)
                                    log.event('PROMOTE_ACK_SENT', nonce=message['nonce'],
                                              attempt=attempt + 1)
                                except OSError as exc:
                                    if attempt == 0:
                                        raise
                                    log.event('PROMOTE_ACK_BURST_STOPPED', error=str(exc))
                                    break
                            time.sleep(0.1)
                            switch_role()
                            break
                        if (not switched and current_role == 'go'
                                and message['kind'] == 'promote_ack'
                                and message.get('sender') == config['peer_id']
                                and message['nonce'] == promote_nonce):
                            log.event('PROMOTE_ACK_RECEIVED', nonce=promote_nonce,
                                      source=source)
                            switch_role()
                            break
                    if not switched and current_role == 'go':
                        if peer_connected_mono is None and network.first_delivery is not None:
                            peer_connected_mono = network.first_delivery
                        ready = (peer_connected_mono is not None and
                                 now - peer_connected_mono >= config['handoff_after_s'] and
                                 network.passed() and network.peer_address)
                        if ready and promote_nonce is None:
                            promote_nonce = os.urandom(8).hex()
                            log.event('PROMOTION_DUE', seconds_after_association=config['handoff_after_s'],
                                      peer=network.peer_address)
                        if promote_nonce and now - promote_last_sent >= 1 and promote_attempts < 5:
                            network.send_control('promote', promote_nonce,
                                                 config['peer_id'], network.peer_address)
                            promote_last_sent = time.monotonic()
                            promote_first_sent = promote_first_sent or promote_last_sent
                            promote_attempts += 1
                            log.event('PROMOTE_SENT', nonce=promote_nonce,
                                      attempt=promote_attempts, peer=network.peer_address)
                        if promote_first_sent and now - promote_first_sent >= 8:
                            raise RuntimeError('Promotion ACK not received; old GO retained')
                    if switched and network.sock and not post_ip_logged:
                        post_ip_logged = True
                        log.event('POST_SWITCH_IP_READY', role=current_role,
                                  address=network.address)
                    if switched and network.first_delivery is not None and not post_data_logged:
                        post_data_logged = True
                        log.event('POST_SWITCH_DATA_RESUMED', role=current_role,
                                  gap_s=round(network.first_delivery - switch_start_mono, 3),
                                  blackout_s=(round(network.first_delivery - last_pre_delivery_mono, 3)
                                              if last_pre_delivery_mono else None))
                    if switched and network.passed() and not post_verified_logged:
                        post_verified_logged = True
                        try:
                            log.event('ROLE_PROFILE_INVENTORY', stage='after_new_group_data',
                                      profiles=_role_profile_inventory(command, control_dir,
                                                                       config['p2p_device']))
                        except (OSError, TimeoutError, RuntimeError) as exc:
                            log.event('ROLE_PROFILE_INVENTORY_UNAVAILABLE',
                                      stage='after_new_group_data', error=str(exc))
                        log.event('ROLE_SWITCH_COMPLETE', final_role=current_role,
                                  post_sent=network.sent, post_received=network.received,
                                  post_acks=network.acks)
            if (persistent_mode and rejoin_started and current_role == 'client' and
                    not invitation_sent):
                # Give the GO time to enter listen mode after the shared scheduled cutover.
                if time.monotonic() - rejoin_start_mono >= config['persistent_invite_delay_s']:
                    # The GO address was learned during the successful initial join.  On
                    # 5 GHz, P2P_FIND may not emit another DEVICE-FOUND for an already
                    # cached peer; do not make that duplicate event a precondition for
                    # attempting the persistent invitation.
                    if not rejoin_peer_found:
                        log.event('REJOIN_CACHED_PEER_USED', peer=peer_device_address)
                    invite = ('P2P_INVITE persistent=' + persistent_id + ' peer=' +
                              peer_device_address + ' freq=' + str(config['frequency_mhz']))
                    try:
                        log.event('PERSISTENT_INVITATION_REQUESTED', peer=peer_device_address,
                                  control_interface=persistent_control_interface,
                                  elapsed_since_rejoin_s=round(time.monotonic() - rejoin_start_mono, 3),
                                  configured_delay_s=config['persistent_invite_delay_s'])
                        if persistent_control_interface == config['p2p_device']:
                            invite_control = Control(control_dir, config['p2p_device'])
                            try:
                                invite_control.request(invite, timeout=3)
                            finally:
                                invite_control.close()
                        else:
                            command.request(invite, timeout=3)
                        log.event('PERSISTENT_INVITATION_ACCEPTED', peer=peer_device_address)
                    except TimeoutError:
                        log.event('PERSISTENT_INVITATION_PENDING', peer=peer_device_address)
                        if persistent_control_interface == config['interface']:
                            command.close()
                            command = _wait_control(control_dir, config['interface'],
                                                    private, time.monotonic() + 5)
                    invitation_sent = True
            if now - last_radio_check >= 2:
                last_radio_check = now
                managed = run(['nmcli', '-g', 'GENERAL.NM-MANAGED', 'device',
                               'show', config['interface']], check=False)
                if managed != 'no':
                    raise RuntimeError('NetworkManager reclaimed wlan0 during private-radio session')
                if _unit_running(run(['systemctl', 'is-active', 'wpa_supplicant.service'], check=False)):
                    raise RuntimeError('Shared supplicant restarted during private-radio session')
                if group_control:
                    try:
                        if group_control.request('PING', timeout=2) != 'PONG':
                            raise RuntimeError('Unexpected group control PING reply')
                    except (TimeoutError, RuntimeError, OSError) as exc:
                        if group_control_unresponsive_since is None:
                            group_control_unresponsive_since = time.monotonic()
                        log.event('GROUP_CONTROL_PING_RETRY', interface=group,
                                  error=str(exc))
                        group_control.close()
                        group_control = None
                        if group_monitor:
                            group_monitor.close()
                            group_monitor = None
                if group and network.interface:
                    info = run(['iw', 'dev', group, 'info'], timeout=5)
                    if 'type P2P-' + group_role not in info:
                        raise RuntimeError('Group interface role disappeared')
                    if (group_control_unresponsive_since is not None and
                            time.monotonic() - group_control_unresponsive_since > 12):
                        raise RuntimeError('Group control unresponsive for over 12 s')
            if not group and now > formation_deadline:
                raise RuntimeError('Persistent invitation did not form a group before timeout'
                                   if persistent_mode and rejoin_started else
                                   'No P2P group before join timeout')
            if group and not network.interface and now > formation_deadline:
                raise RuntimeError('Group control/IP unavailable before timeout')
            time.sleep(min(0.1, config.get('measurement', {}).get('probe_interval_s', 1.0) / 2))
        go_stable_s = max(0, time.monotonic() - group_started_mono) if group_started_mono else 0
        if config['acceptance'] == 'go_only' and not stopping:
            go_ready = bool(group and group_control and network.sock and network.address == network.gateway)
            if go_ready:
                go_ready = (group_control.request('PING') == 'PONG' and
                            'type P2P-GO' in run(['iw', 'dev', group, 'info'], timeout=5) and
                            network.process.poll() is None)
            status = 'passed' if go_ready else 'failed'
            reason = None if go_ready else 'GO group/control/IP/DHCP not ready at runtime end'
            if go_ready:
                log.event('GO_STABLE', interface=group, ip=network.address,
                          duration_s=round(go_stable_s, 3))
        elif config['acceptance'] == 'rotate_once':
            post_passed = network.passed() if switched else False
            expected_role = 'client' if config['role'] == 'go' else 'go'
            status = ('passed' if switched and pre_passed and post_passed
                      and group and current_role == expected_role and not stopping else 'failed')
            reason = None if status == 'passed' else 'Role switch or post-switch UDP not verified'
        elif persistent_mode:
            status = ('passed' if initial_passed and rejoin_started and persistent_event and
                      rejoin_result and network.passed() and not stopping else 'failed')
            reason = None if status == 'passed' else 'Persistent reinvitation and post-rejoin UDP not verified'
        else:
            status = 'passed' if joined and network.passed() and not stopping else 'failed'
            reason = None if status == 'passed' else 'No recent sequence of three UDP probes acknowledged/delivered'
        atomic(folder / 'summary.json', {'status': status, 'role': config['role'],
                                          'final_role': current_role,
                                          'acceptance': config['acceptance'],
                                          'run_id': config['run_id'], 'group': group,
                                          'go_stable_s': round(go_stable_s, 3),
                                          'ip': network.address, 'sent': network.sent,
                                          'received': network.received, 'acks': network.acks,
                                          'switched': switched, 'pre_stats': pre_stats,
                                          'pre_passed': pre_passed,
                                          'promotion_received': promotion_received,
                                          'promote_attempts': promote_attempts,
                                          'post_passed': network.passed() if switched else False,
                                          'handoff_gap_s': (round(network.first_delivery - switch_start_mono, 3)
                                                            if switched and network.first_delivery else None),
                                          'blackout_s': (round(network.first_delivery - last_pre_delivery_mono, 3)
                                                         if switched and network.first_delivery and last_pre_delivery_mono
                                                         else None),
                                          'persistent_rejoin': (dict(initial_passed=initial_passed,
                                                                      invitation_sent=invitation_sent,
                                                                      persistent_group=persistent_event,
                                                                      **rejoin_result) if persistent_mode else None),
                                          'reason': reason, 'restore_verified': False})
        log.event('EXPERIMENT_END', status=status, reason=reason)
        return status == 'passed'
    except Exception as exc:
        log.event('EXPERIMENT_FAILED', phase=phase, error_type=type(exc).__name__, error=str(exc))
        atomic(folder / 'summary.json', {'status': 'failed', 'role': config['role'],
                                          'final_role': current_role,
                                          'acceptance': config['acceptance'],
                                          'run_id': config['run_id'], 'reason': str(exc),
                                          'switched': switched, 'pre_stats': pre_stats,
                                          'pre_passed': pre_passed,
                                          'promotion_received': promotion_received,
                                          'promote_attempts': promote_attempts,
                                          'restore_verified': False})
        return False
    finally:
        network.stop()
        for control in (group_control, group_monitor, p2p_monitor, monitor, command, p2p_command):
            if control:
                control.close()
        if private and private.poll() is None:
            private.terminate()
            try:
                private.wait(timeout=3)
            except subprocess.TimeoutExpired:
                private.kill()
                private.wait(timeout=3)
        if iw_process and iw_process.poll() is None:
            iw_process.terminate()
            try:
                iw_process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                iw_process.kill()
                iw_process.wait(timeout=3)


def restore(folder):
    _root()
    folder = Path(folder).resolve()
    manifest = json.loads((folder / 'manifest.json').read_text())
    config = manifest['config']
    log = Log(folder, config['node_id'])
    reservation = _reservation(config['interface'])
    lockfile = folder / 'restore.lock'
    with lockfile.open('w') as restore_lock:
        fcntl.flock(restore_lock, fcntl.LOCK_EX)
        if reservation.exists() and reservation.read_text() != str(folder):
            log.event('RESTORE_REFUSED', reason='Another session owns this interface')
            return False
        if (folder / 'restore.done').exists() and not reservation.exists():
            return True
        log.event('RESTORE_BEGIN')
        errors = []
        worker_unit = manifest['worker_unit'] + '.service'
        try:
            run(['systemctl', 'stop', worker_unit], timeout=15, check=False)
        except Exception as exc:
            log.event('WORKER_STOP_RETRY', error=str(exc))
        if _unit_running(run(['systemctl', 'is-active', worker_unit], check=False)):
            try:
                run(['systemctl', 'kill', '--signal=SIGKILL', worker_unit], timeout=5)
                run(['systemctl', 'stop', worker_unit], timeout=10, check=False)
            except Exception as exc:
                errors.append('Could not stop private supplicant worker: ' + str(exc))
        worker_active = _unit_running(run(['systemctl', 'is-active', worker_unit], check=False))
        if worker_active:
            errors.append('Private supplicant worker remains active')
        # The worker and its private supplicant share a KillMode=control-group cgroup.
        manifest = json.loads((folder / 'manifest.json').read_text())
        group = manifest.get('group')
        if group and _ifindex(group) is not None:
            if _ifindex(group) != manifest.get('group_ifindex'):
                errors.append('Group ifindex changed; refusing to delete unknown interface')
            else:
                try:
                    info = run(['iw', 'dev', group, 'info'], timeout=5)
                    if not re.search(r'type P2P-(GO|client)', info):
                        raise RuntimeError('Journaled interface is not P2P')
                    run(['iw', 'dev', group, 'del'], timeout=5)
                    log.event('GROUP_REMOVED', interface=group)
                except Exception as exc:
                    errors.append('Group cleanup: ' + str(exc))
        if run(['systemctl', 'is-active', 'NetworkManager.service'], check=False) != 'active':
            try:
                run(['systemctl', 'start', 'NetworkManager.service'], timeout=20)
            except Exception as exc:
                errors.append('NetworkManager start: ' + str(exc))
        if manifest['supplicant_service_active']:
            try:
                run(['systemctl', 'start', 'wpa_supplicant.service'], timeout=20)
            except Exception as exc:
                errors.append('Shared supplicant start: ' + str(exc))
        try:
            run(['nmcli', 'device', 'set', config['interface'], 'managed', 'yes'], timeout=10)
            if run(['nmcli', '-g', 'GENERAL.NM-MANAGED', 'device',
                    'show', config['p2p_device']], check=False):
                run(['nmcli', 'device', 'set', config['p2p_device'], 'managed', 'yes'], timeout=10)
        except Exception as exc:
            errors.append('NetworkManager device ownership: ' + str(exc))
        restored = False
        for attempt in range(3):
            try:
                current = run(['nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', config['interface']],
                              timeout=8, check=False)
                if current != manifest['original_uuid']:
                    run(['nmcli', '--wait', '35', 'connection', 'up', 'uuid',
                         manifest['original_uuid'], 'ifname', config['interface']], timeout=42)
                current = run(['nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', config['interface']])
                addresses = json.loads(run(['ip', '-j', '-4', 'address', 'show', 'dev', config['interface']]))
                has_ip = any(item.get('scope') == 'global' for dev in addresses for item in dev['addr_info'])
                managed = run(['nmcli', '-g', 'GENERAL.NM-MANAGED', 'device',
                               'show', config['interface']], check=False)
                if current == manifest['original_uuid'] and has_ip and managed == 'yes':
                    restored = True
                    break
                log.event('RESTORE_RETRY', attempt=attempt + 1, uuid=current, has_ip=has_ip)
            except Exception as exc:
                log.event('RESTORE_RETRY', attempt=attempt + 1, error=str(exc))
            time.sleep(2)
        if not restored:
            errors.append('Original NetworkManager profile and IPv4 not verified')
        if manifest.get('original_tx_power_dbm') is not None:
            try:
                run(['iw', 'phy', 'phy0', 'set', 'txpower', 'auto'], timeout=5)
                info = run(['iw', 'dev', config['interface'], 'info'], timeout=5)
                match = re.search(r'(?m)^\s*txpower\s+([0-9.]+)\s+dBm\s*$', info)
                observed = float(match.group(1)) if match else None
                original = float(manifest['original_tx_power_dbm'])
                log.event('TX_POWER_RESTORED', expected_dbm=original, observed_dbm=observed)
                if observed is None or abs(observed - original) > 0.11:
                    errors.append('Original TX power not restored')
            except Exception as exc:
                errors.append('TX power restore: ' + str(exc))
        if re.search(r'\btype P2P-(GO|client)\b', run(['iw', 'dev'], check=False)):
            errors.append('P2P group remains')
        control_dir = manifest.get('control_dir')
        if (control_dir and not worker_active and
                control_dir == '/run/tcv-' + _token(config['run_id'] + config['node_id'])):
            try:
                shutil.rmtree(control_dir)
            except FileNotFoundError:
                pass
            except Exception as exc:
                errors.append('Private control directory cleanup: ' + str(exc))
        console = folder / 'worker-console.log'
        if console.exists():
            for line in console.read_text(errors='replace').splitlines():
                log.event('WORKER_OUTPUT', text=safe_event(line)[:800])
            console.write_text('')
        verified = not errors
        atomic(folder / 'restore.json', {'verified': verified, 'errors': errors})
        summary = folder / 'summary.json'
        result = json.loads(summary.read_text()) if summary.exists() else {
            'status': 'failed', 'reason': 'Worker stopped before writing summary'}
        result['restore_verified'] = verified
        atomic(summary, result)
        if verified:
            log.event('RESTORE_VERIFIED', original_uuid=manifest['original_uuid'])
            (folder / 'restore.done').write_text(datetime.datetime.now(datetime.timezone.utc).isoformat())
            if reservation.exists() and reservation.read_text() == str(folder):
                reservation.unlink()
        else:
            log.event('RESTORE_INCOMPLETE', errors=errors)
            (folder / 'restore.done').unlink(missing_ok=True)
        return verified
