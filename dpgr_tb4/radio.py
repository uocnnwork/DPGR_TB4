"""Single owner of WFD control. SD is direct GO-to-GO metadata only."""
from pathlib import Path
from dataclasses import replace
import hashlib
import json
import re
import select
import socket
import subprocess
import tempfile
import threading
import time

from .protocol import Envelope, ReplayGuard


PREFIX = b'\x02\x00\x00DPR1'  # locally administered experimental namespace
COMPACT_PREFIX = b'\x02\x00\x00DPR2'
HELLO_ACK_PREFIX = b'\x02\x00\x00DPA1'
MAC = re.compile(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\Z')


def device_name(run_id, robot_id):
    digest = hashlib.sha256((run_id + ':' + robot_id).encode()).hexdigest()[:16]
    return 'DPGR-' + digest


def encode_sd(message, transaction, response=False, limit=768, compact=False):
    if compact:
        # Fixed field order removes repeated JSON keys without dropping identity,
        # epoch, replay, lease, or application payload fields.
        fields = tuple(Envelope.__dataclass_fields__)
        encoded = json.dumps([getattr(message, field) for field in fields],
                             separators=(',', ':'), ensure_ascii=True,
                             allow_nan=False).encode()
        payload = COMPACT_PREFIX + encoded
    else:
        payload = PREFIX + message.encode()
    if len(payload) > limit:
        raise ValueError('SD payload too large')
    body = bytes([255, transaction]) + (b'\0' if response else b'') + payload
    return (len(body).to_bytes(2, 'little') + body).hex()


def decode_sd(hex_text, response=False, limit=768):
    if len(hex_text) > 8192 or not re.fullmatch(r'(?:[0-9a-fA-F]{2})+', hex_text):
        raise ValueError('invalid SD hex')
    data = bytes.fromhex(hex_text)
    offset, result = 0, []
    while offset < len(data):
        if offset + 2 > len(data):
            raise ValueError('truncated SD TLV')
        size = int.from_bytes(data[offset:offset + 2], 'little')
        offset += 2
        if size < (3 if response else 2) or offset + size > len(data):
            raise ValueError('invalid SD TLV size')
        body = data[offset:offset + size]
        offset += size
        if body[0] != 255:
            continue
        status = body[2] if response else 0
        content = body[(3 if response else 2):]
        if status or not content.startswith((PREFIX, COMPACT_PREFIX)):
            continue
        compact = content.startswith(COMPACT_PREFIX)
        raw = content[len(COMPACT_PREFIX if compact else PREFIX):]
        if len(raw) > limit:
            raise ValueError('SD payload exceeds limit')
        if compact:
            values = json.loads(raw)
            fields = tuple(Envelope.__dataclass_fields__)
            if not isinstance(values, list) or len(values) != len(fields):
                raise ValueError('invalid compact control fields')
            message = Envelope.decode(json.dumps(dict(zip(fields, values)),
                                                 separators=(',', ':'),
                                                 allow_nan=False).encode())
        else:
            message = Envelope.decode(raw)
        result.append((body[1], message))
    return result


def empty_sd_response(transaction):
    """Valid P2P SD response TLV with no DPGR payload, for mirror queries."""
    body = bytes([255, transaction, 0])
    return (len(body).to_bytes(2, 'little') + body).hex()


def encode_hello_ack(transaction, message_id):
    if not re.fullmatch(r'[0-9a-f]{16}', message_id):
        raise ValueError('invalid GO_HELLO transaction id')
    body = bytes([255, transaction, 0]) + HELLO_ACK_PREFIX + message_id.encode()
    return (len(body).to_bytes(2, 'little') + body).hex()


def decode_hello_ack(hex_text):
    if len(hex_text) != 2 * (2 + 3 + len(HELLO_ACK_PREFIX) + 16):
        return None
    try:
        raw = bytes.fromhex(hex_text)
    except ValueError:
        return None
    size = int.from_bytes(raw[:2], 'little')
    body = raw[2:]
    if (size != len(body) or body[0] != 255 or body[2] != 0 or
            not body[3:].startswith(HELLO_ACK_PREFIX)):
        return None
    message_id = body[3 + len(HELLO_ACK_PREFIX):].decode('ascii', errors='ignore')
    return (body[1], message_id) if re.fullmatch(r'[0-9a-f]{16}', message_id) else None


def expected_response(request_kind, response_kind):
    return response_kind in {
        'GO_HELLO': ('GO_HELLO',),
        'MOVE_REQUEST': ('MOVE_ACCEPT', 'MOVE_DENY'),
        'ROLE_MERGE_REQUEST': ('ROLE_MERGE_ACCEPT', 'ROLE_MERGE_DENY'),
        'POST_VERIFY': ('POST_VERIFY',),
        'INVITE_READY': ('INVITE_READY',),
    }.get(request_kind, ())


class WpaControl:
    """A command and a distinct event socket for one supplicant interface."""
    def __init__(self, directory, interface, monitor=False):
        # TurtleBot's ubuntu user belongs to netdev, but cannot create files
        # directly below /run. Keep our local control socket in this project.
        socket_root = Path.home() / 'DPGR_TB4' / 'tmp'
        socket_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='wpa-', dir=socket_root)
        self.path = str(Path(self.temp.name) / 'socket')
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self.sock.bind(self.path)
            self.sock.connect(str(Path(directory) / interface))
            if monitor:
                self.request('ATTACH')
        except Exception:
            self.close()
            raise

    def request(self, command, timeout=3):
        self.sock.settimeout(timeout)
        self.sock.send(command.encode())
        try:
            response = self.sock.recv(65535).decode(errors='replace').strip()
        finally:
            self.sock.settimeout(None)
        if response.startswith(('FAIL', 'UNKNOWN COMMAND')):
            raise RuntimeError(command.split()[0] + ' rejected: ' + response[:100])
        return response

    def poll(self, timeout=0):
        if not select.select([self.sock], [], [], timeout)[0]:
            return None
        raw = self.sock.recv(65535).decode(errors='replace').strip()
        raw = re.sub(r'^IFNAME=\S+\s+', '', raw)
        raw = re.sub(r'^<\d+>', '', raw)
        return raw

    def close(self):
        self.sock.close()
        Path(self.path).unlink(missing_ok=True)
        self.temp.cleanup()


