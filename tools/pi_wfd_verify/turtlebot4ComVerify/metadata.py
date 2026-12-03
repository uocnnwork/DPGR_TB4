"""Two autonomous GOs exchanging lab metadata in P2P Service Discovery TLVs.

No P2P_CONNECT, WPS, DHCP, IP socket or credentials are used in this pilot.
Protocol 255 carries a private laboratory payload, not interoperable DNS-SD.
"""
from collections import Counter, deque
import hashlib
import json
import math
import queue
import re
import secrets
import statistics
import time

from .control import Control, discovered_peer, normalize_event, peer_is_group_owner, safe_event
from .core import atomic, run

MAC = r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}'
# Locally administered experimental identifier; not a registered vendor OUI.
PREFIX = b'\x02\x00\x00TCV1'
PROTOCOL = 255


def device_name(run_id, node_id):
    return 'TCV-' + hashlib.sha256(run_id.encode()).hexdigest()[:8] + '-' + hashlib.sha256(
        node_id.encode()).hexdigest()[:8]


def encode_tlv(message, transaction, response=False, limit=768):
    payload = PREFIX + json.dumps(message, separators=(',', ':'), allow_nan=False).encode()
    if len(payload) > limit:
        raise ValueError('Metadata payload exceeds max_payload_bytes')
    body = bytes([PROTOCOL, transaction]) + (b'\x00' if response else b'') + payload
    return (len(body).to_bytes(2, 'little') + body).hex()


def decode_tlvs(text, response=False, limit=768):
    """Parse all TLVs before consuming any: reject malformed trailing data too."""
    if len(text) > 8192 or not re.fullmatch(r'(?:[0-9a-fA-F]{2})+', text):
        raise ValueError('Invalid/truncated SD hex payload')
    data = bytes.fromhex(text)
    offset, result = 0, []
    while offset < len(data):
        if offset + 2 > len(data):
            raise ValueError('Truncated TLV length')
        size = int.from_bytes(data[offset:offset + 2], 'little')
        offset += 2
        minimum = 3 if response else 2
        if size < minimum or offset + size > len(data):
            raise ValueError('Invalid TLV length')
        body = data[offset:offset + size]
        offset += size
        if body[0] != PROTOCOL:
            continue
        status = body[2] if response else 0
        if status:
            result.append((body[1], status, None))
            continue
        payload = body[minimum:]
        if not payload.startswith(PREFIX):
            continue
        if len(payload) > limit:
            raise ValueError('Received payload exceeds max_payload_bytes')
        message = json.loads(payload[len(PREFIX):].decode('utf-8'))
        if not isinstance(message, dict):
            raise ValueError('Metadata must be an object')
        result.append((body[1], status, message))
    return result


def parse_sd_event(raw):
    parts = normalize_event(raw).split()
    if parts and parts[0] == 'P2P-SERV-DISC-REQ' and len(parts) == 6:
        frequency, address, dialog, update, tlvs = parts[1:]
        frequency, dialog, update = int(frequency), int(dialog), int(update)
        if not 2400 <= frequency <= 6000 or not 0 <= dialog <= 255:
            raise ValueError('Invalid SD request frequency/dialog')
        result = {'kind': 'request', 'frequency': frequency, 'dialog': dialog}
    elif parts and parts[0] == 'P2P-SERV-DISC-RESP' and len(parts) == 4:
        address, update, tlvs = parts[1:]
        update = int(update)
        result = {'kind': 'response'}
    else:
        raise ValueError('Unexpected SD event format (or long response omitted by supplicant)')
    if not re.fullmatch(MAC, address) or not 0 <= update <= 65535:
        raise ValueError('Invalid SD peer/update indicator')
    return dict(result, address=address.lower(), update=update, tlvs=tlvs)


class Exchange:
    """One outstanding directed request; statistics describe control/GAS evidence."""
    def __init__(self, config, log, request, clock=time.monotonic):
        self.config, self.settings = config, config['metadata']
        self.log, self.request, self.clock = log, request, clock
        self.boot = secrets.token_hex(8)
        self.peer = None
        self.peer_aliases = set()
        self.group = None
        self.pending = None
        self.seq = 0
        self.counts = Counter()
        self.received = set()
        self.received_order = deque()
        self.last_response_at = {}
        self.rtts = []
        self.response_times = []
        self.first_request_rx = self.last_request_rx = None
        self.next_send = 0
        self.next_find = float('inf')
        self.ready_at = None
        self.offset = (int(hashlib.sha256(config['node_id'].encode()).hexdigest()[:4], 16)
                       % 1000) / 1000

    def ready(self, go_address, frequency):
        self.group = {'go': go_address.lower(), 'epoch': self.boot, 'frequency_mhz': frequency}
        self.ready_at = self.clock()
        self.next_find = self.ready_at + self.offset
        self.log.event('METADATA_READY', device_name=device_name(self.config['run_id'],
                       self.config['node_id']), group=self.group,
                       transport='p2p_service_discovery', state_source='configured_test_values',
                       discovery_offset_s=self.offset, no_ip_transport=True)

    def message(self, kind, sequence, nonce):
        return {'v': 1, 'run': self.config['run_id'], 'src': self.config['node_id'],
                'dst': self.config['peer_id'], 'boot': self.boot, 'kind': kind,
                'seq': sequence, 'nonce': nonce, 'role': 'go', 'group': self.group,
                'state_source': 'configured_test_values', 'state': self.settings['state']}

    def discover(self, raw):
        peer = discovered_peer(raw)
        if (not peer or peer[1] != device_name(self.config['run_id'], self.config['peer_id'])
                or not peer_is_group_owner(raw)):
            return
        if self.peer and self.peer != peer[0]:
            raise RuntimeError('Expected peer changed P2P device address within this pilot')
        if self.peer is None:
            self.log.event('METADATA_PEER_FOUND', peer=peer[0], device_name=peer[1],
                           advertised_group_capability=True)
        self.peer = peer[0]
        self.peer_aliases.add(self.peer)
        address = raw.split()[1]
        if re.fullmatch(MAC, address):
            self.peer_aliases.add(address.lower())

    def _valid(self, message, kind):
        if any(message.get(k) != v for k, v in {
                'v': 1, 'run': self.config['run_id'], 'src': self.config['peer_id'],
                'dst': self.config['node_id'], 'kind': kind, 'role': 'go',
                'state_source': 'configured_test_values'}.items()):
            return False
        group, state = message.get('group'), message.get('state')
        return (type(message.get('seq')) is int and message['seq'] > 0 and
                isinstance(message.get('boot'), str) and
                bool(re.fullmatch(r'[0-9a-f]{16}', message['boot'])) and
                isinstance(message.get('nonce'), str) and
                bool(re.fullmatch(r'[0-9a-f]{16}', message['nonce'])) and
                isinstance(group, dict) and group.get('go') == self.peer and
                group.get('epoch') == message['boot'] and
                group.get('frequency_mhz') == self.config['frequency_mhz'] and
                isinstance(state, dict) and set(state) == set(self.settings['state']) and
                all(type(v) in (int, float) and math.isfinite(v) and abs(v) <= 1e6
                    for v in state.values()))

    def handle(self, raw):
        if raw.startswith('P2P-FIND-STOPPED') and self.settings['continuous_find']:
            self.next_find = self.clock() + .5
            self.log.event('SD_DISCOVERY_STOPPED', restart_after_s=.5)
            return
        if raw.startswith('P2P-DEVICE-FOUND '):
            self.discover(raw)
            return
        if not raw.startswith(('P2P-SERV-DISC-REQ ', 'P2P-SERV-DISC-RESP ')):
            return
        try:
            event = parse_sd_event(raw)
            response = event['kind'] == 'response'
            entries = decode_tlvs(event['tlvs'], response, self.settings['max_payload_bytes'])
        except (ValueError, UnicodeError) as exc:
            self.counts['malformed_events'] += 1
            self.log.event('SD_MALFORMED', error=str(exc), detail=raw[:200])
            return
        if not self.group or event['address'] not in self.peer_aliases:
            self.counts['unrecognized_peer_events'] += 1
            return
        for transaction, status, message in entries:
            if status:
                self.counts['negative_status_events'] += 1
                self.log.event('SD_NEGATIVE_STATUS', peer=event['address'], status=status,
                               transaction=transaction)
                continue
            if not self._valid(message, 'response' if response else 'request'):
                self.counts['invalid_messages'] += 1
                self.log.event('SD_MESSAGE_REJECTED', reason='schema/run/peer/group mismatch',
                               metadata=message)
                continue
            now = self.clock()
            if not response:
                key = (message['boot'], message['seq'], message['nonce'])
                duplicate = key in self.received
                if not duplicate:
                    if len(self.received_order) >= 1024:
                        expired = self.received_order.popleft()
                        self.received.discard(expired)
                        self.last_response_at.pop(expired, None)
                    self.received.add(key)
                    self.received_order.append(key)
                    self.counts['unique_requests_received'] += 1
                    self.last_request_rx = now
                    if self.first_request_rx is None:
                        self.first_request_rx = now
                else:
                    self.counts['duplicate_requests'] += 1
                self.log.event('SD_REQUEST_RECEIVED', peer=event['address'],
                               transaction=transaction, duplicate=duplicate, metadata=message,
                               tlv_bytes=len(event['tlvs']) // 2)
                # A single GAS query may be reported repeatedly within a few
                # milliseconds. Answer retries, but suppress immediate copies
                # to avoid saturating the single supplicant command socket.
                if duplicate and now - self.last_response_at.get(key, -float('inf')) < .5:
                    self.counts['responses_suppressed'] += 1
                    self.log.event('SD_RESPONSE_SUPPRESSED', seq=message['seq'],
                                   nonce=message['nonce'], reason='duplicate_within_500ms')
                    continue
                reply = self.message('response', message['seq'], message['nonce'])
                tlvs = encode_tlv(reply, transaction, True, self.settings['max_payload_bytes'])
                self.request(f"P2P_SERV_DISC_RESP {event['frequency']} {event['address']} "
                             f"{event['dialog']} {tlvs}")
                self.counts['responses_submitted'] += 1
                self.last_response_at[key] = self.clock()
                self.log.event('SD_RESPONSE_SUBMITTED', seq=message['seq'],
                               nonce=message['nonce'], tlv_bytes=len(tlvs) // 2,
                               delivery_confirmed=False)
            else:
                pending = self.pending
                if (not pending or transaction != pending['transaction'] or
                        message['seq'] != pending['seq'] or message['nonce'] != pending['nonce'] or
                        now - pending['started'] > self.settings['response_timeout_s']):
                    self.counts['unmatched_responses'] += 1
                    self.log.event('SD_RESPONSE_UNMATCHED', seq=message['seq'],
                                   nonce=message['nonce'])
                    continue
                rtt = (now - pending['started']) * 1000
                self.rtts.append(rtt)
                self.response_times.append(now)
                self.counts['matched_responses'] += 1
                self.log.event('SD_RESPONSE_MATCHED', peer=event['address'], rtt_ms=round(rtt, 3),
                               metadata=message, tlv_bytes=len(event['tlvs']) // 2)
                self._cancel('completed')
                self.next_send = self.clock() + self.settings['interval_s']

    def _cancel(self, reason):
        if not self.pending:
            return
        handle = self.pending['handle']
        try:
            self.request('P2P_SERV_DISC_CANCEL_REQ ' + handle)
            self.log.event('SD_QUERY_CANCELLED', handle=handle, reason=reason)
        except RuntimeError as exc:
            # A directed request may already have been removed after a response.
            self.log.event('SD_QUERY_CANCEL_REJECTED', handle=handle, reason=reason, error=str(exc))
            # The hostap control command returns FAIL for an absent query ID.
            # A negative/late SD response can remove it before our timeout too.
            if not str(exc).endswith('rejected: FAIL'):
                raise
        self.pending = None

    def tick(self):
        if not self.group:
            return
        now = self.clock()
        if self.pending and now - self.pending['started'] >= self.settings['response_timeout_s']:
            self.counts['response_timeouts'] += 1
            self.log.event('SD_RESPONSE_TIMEOUT', seq=self.pending['seq'],
                           nonce=self.pending['nonce'])
            self._cancel('timeout')
            self.next_send = self.clock() + self.settings['interval_s']
        if self.settings['initiate'] and self.peer and not self.pending and now >= self.next_send:
            self.seq += 1
            transaction = (self.seq - 1) % 255 + 1
            nonce = secrets.token_hex(8)
            message = self.message('request', self.seq, nonce)
            tlvs = encode_tlv(message, transaction, limit=self.settings['max_payload_bytes'])
            started = self.clock()
            self.counts['request_attempts'] += 1
            handle = self.request('P2P_SERV_DISC_REQ ' + self.peer + ' ' + tlvs)
            if not re.fullmatch(r'[0-9a-fA-F]{1,16}', handle) or int(handle, 16) == 0:
                raise RuntimeError('Invalid SD request handle: ' + handle[:80])
            self.pending = dict(seq=self.seq, nonce=nonce, transaction=transaction,
                                handle=handle, started=started)
            self.counts['requests_scheduled'] += 1
            self.log.event('SD_REQUEST_SCHEDULED', peer=self.peer, metadata=message,
                           handle=handle, transaction=transaction, tlv_bytes=len(tlvs) // 2,
                           delivery_confirmed=False)
        # Leave the active finite FIND running; do not restart it on every request.
        if self.clock() >= self.next_find:
            duration = 0 if self.settings['continuous_find'] else self.settings['find_window_s']
            command = 'P2P_FIND ' + str(duration)
            if self.settings['find_mode'] == 'social':
                command += ' type=social'
            self.request(command)
            self.counts['find_windows'] += 1
            self.log.event('SD_DISCOVERY_WINDOW', mode=self.settings['find_mode'],
                           requested_duration_s=duration)
            self.next_find = (float('inf') if self.settings['continuous_find'] else
                              self.clock() + self.settings['find_period_s'] + self.offset)

    def stats(self):
        age = self.clock() - self.response_times[-1] if self.response_times else None
        request_age = self.clock() - self.last_request_rx if self.last_request_rx is not None else None
        values = sorted(self.rtts)
        return {**{key: self.counts[key] for key in (
                    'request_attempts', 'requests_scheduled', 'unique_requests_received',
                    'responses_submitted', 'responses_suppressed', 'matched_responses', 'response_timeouts',
                    'duplicate_requests', 'unmatched_responses', 'malformed_events',
                    'invalid_messages', 'negative_status_events', 'unrecognized_peer_events',
                    'find_windows')},
                'pending_at_end': int(self.pending is not None),
                'peer_device_address': self.peer,
                'last_matched_response_age_s': round(age, 3) if age is not None else None,
                'last_unique_request_age_s': round(request_age, 3) if request_age is not None else None,
                'rtt_ms': {'median': round(statistics.median(values), 3) if values else None,
                           'p95': round(values[math.ceil(.95 * len(values)) - 1], 3) if values else None,
                           'max': round(max(values), 3) if values else None},
                'rtt_scope': 'request_submission_to_correlated_response_processing_including_discovery',
                'one_way_latency_measured': False}

    def passed(self):
        now = self.clock()
        received_recently = (self.counts['unique_requests_received'] >= self.settings['min_exchanges']
                             and self.last_request_rx is not None
                             and now - self.last_request_rx <= self.settings['max_silence_s'])
        if not self.settings['initiate']:
            return received_recently and self.counts['responses_submitted'] >= self.settings['min_exchanges']
        return (received_recently and len(self.response_times) >= self.settings['min_exchanges']
                and now - self.response_times[-1] <= self.settings['max_silence_s'])


def run_pilot(config, folder, manifest, log, private, control_dir, monitor,
              radio_events, stopping):
    """Reuse session ownership/restore; this branch never starts Network/IP."""
    from .session import _ifindex, _unit_running
    control = group_control = p2p_monitor = None
    # With a dedicated P2P-device, SD callbacks belong to that interface.
    # EXTERNAL is per-interface; setting it on wlan0 does not enable it there.
    p2p_interface = config['p2p_device']
    group = None
    started = None
    group_dead_since = None
    last_check = -float('inf')
    status, reason = 'failed', None
    group_info = None
    phase = 'sd_control_setup'
    checks = 0
    final_ready = False

    def request(command):
        nonlocal control
        if control is None:
            control = Control(control_dir, p2p_interface)
        try:
            reply = control.request(command, timeout=3)
            if not command.startswith('P2P_SERV_DISC_REQ ') and reply != 'OK':
                raise RuntimeError('Unexpected reply to ' + command.split()[0] + ': ' + reply[:120])
            return reply
        except Exception as exc:
            # A timed-out command may still have executed. Abort this pilot rather
            # than consume a late reply as a new request ID or silently retry it.
            log.event('SD_COMMAND_FAILED', command=command.split()[0],
                      interface=p2p_interface, error=str(exc))
            control.close()
            control = None
            raise

    exchange = Exchange(config, log, request)

    def health():
        nonlocal group_control, group_dead_since, checks
        if not group or _ifindex(group) != manifest['group_ifindex']:
            raise RuntimeError('Metadata GO interface disappeared or was replaced')
        info = run(['iw', 'dev', group, 'info'], timeout=5)
        if 'type P2P-GO' not in info:
            raise RuntimeError('Metadata interface is no longer P2P-GO')
        if re.search(r'^Station\s', run(['iw', 'dev', group, 'station', 'dump'], timeout=5), re.M):
            raise RuntimeError('Client associated during GO-GO-only metadata pilot')
        if run(['nmcli', '-g', 'GENERAL.NM-MANAGED', 'device', 'show', config['interface']]) != 'no':
            raise RuntimeError('NetworkManager reclaimed Wi-Fi during metadata pilot')
        if _unit_running(run(['systemctl', 'is-active', 'wpa_supplicant.service'], check=False)):
            raise RuntimeError('Shared supplicant restarted during metadata pilot')
        try:
            if group_control is None:
                group_control = Control(control_dir, group)
            if group_control.request('PING', timeout=2) != 'PONG':
                raise RuntimeError('Unexpected group PING reply')
            if group_dead_since is not None:
                log.event('GROUP_CONTROL_RECOVERED', after_s=time.monotonic() - group_dead_since)
            group_dead_since = None
            checks += 1
            log.event('METADATA_GROUP_HEALTH', interface=group, role='GO', stations=0,
                      ifindex=manifest['group_ifindex'])
            return True
        except (TimeoutError, RuntimeError, OSError) as exc:
            if group_control:
                group_control.close()
                group_control = None
            if group_dead_since is None:
                group_dead_since = time.monotonic()
            log.event('GROUP_CONTROL_PING_RETRY', error=str(exc))
            if time.monotonic() - group_dead_since > 12:
                raise RuntimeError('Metadata group control unresponsive for over 12 s') from exc
            return False

    try:
        log.event('METADATA_PILOT_START', peer_id=config['peer_id'],
                  claim_scope='two_autonomous_GOs_no_clients_no_IP_data',
                  local_boot=exchange.boot, settings=config['metadata'],
                  requested_frequency_mhz=config['frequency_mhz'])
        # SD REQ/RESP use wpa_msg_ctrl(), so stdout is not a substitute for
        # ATTACH on the P2P-device socket. Attach before enabling external SD.
        control = Control(control_dir, p2p_interface)
        if control.request('PING', timeout=3) != 'PONG':
            raise RuntimeError('P2P-device control did not return PONG')
        p2p_monitor = Control(control_dir, p2p_interface, monitor=True)
        log.event('SD_CONTROL_READY', command_interface=p2p_interface,
                  event_interface=p2p_interface)
        request('P2P_SERV_DISC_EXTERNAL 1')
        log.event('SD_EXTERNAL_READY', interface=p2p_interface)
        phase = 'metadata_group_formation'
        request('P2P_GROUP_ADD freq=' + str(config['frequency_mhz']))
        log.event('GROUP_CREATE_ACCEPTED', requested_frequency_mhz=config['frequency_mhz'])
        formation_deadline = min(manifest['deadline_mono'], time.monotonic() + config['join_timeout_s'])
        while time.monotonic() < manifest['deadline_mono'] and not stopping():
            if private.poll() is not None:
                raise RuntimeError('Private supplicant exited during metadata pilot')
            events = monitor.events() + p2p_monitor.events()
            while True:
                try:
                    events.append(radio_events.get_nowait())
                except queue.Empty:
                    break
            for raw in events:
                raw = normalize_event(raw)
                name = raw.split()[0] if raw else ''
                if name.startswith('P2P-SERV-DISC-'):
                    log.event('SD_CONTROL_EVENT', name=name, detail=safe_event(raw))
                # SD ctrl events are decoded without truncation. Other events are
                # retained here; duplicate stdout/monitor group-starts are harmless.
                if not name.startswith('P2P-SERV-DISC-'):
                    log.event('RADIO_EVENT', name=name, detail=safe_event(raw)[:900])
                if name == 'P2P-GROUP-STARTED':
                    parts = raw.split()
                    frequency = re.search(r'\bfreq=(\d+)', raw)
                    address = re.search(r'\bgo_dev_addr=(' + MAC + ')', raw)
                    if (len(parts) < 3 or parts[2] != 'GO' or not frequency or not address or
                            int(frequency.group(1)) != config['frequency_mhz']):
                        raise RuntimeError('Unexpected GO identity/role/frequency')
                    if group:
                        if parts[1] != group:
                            raise RuntimeError('Additional group created in metadata pilot')
                        continue
                    group = parts[1]
                    if group == config['interface'] or _ifindex(group) is None:
                        raise RuntimeError('Expected a separate live P2P group interface')
                    started = time.monotonic()
                    manifest['group'], manifest['group_ifindex'] = group, _ifindex(group)
                    atomic(folder / 'manifest.json', manifest)
                    group_info = (address.group(1).lower(), int(frequency.group(1)))
                    log.event('GROUP_STARTED', interface=group, role='GO',
                              frequency_mhz=group_info[1], go_device_address=group_info[0],
                              ifindex=manifest['group_ifindex'])
                if name == 'P2P-GROUP-REMOVED' and group and raw.split()[1:2] == [group]:
                    raise RuntimeError('Metadata GO group removed before runtime end')
                if name == 'AP-STA-CONNECTED':
                    raise RuntimeError('Association observed during GO-GO metadata test')
                if name == 'P2P-GROUP-FORMATION-FAILURE':
                    raise RuntimeError('Metadata GO group formation failed')
                exchange.handle(raw)
            if group and time.monotonic() - last_check >= 2:
                last_check = time.monotonic()
                if health() and exchange.group is None:
                    log.event('GROUP_CONTROL_READY', interface=group)
                    exchange.ready(*group_info)
                    phase = 'metadata_exchange'
            if exchange.group is None and time.monotonic() > formation_deadline:
                raise RuntimeError('Metadata GO/control not ready before join_timeout_s')
            exchange.tick()
            time.sleep(.05)
        final_ready = health() if group and not stopping() else False
        if final_ready and exchange.passed() and not stopping():
            status = 'passed'
        else:
            reason = ('Interrupted' if stopping() else
                      ('Need a live GO and enough recent unique requests and submitted responses'
                       if not config['metadata']['initiate'] else
                       'Need a live GO and enough recent unique requests AND matched responses'))
    except Exception as exc:
        reason = str(exc)
        log.event('EXPERIMENT_FAILED', phase=phase, error_type=type(exc).__name__, error=reason)
    finally:
        observed_end = time.monotonic()
        evidence = exchange.stats()
        # Outstanding queries at shutdown are censored, not silently counted as loss.
        if exchange.pending:
            log.event('SD_REQUEST_CENSORED', seq=exchange.pending['seq'])
        try:
            exchange._cancel('shutdown')
            if control:
                request('P2P_STOP_FIND')
                request('P2P_SERV_DISC_EXTERNAL 0')
        except Exception as exc:
            log.event('SD_CLEANUP_WARNING', error=str(exc))
        for item in (group_control, p2p_monitor, control):
            if item:
                item.close()
        atomic(folder / 'summary.json', {
            'status': status, 'acceptance': 'metadata_go_go', 'role': 'go',
            'sd_initiate': config['metadata']['initiate'],
            'run_id': config['run_id'], 'node_id': config['node_id'], 'peer_id': config['peer_id'],
            'group': group, 'group_identity': exchange.group, 'group_health_checks': checks,
            'go_observed_s': round(observed_end - started, 3) if started else 0,
            'local_go_verified_at_end': final_ready,
            'transport': 'p2p_service_discovery', 'ip_transport_used': False,
            'sd_control_interface': p2p_interface,
            'claim_scope': 'local_GO_retained_and_correlated_metadata_with_expected_peer',
            'requires_both_pi_logs': True, 'under_client_load_verified': False,
            'metadata': evidence, 'reason': reason, 'restore_verified': False})
        log.event('EXPERIMENT_END', status=status, reason=reason, metadata=evidence)
    return status == 'passed'