class RadioOwner:
    """Only this object may issue P2P control commands for the agent process."""
    def __init__(self, settings, telemetry, on_sd_message, on_group_event=None,
                 can_join_go=None, on_go_discovered=None,
                 on_station_left=None, on_sd_timeout=None):
        self.settings, self.log, self.on_sd_message = settings, telemetry, on_sd_message
        self.on_group_event = on_group_event
        self.can_join_go = can_join_go
        self.on_go_discovered = on_go_discovered
        self.on_station_left = on_station_left
        self.on_sd_timeout = on_sd_timeout
        self.run_id, self.robot_id = settings.run_id, settings.robot_id
        self.cfg = settings.runtime['radio']
        self.command = self.events = self.group_events = None
        self.parent_command = self.parent_events = None
        self.command_lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None
        self.peers = {}  # ID -> P2P device MAC learned from discovery, never management IP
        self.peer_aliases = {}  # ID -> discovery and event MACs observed for one GO
        self.pending = {}  # transaction byte -> (handle, Envelope, sent monotonic)
        self.response_cache = {}  # (peer ID, message ID) -> (Envelope, timestamp)
        self.last_sd_response_at = {}  # Pi pilot: suppress immediate duplicate GAS callbacks
        self.mirror_queue = []  # optional, bounded independent SD response requests
        self.last_mirror_at = {}
        self.next_transaction = 0
        self.replay = ReplayGuard(self.run_id, self.robot_id)
        self.role = 'DISCONNECTED'
        self.group_interface = None
        self.associated_macs = set()
        self.initial_role = getattr(settings, 'robot', {}).get('initial_role')
        self.initial_go_id = getattr(settings, 'robot', {}).get('initial_go_id')
        self.initial_join_started = None
        self.private = None
        self.control_directory = self.cfg.get('control_directory')
        self.last_notified_group = None
        self.group_started_mono = None
        self.wps_rearm_due = None
        self.find_holdoff_until = 0.0
        self.move_target = None
        self.move_join_blocked = False
        self.link_rssi_samples = []
        self.next_link_rssi_check = 0.0
        self.link_retry_after = 0.0
        self.persistent_go_ids = set()
        self.invitation_wait_until = 0.0
        self.pending_invitations = {}
        self.group_is_persistent = False
        self.cross_run_profile_id = None
        self.initial_profile_id = None
        self.cross_run_invite_attempted = False
        self.initial_invite_attempts = 0
        self.range_scan_active = False
        self.range_excluded_go = None
        self.range_excluded_until = 0.0
        self.next_virtual_admission = 0.0
        self.promoted_go = False

    def _saved_persistent_id(self):
        """Find a loaded persistent network without exposing its credentials."""
        if not self.cfg.get('cross_run_profile_enabled', False):
            return None
        for control in (self.command, self.parent_command):
            if control is None:
                continue
            try:
                listing = control.request('LIST_NETWORKS')
            except (OSError, RuntimeError, TimeoutError):
                continue
            ids = set()
            current_ids = set()
            for row in listing.splitlines()[1:]:
                fields = row.split('\t')
                if (len(fields) >= 4 and fields[0].isdigit() and
                        '[P2P-PERSISTENT]' in fields[3]):
                    ids.add(fields[0])
                    if '[CURRENT]' in fields[3]:
                        current_ids.add(fields[0])
            if len(ids) > 1:
                # A Client can acquire a second persistent network while
                # changing GO. Use the active network for that group; retain
                # the original profile for any later recovery to the old GO.
                if len(current_ids) == 1:
                    return next(iter(current_ids))
                if self.initial_profile_id in ids:
                    return self.initial_profile_id
                # Multiple profiles can coexist after a MOVE. No single ID
                # is safe for a future cross-run invitation at this point.
                return None
            if ids:
                return next(iter(ids))
        return None

    def local_p2p_address(self):
        """Read the device identity from supplicant, never infer it from IP."""
        if not self.cfg.get('invitation_rejoin_enabled', False):
            return None
        with self.command_lock:
            try:
                status = self.command.request('STATUS')
            except (OSError, RuntimeError, TimeoutError):
                return None
        match = re.search(r'(?m)^(?:p2p_device_address|address)=([0-9a-fA-F:]{17})$', status)
        return match.group(1).lower() if match and MAC.fullmatch(match.group(1)) else None

    def _check_client_link_rssi(self, now):
        """Bounded, approximate link gate; never infer metres from one RSSI sample."""
        threshold = self.cfg.get('link_min_rssi_dbm')
        if (threshold is None or self.role != 'CLIENT' or not self.group_interface or
                self.group_started_mono is None or
                now - self.group_started_mono < 4 or
                now < self.next_link_rssi_check):
            return
        self.next_link_rssi_check = now + float(self.cfg.get('link_rssi_period_s', 2))
        try:
            probe = subprocess.run(['iw', 'dev', self.group_interface, 'link'],
                                   capture_output=True, text=True, timeout=2,
                                   check=False)
            level = re.search(r'(?m)^\s*signal:\s*(-?\d+)\s*dBm\s*$',
                              probe.stdout) if probe.returncode == 0 else None
            if level is None:
                self.log.event('WFD_LINK_RSSI_UNAVAILABLE',
                               interface=self.group_interface)
                return
            rssi = int(level.group(1))
            self.link_rssi_samples.append(rssi)
            self.link_rssi_samples = self.link_rssi_samples[-5:]
            self.log.event('WFD_LINK_RSSI_SAMPLE', rssi_dbm=rssi,
                           threshold_dbm=threshold)
            if len(self.link_rssi_samples) < 5 or sum(
                    sample <= threshold for sample in self.link_rssi_samples) < 4:
                return
            old_interface = self.group_interface
            self.link_retry_after = now + float(self.cfg.get('link_retry_cooldown_s', 45))
            with self.command_lock:
                self._p2p_ops().request('P2P_GROUP_REMOVE ' + old_interface)
            self.log.event('WFD_WEAK_LINK_REMOVED', interface=old_interface,
                           samples_dbm=list(self.link_rssi_samples),
                           threshold_dbm=threshold)
            self.link_rssi_samples.clear()
        except (OSError, RuntimeError, TimeoutError, subprocess.TimeoutExpired) as exc:
            self.log.event('WFD_LINK_RSSI_CHECK_ERROR', reason=type(exc).__name__)

    def prepare_client_admission(self):
        if self.role != 'GO' or not self.private or not self.group_interface:
            raise RuntimeError('GO group not ready for admission')
        with self.command_lock:
            try:
                self._p2p_ops().request('P2P_STOP_FIND')
            except (OSError, RuntimeError, TimeoutError):
                pass
            self.find_holdoff_until = time.monotonic() + 35
            self.private.arm_wps(self.group_interface)
        self.log.event('WFD_ADMISSION_WINDOW_ARMED', interface=self.group_interface)
        # Admission alone must never trigger an invitation into this GO.

    def schedule_invitation(self, client_id, device_mac,
                            invitation_eligible, lease_until_utc_ms):
        if (self.cfg.get('invitation_rejoin_enabled', False) and
                self.role == 'GO' and self.group_interface and
                self.group_is_persistent and
                invitation_eligible and client_id and
                isinstance(device_mac, str) and MAC.fullmatch(device_mac) and
                lease_until_utc_ms):
            existing = self.pending_invitations.get(client_id)
            if (existing and existing['mac'] == device_mac.lower() and
                    existing['lease'] == int(lease_until_utc_ms)):
                return
            self.pending_invitations[client_id] = {
                # INVITE_READY is sent only after the old GO observes departure.
                # The radio loop can issue the invitation on its next pass.
                'mac': device_mac.lower(), 'due': time.monotonic(),
                'attempts': 0, 'lease': int(lease_until_utc_ms),
                'local_deadline': time.monotonic() + 45,
                'scan_started': False, 'peer_seen': False}
            # A single radio cannot scan for SD peers reliably while it is
            # accepting a returning Client through an invitation.
            self.find_holdoff_until = max(self.find_holdoff_until,
                                          time.monotonic() + 45)
            self.log.event('WFD_INVITATION_SCHEDULED', client=client_id,
                           peer_mac=device_mac.lower())

    def admission_verified(self, client_id):
        self.pending_invitations.pop(client_id, None)

    def begin_move(self, target_go, guard=None, recovery=False):
        """Remove the old client group only after the agent has validated PERMIT."""
        if not recovery and (guard is None or guard.state != 'DETACHED' or
                             guard.client_id != self.robot_id or
                             guard.target_go != target_go or
                             guard.old_go != self.initial_go_id or
                             int(time.time() * 1000) >= guard.lease_until_utc_ms):
            raise RuntimeError('MOVE requires current validated detach permit')
        if self.role != 'CLIENT' or not self.group_interface or not target_go:
            raise RuntimeError('client group not ready for MOVE')
        old_interface = self.group_interface
        with self.command_lock:
            self.initial_go_id = target_go
            self.move_target = target_go
            self.move_join_blocked = bool(self.cfg.get('move_test_block_join', False)) and not recovery
            self.initial_join_started = None
            try:
                self._p2p_ops().request('P2P_GROUP_REMOVE ' + old_interface)
            except TimeoutError:
                # A timed-out control response is ambiguous; the group event
                # and fresh association, not this reply, are authoritative.
                self.log.event('MOVE_REMOVE_REPLY_TIMEOUT', interface=old_interface)
            # The GROUP-REMOVED event starts discovery. Starting FIND while
            # removal is still pending fails on the one-radio Pi/TB4 stack.
        self.log.event('MOVE_DETACH_REQUESTED', old_interface=old_interface,
                       target_go=target_go,
                       transaction_id=guard.transaction_id if guard else None)

    def promote_client(self, old_go):
        """After an in-group commit, leave the sole Client radio and form a GO."""
        if (self.role != 'CLIENT' or not self.group_interface or
                self.initial_go_id != old_go):
            raise RuntimeError('promotion requires current Client group')
        old_interface = self.group_interface
        with self.command_lock:
            self.initial_role = 'GO'
            self.promoted_go = True
            self.initial_go_id = None
            self.move_target = None
            self.cross_run_profile_id = None
            self.initial_join_started = None
            try:
                self._p2p_ops().request('P2P_GROUP_REMOVE ' + old_interface)
            except TimeoutError:
                self.log.event('WFD_ROLE_REMOVE_REPLY_TIMEOUT', action='PROMOTE')
            except (OSError, RuntimeError):
                self.initial_role, self.initial_go_id = 'CLIENT', old_go
                self.promoted_go = False
                raise
        self.log.event('WFD_ROLE_PROMOTE_DETACH', old_go=old_go)

    def demote_empty_go(self, target_go):
        """An empty GO may become a Client only after target SD admission."""
        if (self.role != 'GO' or not self.group_interface or
                self.associated_macs or not target_go or
                target_go == self.robot_id):
            raise RuntimeError('demotion requires an empty GO and target')
        old_interface = self.group_interface
        with self.command_lock:
            self.initial_role = 'CLIENT'
            self.promoted_go = False
            self.initial_go_id = target_go
            self.move_target = None
            self.cross_run_profile_id = None
            self.initial_join_started = None
            try:
                self._p2p_ops().request('P2P_GROUP_REMOVE ' + old_interface)
            except TimeoutError:
                self.log.event('WFD_ROLE_REMOVE_REPLY_TIMEOUT', action='MERGE')
            except (OSError, RuntimeError):
                self.initial_role, self.initial_go_id = 'GO', None
                raise
        self.log.event('WFD_ROLE_MERGE_DETACH', target_go=target_go)

    def recover_role(self, role, go_id=None):
        """Recover only while disconnected; never create a second WFD group."""
        if self.role != 'DISCONNECTED' or role not in ('GO', 'CLIENT'):
            raise RuntimeError('role recovery requires disconnected radio')
        with self.command_lock:
            self.initial_role = role
            self.promoted_go = False
            self.initial_go_id = go_id if role == 'CLIENT' else None
            self.move_target = None
            self.cross_run_profile_id = None
            self.initial_join_started = None
            self.bootstrap_initial_group()
        self.log.event('WFD_ROLE_RECOVERY_STARTED', role=role, go_id=go_id)

    def leave_out_of_range(self, old_go):
        """Physically remove the Client group, then discover another WFD GO."""
        if (not self.cfg.get('virtual_coverage') or self.role != 'CLIENT' or
                not self.group_interface or self.initial_go_id != old_go):
            raise RuntimeError('range detach requires the current Client group')
        old_interface = self.group_interface
        with self.command_lock:
            self.range_scan_active = True
            self.range_excluded_go = old_go
            self.range_excluded_until = time.monotonic() + 30
            self.initial_go_id = None
            self.move_target = None
            self.move_join_blocked = False
            self.initial_join_started = None
            self.invitation_wait_until = 0.0
            self.cross_run_profile_id = None
            try:
                self._p2p_ops().request('P2P_GROUP_REMOVE ' + old_interface)
            except TimeoutError:
                self.log.event('WFD_RANGE_REMOVE_REPLY_TIMEOUT',
                               interface=old_interface)
            except (OSError, RuntimeError):
                self.initial_go_id = old_go
                self.range_scan_active = False
                self.range_excluded_go = None
                raise
        self.log.event('WFD_RANGE_REMOVE_REQUESTED', old_go=old_go,
                       interface=old_interface)

    def rejoin_current_go_for_trial(self):
        """Bounded calibration: leave and rejoin the existing persistent GO."""
        if self.role != 'CLIENT' or not self.group_interface or not self.initial_go_id:
            raise RuntimeError('current GO link is not ready for rejoin trial')
        old_interface = self.group_interface
        with self.command_lock:
            self.move_target = self.initial_go_id
            self.initial_join_started = None
            self._p2p_ops().request('P2P_GROUP_REMOVE ' + old_interface)
        self.log.event('WFD_REJOIN_TRIAL_DETACH_REQUESTED',
                       target_go=self.initial_go_id, interface=old_interface)

    def rollback_to(self, old_go):
        if self.role != 'DISCONNECTED':
            raise RuntimeError('rollback requires disconnected radio')
        with self.command_lock:
            self.initial_go_id = old_go
            self.move_target = None
            self.move_join_blocked = False
            self.initial_join_started = None
            self._p2p_ops().request(self._find_command())
        self.log.event('MOVE_ROLLBACK_FIND_STARTED', target_go=old_go)

    def recover_old_target(self, old_go):
        """Keep the old GO as the only retry target after ambiguous remove errors."""
        with self.command_lock:
            self.initial_go_id = old_go
            self.move_target = None
            self.move_join_blocked = False
            self.initial_join_started = None
        self.log.event('MOVE_RECOVERY_TARGET_SET', target_go=old_go)

    def _p2p_ops(self):
        return self.parent_command or self.command

    def _reopen_p2p_ops(self):
        """Discard a control socket after an ambiguous command timeout."""
        if self.parent_command:
            replacement = WpaControl(self.control_directory, 'wlan0')
            old = self.parent_command
            self.parent_command = replacement
            old.close()
        else:
            replacement = WpaControl(self.control_directory,
                                     self.cfg['p2p_device'])
            old = self.command
            self.command = replacement
            old.close()

    def _find_command(self, duration_s=None):
        # The optional window is used only by bounded radio experiments.
        # The default keeps Pi-validated indefinite discovery.
        prefix = 'P2P_FIND' if duration_s is None else f'P2P_FIND {int(duration_s)}'
        if self.cfg.get('discovery_mode') == 'channel_hint':
            # Match the Pi-verified discovery sequence, including its search delay.
            return f'{prefix} freq={int(self.cfg["frequency_mhz"])} delay=500'
        if self.cfg.get('discovery_mode') == 'social':
            return f'{prefix} type=social'
        return prefix

    def start(self):
        directory = self.cfg['control_directory']
        interface = self.cfg['p2p_device']
        if self.cfg.get('mode') == 'private':
            from .private_wfd import PrivateWfdSession
            self.private = PrivateWfdSession(self.settings, self.log)
            directory = self.private.start()
            self.log.event('WFD_PRIVATE_CONTROL_SELECTED', directory=directory)
        self.control_directory = directory
        self.command = WpaControl(directory, interface)
        self.events = WpaControl(directory, interface, monitor=True)
        if self.private:
            self.parent_command = WpaControl(directory, 'wlan0')
            self.parent_events = WpaControl(directory, 'wlan0', monitor=True)
        with self.command_lock:
            self.command.request('SET device_name ' + device_name(self.run_id, self.robot_id))
            self.command.request('P2P_SERV_DISC_EXTERNAL 1')
            self.cross_run_profile_id = self._saved_persistent_id()
            self.initial_profile_id = self.cross_run_profile_id
        if self.cross_run_profile_id is not None:
            self.log.event('WFD_CROSS_RUN_PROFILE_READY',
                           role=self.initial_role, network_id=self.cross_run_profile_id)
        self.log.event('RADIO_CONTROL_READY', p2p_device=interface,
                       membership='unverified_until_group_event')
        if self.cfg.get('auto_form_initial_group', False):
            self.bootstrap_initial_group()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def bootstrap_initial_group(self):
        """Issue initial P2P commands; membership still requires radio events."""
        if self.role != 'DISCONNECTED':
            return
        if self.initial_role == 'GO':
            frequency = int(self.cfg['frequency_mhz'])
            if not 2400 <= frequency <= 5900:
                raise ValueError('invalid GO frequency')
            with self.command_lock:
                persistent = (' persistent=' + self.cross_run_profile_id
                              if self.cross_run_profile_id is not None else
                              ' persistent' if self.cfg.get(
                                  'invitation_rejoin_enabled', False) else '')
                try:
                    self._p2p_ops().request(f'P2P_GROUP_ADD{persistent} freq={frequency}')
                except RuntimeError:
                    if not persistent:
                        raise
                    self.log.event('WFD_PERSISTENT_GO_UNAVAILABLE',
                                   fallback='ordinary_go')
                    self._p2p_ops().request(f'P2P_GROUP_ADD freq={frequency}')
            self.log.event('WFD_GROUP_CREATE_REQUESTED', frequency_mhz=frequency,
                           group_observed=False)
        elif self.initial_role == 'CLIENT':
            if not self.initial_go_id or self.initial_go_id == self.robot_id:
                raise ValueError('initial CLIENT needs a different initial_go_id')
            with self.command_lock:
                # The management AP may force a concurrent GO onto 5 GHz.
                # A social-channel-only scan cannot discover that GO.
                self._p2p_ops().request(self._find_command())
            self.log.event('WFD_INITIAL_FIND_STARTED', target_go=self.initial_go_id,
                           mode=self.cfg.get('discovery_mode', 'full'))
        else:
            raise ValueError('invalid initial WFD role')

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=3)
        if self.command:
            try:
                with self.command_lock:
                    self.command.request('P2P_SERV_DISC_EXTERNAL 0')
            except (OSError, RuntimeError, TimeoutError) as exc:
                self.log.event('RADIO_STOP_CONTROL_ERROR', reason=str(exc)[:100])
            finally:
                self.command.close()
        if self.events:
            self.events.close()
        if self.group_events:
            self.group_events.close()
            self.group_events = None
        if self.parent_events:
            self.parent_events.close()
            self.parent_events = None
        if self.parent_command:
            self.parent_command.close()
            self.parent_command = None
        if self.private:
            self.private.stop()

    def find(self):
        with self.command_lock:
            try:
                command = self._find_command(self.cfg.get('sd_find_window_s'))
                control = (self.command if self.cfg.get('sd_find_on_p2p_device', False)
                           else self._p2p_ops())
                # FIND is asynchronous in wpa_supplicant. Its control reply
                # must not block the only event reader for multiple seconds;
                # a timeout is ambiguous and discovery may still have begun.
                control.request(command,
                                timeout=float(self.cfg.get('sd_find_control_timeout_s') or 3))
            except TimeoutError:
                self.log.event('SD_FIND_REPLY_TIMEOUT')
                if self.cfg.get('sd_find_on_p2p_device', False):
                    self.command.close()
                    self.command = WpaControl(self.control_directory,
                                              self.cfg['p2p_device'])
                elif self.parent_command:
                    self.parent_command.close()
                    self.parent_command = WpaControl(self.control_directory,
                                                     'wlan0')
        self.log.event('SD_FIND_STARTED', command=command,
                       interface=(self.cfg.get('p2p_device', 'p2p-dev-wlan0') if
                                  self.cfg.get('sd_find_on_p2p_device', False)
                                  else 'wlan0' if self.parent_command else
                                  self.cfg.get('p2p_device', 'p2p-dev-wlan0')))

    def resolve_go_id(self, go_mac):
        """Verify the associated GO identity without trusting an old peer cache.

        Supplicant may discard discovery state during a join. P2P_PEER for the
        exact go_dev_addr is a fresh, local query; a missing record is a HOLD.
        """
        if not go_mac or not MAC.fullmatch(go_mac):
            return None
        go_mac = go_mac.lower()
        with self.command_lock:
            try:
                record = self.command.request('P2P_PEER ' + go_mac)
            except (OSError, RuntimeError, TimeoutError):
                return None
        names = re.findall(r'(?m)^device_name=(.+)$', record)
        if len(names) != 1:
            return None
        for robot in self.settings.robots:
            rid = robot['robot_id']
            if rid != self.robot_id and names[0].strip() == device_name(self.run_id, rid):
                return rid
        return None

    def send_sd(self, peer_id, message):
        if self.role != 'GO':
            raise RuntimeError('only an observed GO may send direct GO SD')
        peer_mac = self.peers.get(peer_id)
        if not peer_mac:
            raise RuntimeError('target GO not discovered directly')
        with self.command_lock:
            existing = [(tx, pending) for tx, pending in self.pending.items()
                        if pending[1].dst == peer_id]
            if (message.kind != 'GO_HELLO' and existing and
                    all(pending[1].kind == 'GO_HELLO' for _, pending in existing)):
                # A periodic HELLO must not hold a MOVE transaction until its
                # full SD timeout. A late HELLO answer is safely unmatched.
                for old_tx, (handle, old_message, _) in existing:
                    self.pending.pop(old_tx, None)
                    if handle:
                        try:
                            self.command.request('P2P_SERV_DISC_CANCEL_REQ ' + handle)
                        except TimeoutError:
                            # A late cancel reply must not be mistaken for the
                            # control reply of the new MOVE/INVITE request.
                            self.command.close()
                            self.command = WpaControl(self.control_directory,
                                                      self.cfg['p2p_device'])
                        except (OSError, RuntimeError):
                            pass
                    self.log.event('SD_HELLO_PREEMPTED', peer=peer_id,
                                   message_id=old_message.transaction_id,
                                   by_kind=message.kind)
                existing = []
            if existing:
                self.log.event('SD_DEFERRED', peer=peer_id,
                               reason='prior_request_pending', kind=message.kind)
                return False
            free = None
            for offset in range(1, 256):
                candidate = (self.next_transaction + offset - 1) % 255 + 1
                if candidate not in self.pending:
                    free = candidate
                    break
            if free is None:
                raise RuntimeError('all SD transaction bytes pending')
            self.next_transaction = tx = free
            wire = encode_sd(message, tx, limit=self.cfg['sd_max_payload_bytes'],
                             compact=self.cfg.get('sd_compact_wire', False))
            self.pending[tx] = (None, message, time.monotonic())
            try:
                handle = self.command.request(f'P2P_SERV_DISC_REQ {peer_mac} {wire}')
                if not re.fullmatch(r'[0-9a-fA-F]{1,16}', handle):
                    # The control reply is ambiguous: a request can reach the
                    # peer even when no usable cancel handle comes back. Keep
                    # its transaction so a real response can still match.
                    self.log.event('SD_REQUEST_HANDLE_UNCONFIRMED', peer=peer_id,
                                   transaction=tx, message_id=message.transaction_id,
                                   reply=handle[:32])
                else:
                    self.pending[tx] = (handle, message, self.pending[tx][2])
            except TimeoutError:
                # As with P2P_CONNECT, command reply timeout does not prove the
                # radio request failed. Keep transaction for a late SD response.
                self.log.event('SD_REQUEST_REPLY_TIMEOUT', peer=peer_id,
                               transaction=tx, message_id=message.transaction_id)
                self.command.close()
                self.command = WpaControl(self.control_directory,
                                          self.cfg['p2p_device'])
            except (OSError, RuntimeError):
                self.pending.pop(tx, None)
                raise
        self.log.event('SD_REQUEST_SCHEDULED', peer=peer_id, peer_mac=peer_mac,
                       transaction=tx, bytes=len(wire) // 2,
                       peer_received=False, message_id=message.transaction_id,
                       kind=message.kind)
        return True

    def _loop(self):
        # The Pi metadata pilot staggered discovery windows by node identity.
        # Do the same here so two GOs do not repeatedly scan in lockstep.
        offset = int(hashlib.sha256(self.robot_id.encode()).hexdigest()[:4], 16) % 1000 / 1000
        next_find = time.monotonic() + offset
        next_group_monitor = 0.0
        next_client_find = time.monotonic() + self.cfg.get('sd_find_period_s', 15)
        while not self.stop_event.is_set():
            now = time.monotonic()
            if self.invitation_wait_until and now >= self.invitation_wait_until:
                self.invitation_wait_until = 0.0
                if self.role == 'DISCONNECTED' and self.initial_go_id:
                    if (self.cfg.get('initial_join_invitation_required', False) and
                            self.initial_invite_attempts < 2):
                        self.initial_join_started = None
                        self.cross_run_invite_attempted = False
                        self.link_retry_after = now + 5
                        self.log.event('WFD_INITIAL_INVITATION_RETRY',
                                       target_go=self.initial_go_id)
                        try:
                            with self.command_lock:
                                self._p2p_ops().request('P2P_CANCEL')
                                self._p2p_ops().request(self._find_command())
                        except (OSError, RuntimeError, TimeoutError) as exc:
                            self.log.event('WFD_INITIAL_INVITATION_RETRY_ERROR',
                                           reason=type(exc).__name__)
                        continue
                    if (self.cfg.get('initial_join_invitation_required', False) and
                            self.initial_invite_attempts >= 2):
                        self.log.event('WFD_INITIAL_INVITATION_FALLBACK_PBC',
                                       target_go=self.initial_go_id,
                                       attempts=self.initial_invite_attempts)
                    if (self.cfg.get('cross_run_no_pbc', False) and
                            self.cross_run_profile_id is not None):
                        self.log.event('WFD_CROSS_RUN_INVITE_EXPIRED',
                                       target_go=self.initial_go_id)
                        continue
                    try:
                        with self.command_lock:
                            self.initial_join_started = None
                            try:
                                self._p2p_ops().request('P2P_CANCEL')
                            except (OSError, RuntimeError, TimeoutError):
                                pass
                            self._p2p_ops().request(self._find_command())
                        self.log.event('WFD_INVITATION_FALLBACK_PBC',
                                       target_go=self.initial_go_id)
                    except (OSError, RuntimeError, TimeoutError) as exc:
                        self.log.event('WFD_INVITATION_FALLBACK_ERROR',
                                       reason=type(exc).__name__)
            if self.role == 'GO' and self.group_interface:
                for client_id, item in list(self.pending_invitations.items()):
                    if (int(time.time() * 1000) >= item['lease'] or
                            now >= item['local_deadline'] or
                            item['attempts'] >= 12):
                        self.log.event('WFD_INVITATION_WINDOW_ENDED',
                                       client=client_id, attempts=item['attempts'])
                        self.pending_invitations.pop(client_id, None)
                        continue
                    if now < item['due']:
                        continue
                    if not item['scan_started']:
                        try:
                            with self.command_lock:
                                self._p2p_ops().request(self._find_command())
                            item['scan_started'] = True
                            item['due'] = now + 1
                            self.log.event('WFD_INVITATION_PEER_FIND_STARTED',
                                           client=client_id)
                        except (OSError, RuntimeError, TimeoutError) as exc:
                            item['due'] = now + 3
                            self.log.event('WFD_INVITATION_PEER_FIND_FAILED',
                                           client=client_id,
                                           reason=type(exc).__name__)
                        continue
                    if not item['peer_seen']:
                        item['due'] = now + 1
                        continue
                    item['attempts'] += 1
                    item['due'] = now + 5
                    try:
                        with self.command_lock:
                            try:
                                self._p2p_ops().request('P2P_STOP_FIND', timeout=8)
                            except TimeoutError:
                                # STOP_FIND may have completed despite a lost
                                # control reply. Use a fresh socket for INVITE.
                                self.log.event('WFD_INVITATION_STOP_FIND_REPLY_TIMEOUT',
                                               client=client_id)
                                self._reopen_p2p_ops()
                            self._p2p_ops().request('P2P_INVITE group=' +
                                                    self.group_interface + ' peer=' +
                                                    item['mac'], timeout=8)
                        self.log.event('WFD_INVITATION_REQUESTED', client=client_id,
                                       attempt=item['attempts'])
                    except (OSError, RuntimeError, TimeoutError) as exc:
                        item['scan_started'] = False
                        item['peer_seen'] = False
                        if isinstance(exc, TimeoutError):
                            try:
                                with self.command_lock:
                                    self._reopen_p2p_ops()
                            except (OSError, RuntimeError, TimeoutError) as reset_error:
                                self.log.event('WFD_INVITATION_CONTROL_RESET_FAILED',
                                               client=client_id,
                                               reason=type(reset_error).__name__)
                        self.log.event('WFD_INVITATION_COMMAND_FAILED',
                                       client=client_id, reason=type(exc).__name__,
                                       detail=str(exc)[:100])
            self._check_client_link_rssi(now)
            if self.wps_rearm_due is not None and now >= self.wps_rearm_due:
                self.wps_rearm_due = None
                if (self.private and self.role == 'GO' and self.group_interface and
                        not (self.cfg.get('cross_run_no_pbc', False) and
                             self.cross_run_profile_id is not None)):
                    try:
                        with self.command_lock:
                            self.private.arm_wps(self.group_interface)
                    except TimeoutError:
                        # The control reply may time out after wpa_supplicant has
                        # already opened PBC; a later enrolment proves it did.
                        self.log.event('WFD_WPS_REARM_REPLY_TIMEOUT')
                    except (OSError, RuntimeError) as exc:
                        self.log.event('WFD_WPS_REARM_FAILED',
                                       reason=type(exc).__name__)
            if (self.cfg.get('auto_form_initial_group', False) and
                    self.initial_role == 'CLIENT' and self.role == 'DISCONNECTED' and
                    (self.initial_go_id or self.range_scan_active) and
                    now >= next_client_find and
                    (self.initial_join_started is None or
                     now - self.initial_join_started >= 60) and
                    not self.move_join_blocked and not self.invitation_wait_until):
                try:
                    with self.command_lock:
                        self._p2p_ops().request(self._find_command())
                    self.initial_join_started = None
                    self.log.event('WFD_INITIAL_FIND_STARTED',
                                   target_go=self.initial_go_id)
                except (OSError, RuntimeError, TimeoutError) as exc:
                    self.log.event('WFD_INITIAL_FIND_ERROR', reason=type(exc).__name__)
                next_client_find = now + self.cfg.get('sd_find_period_s', 15)
            if (self.role == 'GO' and self.group_interface and
                    self.cfg.get('virtual_coverage') and self.private and
                    now >= self.next_virtual_admission):
                self.next_virtual_admission = now + 60
                try:
                    with self.command_lock:
                        self.private.arm_wps(self.group_interface)
                    self.log.event('WFD_RANGE_ADMISSION_REARMED')
                except (OSError, RuntimeError, TimeoutError) as exc:
                    self.log.event('WFD_RANGE_ADMISSION_ERROR',
                                   reason=type(exc).__name__)
            if (self.role == 'GO' and self.group_interface and
                    self.group_events is None and now >= next_group_monitor):
                self._open_group_monitor()
                next_group_monitor = now + 5
            # GO discovery can interrupt later client enrolments on a single
            # radio, even when an earlier client has already associated.
            # Honor the full startup holdoff for the whole initial cluster;
            # then GO-only topologies can also exchange SD metadata.
            if (self.role == 'GO' and now >= next_find and
                    now >= self.find_holdoff_until and
                    not self.pending_invitations and
                    not (self.pending and
                         self.cfg.get('sd_pause_find_while_pending', False)) and
                    (not self.private or
                     (self.group_started_mono is not None and
                      now - self.group_started_mono >=
                      (5 if self.promoted_go else
                       self.cfg.get('go_sd_holdoff_s', 60))))):
                try:
                    self.find()
                except (OSError, RuntimeError) as exc:
                    self.log.event('SD_FIND_ERROR', reason=str(exc)[:100])
                next_find = now + self.cfg['sd_find_period_s']
            raw = self.events.poll(0.2)
            if raw:
                try:
                    self._handle(raw)
                except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                    self.log.event('RADIO_EVENT_REJECTED', reason=str(exc)[:100])
            if self.parent_events:
                parent_raw = self.parent_events.poll(0)
                if parent_raw:
                    try:
                        self._handle(parent_raw)
                    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                        self.log.event('PARENT_EVENT_REJECTED', reason=str(exc)[:100])
            if self.group_events:
                try:
                    group_raw = self.group_events.poll(0)
                    if group_raw:
                        self._handle(group_raw)
                except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                    self.log.event('GROUP_EVENT_REJECTED', reason=str(exc)[:100])
            for due, peer_id, peer_mac, message in list(self.mirror_queue):
                if now < due:
                    continue
                self.mirror_queue.remove((due, peer_id, peer_mac, message))
                if self.role != 'GO' or self.peers.get(peer_id) != peer_mac:
                    self.log.event('SD_MIRROR_SKIPPED', peer=peer_id,
                                   reason='peer_or_role_changed')
                    continue
                try:
                    wire = encode_sd(message, 1,
                                     limit=self.cfg['sd_max_payload_bytes'],
                                     compact=self.cfg.get('sd_compact_wire', False))
                    with self.command_lock:
                        self.command.request(f'P2P_SERV_DISC_REQ {peer_mac} {wire}')
                    self.log.event('SD_MIRROR_SCHEDULED', peer=peer_id,
                                   message_id=message.transaction_id,
                                   bytes=len(wire) // 2)
                except TimeoutError:
                    # Like the primary query, a control timeout is ambiguous.
                    self.log.event('SD_MIRROR_REPLY_TIMEOUT', peer=peer_id,
                                   message_id=message.transaction_id)
                    self.command.close()
                    self.command = WpaControl(self.control_directory,
                                              self.cfg['p2p_device'])
                except (OSError, RuntimeError, ValueError) as exc:
                    self.log.event('SD_MIRROR_SEND_FAILED', peer=peer_id,
                                   reason=type(exc).__name__)
            for tx, (handle, msg, started) in list(self.pending.items()):
                if now - started > self.cfg['sd_timeout_s']:
                    with self.command_lock:
                        current = self.pending.get(tx)
                        if current is None or current[2] != started:
                            continue
                        self.pending.pop(tx, None)
                        if handle:
                            try:
                                self.command.request('P2P_SERV_DISC_CANCEL_REQ ' + handle)
                            except TimeoutError:
                                self.command.close()
                                self.command = WpaControl(self.control_directory,
                                                          self.cfg['p2p_device'])
                            except (OSError, RuntimeError):
                                pass
                    self.log.event('SD_TIMEOUT', transaction=tx,
                                   message_id=msg.transaction_id,
                                   peer=msg.dst, kind=msg.kind)
                    if self.on_sd_timeout:
                        self.on_sd_timeout(msg.dst, msg.kind,
                                           msg.transaction_id)

    def _handle(self, raw):
        if raw.startswith('P2P-GROUP-STARTED '):
            next_role = 'GO' if ' GO ' in raw else 'CLIENT'
            next_interface = raw.split()[1]
            if self.last_notified_group == (next_role, next_interface):
                return
            self.role = next_role
            if next_role == 'CLIENT':
                self.range_scan_active = False
            self.group_is_persistent = '[PERSISTENT]' in raw
            if next_role == 'CLIENT' and self.move_target:
                self.log.event('MOVE_LINK_OBSERVED', target_go=self.move_target)
            self.group_interface = next_interface
            self.group_started_mono = time.monotonic()
            self.link_rssi_samples.clear()
            self.next_link_rssi_check = 0.0
            self.initial_join_started = None
            self.invitation_wait_until = 0.0
            if (next_role == 'CLIENT' and self.initial_go_id and
                    '[PERSISTENT]' in raw):
                self.persistent_go_ids.add(self.initial_go_id)
            if self.group_events:
                self.group_events.close()
                self.group_events = None
            if self.role == 'GO':
                self._open_group_monitor()
            if self.private:
                self.private.configure_group(self.role, self.group_interface)
                if self.group_is_persistent:
                    if self.private.save_profile():
                        # This profile is for a future session. Do not try to
                        # use its network ID as an invitation to another GO
                        # later in this same MOVE cycle.
                        self.cross_run_invite_attempted = True
                    self.cross_run_profile_id = self._saved_persistent_id()
                    if (self.initial_profile_id is None and
                            self.cross_run_profile_id is not None):
                        self.initial_profile_id = self.cross_run_profile_id
            go_mac = re.search(r'go_dev_addr=([0-9a-fA-F:]{17})', raw)
            go_ip = re.search(r'go_ip_addr=([0-9.]+)', raw)
            frequency = re.search(r'\bfreq=(\d+)\b', raw)
            ssid = re.search(r'ssid="([^"]+)"', raw)
            self.log.event('WFD_GROUP_STARTED', role=self.role,
                           group_interface=self.group_interface,
                           go_mac=go_mac.group(1).lower() if go_mac else None,
                           frequency_mhz=int(frequency.group(1)) if frequency else None)
            if self.on_group_event:
                self.on_group_event(self.role, self.group_interface,
                                    go_mac.group(1).lower() if go_mac else None,
                                    (go_ip.group(1) if go_ip else
                                     '10.77.1.1' if self.private else None),
                                    ssid.group(1) if ssid else None)
            self.last_notified_group = (self.role, self.group_interface)
            return
        if raw.startswith('P2P-GROUP-REMOVED '):
            self.role = 'DISCONNECTED'
            self.group_is_persistent = False
            self.pending_invitations.clear()
            self.group_interface = None
            self.group_started_mono = None
            self.link_rssi_samples.clear()
            self.last_notified_group = None
            if self.private:
                self.private.group_removed()
            self.associated_macs.clear()
            self.wps_rearm_due = None
            self.initial_join_started = None
            if self.group_events:
                self.group_events.close()
                self.group_events = None
            self.log.event('WFD_GROUP_REMOVED')
            if (not self.stop_event.is_set() and self.initial_role == 'GO' and
                    self.cfg.get('auto_form_initial_group', False)):
                try:
                    self.bootstrap_initial_group()
                except (OSError, RuntimeError, TimeoutError) as exc:
                    self.log.event('WFD_ROLE_GO_FORM_ERROR',
                                   reason=type(exc).__name__)
            if (self.range_scan_active and not self.stop_event.is_set() and
                    self.cfg.get('auto_form_initial_group', False)):
                try:
                    with self.command_lock:
                        self._p2p_ops().request(self._find_command())
                    self.log.event('WFD_RANGE_FIND_STARTED',
                                   excluded_go=self.range_excluded_go)
                except (OSError, RuntimeError, TimeoutError) as exc:
                    self.log.event('WFD_RANGE_FIND_ERROR',
                                   reason=type(exc).__name__)
            if (not self.stop_event.is_set() and
                    not self.range_scan_active and
                    self.initial_role == 'CLIENT' and self.initial_go_id and
                    not self.move_join_blocked and
                    self.cfg.get('auto_form_initial_group', False)):
                try:
                    with self.command_lock:
                        target_mac = self.peers.get(self.initial_go_id)
                        if (self.cfg.get('invitation_rejoin_enabled', False) and
                                self.move_target in self.persistent_go_ids and
                                target_mac):
                            # Keep the first measured robot sequence; a
                            # listen-only pilot failed to rejoin this GO.
                            if (self.cfg.get('cross_run_no_pbc', False) and
                                    self.cross_run_profile_id is not None):
                                self._p2p_ops().request(
                                    'P2P_INVITE persistent=' +
                                    self.cross_run_profile_id + ' peer=' +
                                    target_mac + ' freq=' +
                                    str(int(self.cfg['frequency_mhz'])))
                            else:
                                self._p2p_ops().request('P2P_CONNECT ' + target_mac +
                                                        ' pbc auth join')
                            self._p2p_ops().request('P2P_LISTEN')
                            self.invitation_wait_until = time.monotonic() + 45
                            self.log.event('WFD_INVITATION_LISTENING',
                                           target_go=self.initial_go_id,
                                           peer_mac=target_mac,
                                           mode='pbc_auth_then_listen')
                        else:
                            self._p2p_ops().request(self._find_command())
                            self.log.event('MOVE_TARGET_FIND_STARTED',
                                           target_go=self.initial_go_id)
                except (OSError, RuntimeError, TimeoutError) as exc:
                    self.log.event('MOVE_TARGET_FIND_ERROR', reason=type(exc).__name__)
                    self.invitation_wait_until = 0.0
                    try:
                        with self.command_lock:
                            self._p2p_ops().request(self._find_command())
                    except (OSError, RuntimeError, TimeoutError):
                        pass
            if self.on_group_event:
                self.on_group_event('DISCONNECTED', None, None, None, None)
            return
        if raw.startswith('AP-STA-CONNECTED '):
            mac = raw.split()[1].lower()
            if MAC.fullmatch(mac):
                first_seen = mac not in self.associated_macs
                self.associated_macs.add(mac)
                self.log.event('WFD_STATION_ASSOCIATED', station_mac=mac)
                if first_seen and self.private and self.role == 'GO':
                    self.wps_rearm_due = time.monotonic() + 2
            return
        if raw.startswith('P2P-INVITATION-RESULT '):
            status = re.search(r'\bstatus=(-?\d+)\b', raw)
            self.log.event('WFD_INVITATION_RESULT',
                           status=int(status.group(1)) if status else None,
                           link_verified=False)
            return
        if raw.startswith('AP-STA-DISCONNECTED '):
            mac = raw.split()[1].lower()
            was_associated = mac in self.associated_macs
            self.associated_macs.discard(mac)
            self.log.event('WFD_STATION_LEFT', station_mac=mac)
            if was_associated and self.on_station_left:
                self.on_station_left(mac)
            if self.role == 'GO' and self.private:
                # A GO must remain joinable after any client departure,
                # including recovery and bounded calibration without MOVE.
                self.wps_rearm_due = time.monotonic() + 2
                self.find_holdoff_until = max(self.find_holdoff_until,
                                              time.monotonic() + 90)
            return
        if raw.startswith('P2P-DEVICE-FOUND '):
            mac = re.search(r'p2p_dev_addr=([0-9a-fA-F:]{17})', raw)
            name = re.search(r"name=(?:'([^']+)'|\"([^\"]+)\"|(\S+))", raw)
            go_cap = re.search(r'group_capab=0x([0-9a-fA-F]+)', raw)
            advertised = next((x for x in name.groups() if x), None) if name else None
            self.log.event('P2P_DEVICE_FOUND',
                           p2p_device_mac=mac.group(1).lower() if mac else None,
                           advertised_name=advertised,
                           go_capable=bool(go_cap and int(go_cap.group(1), 16) & 1))
            if mac and MAC.fullmatch(mac.group(1)):
                for client_id, item in self.pending_invitations.items():
                    if item['scan_started'] and item['mac'] == mac.group(1).lower():
                        item['peer_seen'] = True
                        self.log.event('WFD_INVITATION_PEER_FOUND',
                                       client=client_id)
            if not mac or not name or not MAC.fullmatch(mac.group(1)):
                return
            if not go_cap or not int(go_cap.group(1), 16) & 1:
                return
            for robot in self.settings.robots:
                if robot['robot_id'] != self.robot_id and advertised == device_name(
                        self.run_id, robot['robot_id']):
                    self.peers[robot['robot_id']] = mac.group(1).lower()
                    aliases = self.peer_aliases.setdefault(robot['robot_id'], set())
                    aliases.add(mac.group(1).lower())
                    event_mac = raw.split()[1].lower()
                    if MAC.fullmatch(event_mac):
                        aliases.add(event_mac)
                    self.log.event('GO_DISCOVERED', peer=robot['robot_id'],
                                   p2p_device_mac=mac.group(1).lower())
                    if self.on_go_discovered:
                        self.on_go_discovered(robot['robot_id'])
                    range_candidate = (
                        self.range_scan_active and
                        (robot['robot_id'] != self.range_excluded_go or
                         time.monotonic() >= self.range_excluded_until or
                         (self.can_join_go and self.can_join_go(
                             robot['robot_id'], early_old_go=True))) and
                        (not self.can_join_go or self.can_join_go(
                            robot['robot_id'])))
                    if (self.cfg.get('auto_form_initial_group', False) and
                            self.initial_role == 'CLIENT' and
                            self.role == 'DISCONNECTED' and
                            not self.move_join_blocked and
                            (robot['robot_id'] == self.initial_go_id or
                             range_candidate) and
                            time.monotonic() >= self.link_retry_after and
                            self.initial_join_started is None and
                            not self.invitation_wait_until):
                        if range_candidate:
                            self.initial_go_id = robot['robot_id']
                            self.cross_run_invite_attempted = False
                            self.log.event('WFD_RANGE_CANDIDATE_SELECTED',
                                           target_go=self.initial_go_id)
                        if (self.cfg.get('cross_run_no_pbc', False) and
                                self.cross_run_profile_id is not None and
                                self.cross_run_invite_attempted):
                            return
                        if (self.cfg.get('initial_join_invitation_required', False) and
                                self.cross_run_profile_id is None):
                            self.log.event('WFD_INITIAL_INVITATION_PROFILE_MISSING',
                                           target_go=self.initial_go_id)
                            self.link_retry_after = time.monotonic() + 15
                            return
                        self.initial_join_started = time.monotonic()
                        self.log.event('WFD_INITIAL_JOIN_REQUESTED',
                                       target_go=self.initial_go_id,
                                       peer_mac=mac.group(1).lower(),
                                       group_observed=False)
                        with self.command_lock:
                            invite_now = (self.cross_run_profile_id is not None and
                                          not self.cross_run_invite_attempted)
                            try:
                                if invite_now:
                                    self.cross_run_invite_attempted = True
                                    if self.initial_role == 'CLIENT':
                                        self.initial_invite_attempts += 1
                                    self.invitation_wait_until = time.monotonic() + 25
                                    self.log.event('WFD_CROSS_RUN_INVITE_REQUESTED',
                                                   target_go=self.initial_go_id,
                                                   network_id=self.cross_run_profile_id)
                                    self._p2p_ops().request(
                                        'P2P_INVITE persistent=' +
                                        self.cross_run_profile_id + ' peer=' +
                                        mac.group(1).lower() + ' freq=' +
                                        str(int(self.cfg['frequency_mhz'])))
                                    return
                                # First enrolment mirrors the successful Pi F2 path.
                                self._p2p_ops().request(
                                    'P2P_CONNECT ' + mac.group(1).lower() +
                                    ' pbc persistent join freq=' +
                                    str(int(self.cfg['frequency_mhz'])))
                            except RuntimeError as exc:
                                if not invite_now:
                                    raise
                                self.log.event('WFD_CROSS_RUN_INVITE_REJECTED',
                                               reason=str(exc)[:80])
                                self.invitation_wait_until = 0.0
                                if (self.cfg.get('cross_run_no_pbc', False) or
                                        (self.cfg.get('initial_join_invitation_required', False) and
                                         self.initial_invite_attempts < 2)):
                                    self.initial_join_started = None
                                    self.cross_run_invite_attempted = False
                                    self.link_retry_after = time.monotonic() + 5
                                    return
                                self._p2p_ops().request(
                                    'P2P_CONNECT ' + mac.group(1).lower() +
                                    ' pbc persistent join freq=' +
                                    str(int(self.cfg['frequency_mhz'])))
                            except TimeoutError:
                                if invite_now:
                                    self.log.event('WFD_CROSS_RUN_INVITE_REPLY_TIMEOUT',
                                                   target_go=self.initial_go_id)
                                    return
                                # A timed-out control reply does not mean the radio
                                # operation failed. Preserve the pending join and
                                # reopen only the command socket before any retry.
                                self.log.event('WFD_INITIAL_JOIN_REPLY_TIMEOUT',
                                               target_go=self.initial_go_id)
                                if self.parent_command:
                                    self.parent_command.close()
                                    self.parent_command = WpaControl(
                                        self.control_directory, 'wlan0')
            return
        if raw.startswith('P2P-DEVICE-LOST '):
            lost = re.search(r'([0-9a-fA-F:]{17})', raw)
            if lost:
                for rid, mac in list(self.peers.items()):
                    if mac == lost.group(1).lower():
                        self.peers.pop(rid, None)
                        self.peer_aliases.pop(rid, None)
                        self.log.event('GO_DISCOVERY_CACHE_LOST', peer=rid,
                                       reason='P2P_DEVICE_LOST')
            return
        if not raw.startswith(('P2P-SERV-DISC-REQ ', 'P2P-SERV-DISC-RESP ')):
            return
        parts = raw.split()
        request = parts[0] == 'P2P-SERV-DISC-REQ'
        if request:
            cutoff = time.monotonic() - max(120, 2 * self.cfg.get('sd_timeout_s', 35))
            for cache_key, (_, cached_at) in list(self.response_cache.items()):
                if cached_at < cutoff:
                    self.response_cache.pop(cache_key, None)
                    self.last_sd_response_at.pop(cache_key, None)
                    self.last_mirror_at.pop(cache_key, None)
        if request and len(parts) != 6:
            raise ValueError('malformed SD request event')
        if not request and len(parts) != 4:
            raise ValueError('malformed SD response event')
        peer_mac = parts[2 if request else 1].lower()
        if not MAC.fullmatch(peer_mac):
            raise ValueError('invalid SD peer MAC')
        peer_id = next((rid for rid, aliases in self.peer_aliases.items()
                        if peer_mac in aliases), None)
        if not peer_id or self.role != 'GO':
            self.log.event('SD_PEER_UNVERIFIED', peer_mac=peer_mac)
            return
        wire = parts[-1]
        if not request:
            hello_ack = decode_hello_ack(wire)
            if hello_ack is not None:
                ack_tx, ack_id = hello_ack
                with self.command_lock:
                    pending = self.pending.get(ack_tx)
                    matched = bool(pending and pending[1].kind == 'GO_HELLO' and
                                   pending[1].dst == peer_id and
                                   pending[1].transaction_id == ack_id)
                    if matched:
                        self.pending.pop(ack_tx)
                if matched:
                    self.log.event('SD_RX', peer=peer_id, kind='GO_HELLO',
                                   transaction=ack_tx, bytes=len(wire) // 2,
                                   outcome='accepted', message_id=ack_id,
                                   sd_event_type='response')
                    self.log.event('SD_RESPONSE_MATCHED', peer=peer_id,
                                   transaction=ack_tx, message_id=ack_id,
                                   carrier='sd_short_ack',
                                   rtt_ms=(time.monotonic() - pending[2]) * 1000)
                else:
                    self.log.event('SD_RESPONSE_UNMATCHED', peer=peer_id,
                                   transaction=ack_tx, message_id=ack_id,
                                   carrier='sd_short_ack')
                return
        entries = decode_sd(wire, response=not request,
                            limit=self.cfg['sd_max_payload_bytes'])
        for tx, message in entries:
            if message.src != peer_id or message.dst != self.robot_id:
                raise ValueError('SD payload identity does not match peer device')
            outcome = self.replay.accept(message)
            self.log.event('SD_RX', peer=peer_id, kind=message.kind,
                           transaction=tx, bytes=len(wire) // 2, outcome=outcome,
                           message_id=message.transaction_id,
                           sender_seq=message.seq,
                           sd_event_type=('mirror' if request and
                                          message.payload.get('_sd_mirror_of') is not None
                                          else 'request' if request else 'response'))
            if request:
                mirror_of = message.payload.get('_sd_mirror_of')
                if mirror_of is not None:
                    # A mirror is a separate GAS query carrying the original
                    # response. A tiny GAS reply closes that query; it is never
                    # counted as application delivery evidence.
                    try:
                        with self.command_lock:
                            self.command.request(f'P2P_SERV_DISC_RESP {parts[1]} '
                                                 f'{peer_mac} {parts[3]} '
                                                 f'{empty_sd_response(tx)}')
                    except (OSError, RuntimeError, TimeoutError) as exc:
                        self.log.event('SD_MIRROR_GAS_ACK_FAILED', peer=peer_id,
                                       reason=type(exc).__name__)
                        if isinstance(exc, TimeoutError):
                            self.command.close()
                            self.command = WpaControl(self.control_directory,
                                                      self.cfg['p2p_device'])
                    with self.command_lock:
                        pending_tx = next((key for key, item in self.pending.items()
                                           if item[1].transaction_id == mirror_of and
                                           item[1].dst == peer_id and
                                           expected_response(item[1].kind, message.kind)),
                                          None)
                        matched = bool(outcome == 'accepted' and
                                       pending_tx is not None and
                                       mirror_of == message.transaction_id)
                        pending = self.pending.pop(pending_tx) if matched else None
                    if matched:
                        clean = replace(message, payload={
                            k: v for k, v in message.payload.items()
                            if k != '_sd_mirror_of'})
                        self.log.event('SD_RESPONSE_MATCHED', peer=peer_id,
                                       transaction=pending_tx,
                                       message_id=message.transaction_id,
                                       carrier='sd_mirror_request',
                                       rtt_ms=(time.monotonic() - pending[2]) * 1000)
                        self.on_sd_message(clean)
                    else:
                        self.log.event('SD_MIRROR_IGNORED', peer=peer_id,
                                       message_id=message.transaction_id,
                                       reason=outcome if outcome != 'accepted'
                                       else 'no_matching_pending')
                    continue
                key = (peer_id, message.transaction_id)
                if outcome == 'accepted':
                    response = self.on_sd_message(message)
                    if response is not None:
                        self.response_cache[key] = (response, time.monotonic())
                elif outcome == 'duplicate':
                    cached = self.response_cache.get(key)
                    response = cached[0] if cached else None
                else:
                    response = None
                if response is not None:
                    # A single GAS query can cause several near-identical
                    # callbacks. The Pi-tested SD exchange answered retries
                    # but coalesced copies arriving within 500 ms.
                    last_reply = self.last_sd_response_at.get(key, float('-inf'))
                    if (outcome == 'duplicate' and
                            time.monotonic() - last_reply < 0.5):
                        self.log.event('SD_RESPONSE_SUPPRESSED', peer=peer_id,
                                       message_id=message.transaction_id,
                                       reason='duplicate_within_500ms')
                        continue
                    short_ack = (self.cfg.get('sd_short_hello_ack', False) and
                                 message.kind == response.kind == 'GO_HELLO')
                    reply_wire = (encode_hello_ack(tx, message.transaction_id)
                                  if short_ack else
                                  encode_sd(response, tx, response=True,
                                            limit=self.cfg['sd_max_payload_bytes'],
                                            compact=self.cfg.get('sd_compact_wire', False)))
                    # A short GAS ACK is only a lower-layer completion. Send
                    # the application reply as an independently discoverable
                    # SD query; schedule it even when the ACK control command
                    # times out, since that reply is ambiguous on this radio.
                    if (short_ack and self.cfg.get('sd_mirror_response', False)):
                        mirror_gap = float(self.cfg.get('sd_mirror_min_gap_s', 5))
                        now_mirror = time.monotonic()
                        if now_mirror - self.last_mirror_at.get(key, float('-inf')) >= mirror_gap:
                            self.last_mirror_at[key] = now_mirror
                            mirrored = replace(response, payload={
                                **response.payload,
                                '_sd_mirror_of': message.transaction_id})
                            self.mirror_queue.append((
                                now_mirror + float(self.cfg.get('sd_mirror_delay_s', 1)),
                                peer_id, peer_mac, mirrored))
                    with self.command_lock:
                        try:
                            if self.cfg.get('sd_stop_find_before_response', False):
                                try:
                                    self._p2p_ops().request('P2P_STOP_FIND')
                                except (OSError, RuntimeError, TimeoutError) as exc:
                                    self.log.event('SD_RESPONDER_STOP_FIND_ERROR',
                                                   reason=type(exc).__name__)
                                self.find_holdoff_until = time.monotonic() + 3.0
                                self.log.event('SD_RESPONDER_FIND_STOPPED', peer=peer_id)
                            self.command.request(f'P2P_SERV_DISC_RESP {parts[1]} '
                                                 f'{peer_mac} {parts[3]} {reply_wire}')
                            self.log.event('SD_RESPONSE_SUBMITTED', peer=peer_id,
                                           transaction=tx, bytes=len(reply_wire) // 2,
                                           message_id=message.transaction_id,
                                           retransmission=outcome == 'duplicate',
                                           short_ack=short_ack,
                                           delivery_confirmed=False)
                            self.last_sd_response_at[key] = time.monotonic()
                        except TimeoutError:
                            self.log.event('SD_RESPONSE_REPLY_TIMEOUT', peer=peer_id,
                                           transaction=tx,
                                           message_id=message.transaction_id)
                            self.command.close()
                            self.command = WpaControl(self.control_directory,
                                                      self.cfg['p2p_device'])
            else:
                if outcome != 'accepted':
                    self.log.event('SD_RESPONSE_REJECTED', peer=peer_id,
                                   message_id=message.transaction_id,
                                   reason=outcome)
                    continue
                with self.command_lock:
                    pending = self.pending.get(tx)
                    matched = bool(pending and
                                   pending[1].transaction_id == message.transaction_id and
                                   pending[1].dst == peer_id and
                                   expected_response(pending[1].kind, message.kind))
                    if matched:
                        self.pending.pop(tx)
                if not matched:
                    self.log.event('SD_RESPONSE_UNMATCHED', peer=peer_id,
                                   transaction=tx)
                    continue
                self.log.event('SD_RESPONSE_MATCHED', peer=peer_id,
                               transaction=tx,
                               message_id=message.transaction_id,
                               rtt_ms=(time.monotonic() - pending[2]) * 1000)
                self.on_sd_message(message)

    def _open_group_monitor(self):
        if not self.group_interface or self.group_events:
            return
        try:
            self.group_events = WpaControl(self.control_directory,
                                           self.group_interface, monitor=True)
            self.log.event('GROUP_MONITOR_READY', interface=self.group_interface)
        except (OSError, RuntimeError) as exc:
            self.log.event('GROUP_MONITOR_UNAVAILABLE',
                           interface=self.group_interface,
                           reason=type(exc).__name__)
