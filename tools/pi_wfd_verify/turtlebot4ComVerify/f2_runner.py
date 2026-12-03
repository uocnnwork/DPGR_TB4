"""Bounded F2 GO-stays/client-rejoins runner; one private supplicant per session."""
import json
import hashlib
from pathlib import Path
import queue
import re
import time

from .control import Control, discovered_peer, peer_is_group_owner, safe_event
from .core import atomic
from .f2_strategy import classify_attempt
from .network import Network


def _rows(listing):
    return [row for row in listing.splitlines()[1:] if row.strip()]


class ProfileInventory:
    def __init__(self, parent, p2p):
        self.parent, self.p2p = parent, p2p

    def empty(self):
        # No SSID, PSK or profile content is written to the log.
        return not _rows(self.parent.request('LIST_NETWORKS')) and not _rows(
            self.p2p.request('LIST_NETWORKS'))

    def peer_cache_empty(self):
        # P2P_PEER FIRST is a control-socket command; p2p_peers belongs to wpa_cli.
        try:
            return not self.p2p.request('P2P_PEER FIRST').strip()
        except RuntimeError as exc:
            # An empty table replies FAIL. Other failures are not evidence of emptiness.
            if str(exc) == 'P2P_PEER rejected: FAIL':
                return True
            raise

    def peer_cached(self, address):
        try:
            return bool(self.p2p.request('P2P_PEER ' + address, timeout=2).strip())
        except RuntimeError as exc:
            if str(exc) == 'P2P_PEER rejected: FAIL':
                return False
            raise

    def persistent_profile(self):
        """Identify a sole P2P profile without returning SSID or credentials."""
        for interface, control in (('p2p_device', self.p2p), ('parent', self.parent)):
            found = []
            for row in _rows(control.request('LIST_NETWORKS')):
                columns = row.split('\t')
                if len(columns) >= 4 and '[P2P-PERSISTENT]' in columns[3]:
                    if not columns[0].isdigit():
                        raise RuntimeError('Invalid persistent profile network id')
                    found.append(columns[0])
            if len(found) > 1:
                raise RuntimeError('Multiple persistent P2P profiles on ' + interface)
            if found:
                return interface, found[0]
        raise RuntimeError('No persistent P2P profile on P2P-device or parent')


class Discovery:
    def __init__(self, command, mode, expected_name, frequency, search_delay_ms=None):
        self.command, self.mode, self.expected_name = command, mode, expected_name
        self.frequency, self.search_delay_ms = frequency, search_delay_ms

    def start(self, mode=None):
        mode = mode or self.mode
        parts = ['P2P_FIND']
        if mode == 'social':
            parts.append('type=social')
        elif mode == 'channel_hint':
            parts.append('freq=' + str(self.frequency))
        elif mode != 'full':
            raise ValueError('Unsupported F2 discovery mode at radio command')
        if self.search_delay_ms is not None:
            parts.append('delay=' + str(self.search_delay_ms))
        return self.command.request(' '.join(parts), timeout=3)

    def candidate(self, raw):
        peer = discovered_peer(raw)
        if peer and peer[1] == self.expected_name and peer_is_group_owner(raw):
            return peer[0]
        return None


class Join:
    def __init__(self, command):
        self.command = command

    def request(self, address):
        return self.command.request('P2P_CONNECT ' + address + ' pbc join', timeout=3)


class F2Session:
    def __init__(self, config, folder, manifest, log, command, parent_monitor,
                 p2p_command, p2p_monitor, radio_events, process, stopped,
                 control_factory=Control, clock=time.monotonic, pause=time.sleep,
                 ifindex=None, network_factory=Network):
        self.config, self.strategy = config, config['strategy']
        self.folder, self.manifest, self.log = Path(folder), manifest, log
        self.command, self.p2p_command = command, p2p_command
        self.monitors = (parent_monitor, p2p_monitor)
        self.radio_events, self.process, self.stopped = radio_events, process, stopped
        self.control_factory, self.clock, self.pause = control_factory, clock, pause
        if ifindex is None:
            from .session import _ifindex
            ifindex = _ifindex
        self.ifindex = ifindex
        self.network_factory = network_factory
        self.control_dir = manifest['control_dir']
        self.deadline = manifest['deadline_mono']
        self.network = None
        self.group_control = None
        self.group = None
        self.group_role = None
        self.peer_address = None
        self.peer_observed_mono = None
        self.attempts = []
        self.seen_events = {}
        self.pending_events = []
        self.expected_go_remove = False
        self.station_disconnected = False
        self.rf_loss_observed = False
        self.negotiation_observed = False
        self.wps_observed = 0
        self.persistent_group_observed = False
        self.discovery = Discovery(command, self.strategy['discovery'],
                                   'TCV-' + hashlib.sha256(config['run_id'].encode()).hexdigest()[:8] +
                                   '-' + hashlib.sha256(config['peer_id'].encode()).hexdigest()[:8],
                                   config['frequency_mhz'], self.strategy.get('search_delay_ms'))
        self.join = Join(command)
        self.profiles = ProfileInventory(command, p2p_command)

    def _events(self):
        result = []
        for monitor in self.monitors:
            result.extend(monitor.events())
        while True:
            try:
                result.append(self.radio_events.get_nowait())
            except queue.Empty:
                return result

    def _check(self):
        if self.stopped():
            raise RuntimeError('F2 worker interrupted')
        if self.process.poll() is not None:
            raise RuntimeError('Private supplicant exited in F2 session')
        if self.clock() >= self.deadline:
            raise TimeoutError('F2 absolute runtime deadline reached')

    def _wait(self, predicate, deadline, phase):
        while self.clock() < min(deadline, self.deadline):
            self._check()
            events = self.pending_events + self._events()
            self.pending_events = []
            for event_index, raw in enumerate(events):
                if self.seen_events.get(raw, -1e9) > self.clock() - .5:
                    continue
                self.seen_events[raw] = self.clock()
                name = raw.split()[0] if raw else ''
                if name in ('P2P-GROUP-STARTED', 'P2P-GROUP-REMOVED',
                            'P2P-DEVICE-FOUND', 'P2P-GROUP-FORMATION-FAILURE',
                            'AP-STA-CONNECTED', 'AP-STA-DISCONNECTED',
                            'P2P-GO-NEG-SUCCESS', 'P2P-GO-NEG-FAILURE',
                            'P2P-INVITATION-RESULT', 'P2P-INVITATION-RECEIVED',
                            'WPS-STARTED', 'WPS-SUCCESS', 'WPS-FAIL',
                            'P2P-PROV-DISC-PBC-REQ', 'P2P-PROV-DISC-PBC-RESP'):
                    self.log.event('RADIO_OBSERVED', name=name, detail=safe_event(raw)[:400],
                                   source='f2_monitor_or_stdout')
                if name == 'P2P-GO-NEG-SUCCESS':
                    self.negotiation_observed = True
                if name in ('P2P-GO-NEG-FAILURE', 'WPS-FAIL'):
                    raise RuntimeError('F3 negotiation/provisioning failed: ' + safe_event(raw)[:200])
                if name.startswith('WPS-'):
                    self.wps_observed += 1
                if name == 'AP-STA-DISCONNECTED' and self.config['role'] == 'go':
                    self.station_disconnected = True
                if name == 'P2P-INVITATION-RESULT' and 'status=0' not in raw:
                    raise RuntimeError('F3 invitation rejected: ' + safe_event(raw)[:200])
                peer = discovered_peer(raw) if name == 'P2P-DEVICE-FOUND' else None
                if peer and peer[1] == self.discovery.expected_name:
                    self.peer_address = peer[0]
                    self.peer_observed_mono = self.clock()
                if name == 'P2P-PROV-DISC-PBC-REQ' and self.config['role'] == 'go':
                    parts = raw.split()
                    if len(parts) > 1 and re.fullmatch(r'[0-9a-fA-F:]{17}', parts[1]):
                        self.peer_address = parts[1].lower()
                if name == 'P2P-GROUP-STARTED':
                    parts = raw.split()
                    if len(parts) >= 3:
                        self.group, self.group_role = parts[1:3]
                        if self.group == self.config['interface']:
                            raise RuntimeError('F2 group on management interface is unsupported')
                        if self.group_role.lower() != self.config['role']:
                            raise RuntimeError('F2 unexpected group role')
                        frequency = re.search(r'\bfreq=(\d+)', raw)
                        if not frequency or int(frequency.group(1)) != self.config['frequency_mhz']:
                            raise RuntimeError('F2 group on unexpected frequency')
                        self.manifest['group'] = self.group
                        self.manifest['group_ifindex'] = self.ifindex(self.group)
                        self.persistent_group_observed = '[PERSISTENT]' in raw
                        atomic(self.folder / 'manifest.json', self.manifest)
                        self.log.event('GROUP_STARTED', interface=self.group,
                                       role=self.group_role, ifindex=self.manifest['group_ifindex'])
                if name == 'P2P-GROUP-FORMATION-FAILURE':
                    raise RuntimeError('F2 group formation failed: ' + safe_event(raw)[:200])
                if name == 'P2P-GROUP-REMOVED' and self.group and raw.split()[1] == self.group:
                    if self.config['role'] == 'go' and not self.expected_go_remove:
                        raise RuntimeError('F2 GO group removed unexpectedly')
                    self.group = None
                candidate = self.discovery.candidate(raw) if name == 'P2P-DEVICE-FOUND' else None
                if candidate:
                    self.peer_address = candidate
                    self.peer_observed_mono = self.clock()
                if predicate(raw, candidate):
                    # A monitor batch can contain the group event followed by
                    # negotiation/profile evidence. Do not drop its tail when
                    # the current wait condition becomes true mid-batch.
                    self.pending_events = events[event_index + 1:]
                    return raw
            if predicate('', None):
                return ''
            if self.network:
                self.network.tick()
            self.pause(.05)
        raise TimeoutError('F2 ' + phase + ' timeout')

    def _group_control(self, deadline):
        def ready(_raw, _candidate):
            if not self.group or self.ifindex(self.group) is None:
                return False
            trial = None
            try:
                trial = self.control_factory(self.control_dir, self.group)
                if trial.request('PING') == 'PONG':
                    self.group_control = trial
                    return True
            except (OSError, RuntimeError, TimeoutError):
                pass
            if trial:
                trial.close()
            return False
        self._wait(ready, deadline, 'group control')
        self.manifest['group_ifindex'] = self.ifindex(self.group)
        atomic(self.folder / 'manifest.json', self.manifest)
        self.log.event('GROUP_CONTROL_READY', interface=self.group)

    def _data_ready(self, deadline, baseline, previous_epoch=None):
        first_new = None
        def ready(_raw, _candidate):
            nonlocal first_new
            count = self.network.received if self.config['role'] == 'go' else self.network.acks
            new_peer_epoch = (self.config['role'] != 'go' or
                              getattr(self.network, 'peer_probe_epoch', None) not in
                              (None, previous_epoch))
            if count > baseline and new_peer_epoch and first_new is None:
                first_new = self.network.last_delivery
            return count > baseline and new_peer_epoch and self.network.passed()
        self._wait(ready, deadline, 'stable application data')
        return first_new

    def _remove_client_group(self, deadline):
        old_group = self.group
        self.network.stop()
        self.network = None
        if self.group_control:
            self.group_control.close()
            self.group_control = None
        self.log.event('F2_GROUP_REMOVE_REQUESTED', interface=old_group)
        try:
            self.command.request('P2P_GROUP_REMOVE ' + old_group, timeout=3)
        except TimeoutError:
            self.log.event('F2_GROUP_REMOVE_REPLY_TIMEOUT', interface=old_group)
            self._replace_command()
        self._wait(lambda _raw, _candidate: self.ifindex(old_group) is None,
                   deadline, 'client group removal')
        self.group = None
        self.manifest['group'] = self.manifest['group_ifindex'] = None
        atomic(self.folder / 'manifest.json', self.manifest)
        self.log.event('F2_GROUP_REMOVED', interface=old_group)
        if self.peer_address:
            self.log.event('F2_PEER_CACHE_CHECK', stage='after_remove',
                           peer=self.peer_address,
                           cached=self.profiles.peer_cached(self.peer_address))
        if self.strategy.get('cache_action') == 'flush_after_first':
            self.log.event('F4_CACHE_FLUSH_REQUESTED', stage='after_remove')
            self.p2p_command.request('P2P_FLUSH', timeout=3)
            # An event queued before the flush is not fresh discovery evidence.
            self.pending_events.clear()
            self._events()
            if not self.profiles.peer_cache_empty():
                raise RuntimeError('P2P peer cache remained after controlled flush')
            self.log.event('F4_CACHE_FLUSH_VERIFIED', stage='after_remove')

    def _replace_command(self):
        self.command.close()
        self.command = self.control_factory(self.control_dir, self.config['interface'])
        self.discovery.command = self.command
        self.join.command = self.command
        self.profiles.parent = self.command
        self.log.event('F2_CONTROL_SOCKET_REOPENED', interface=self.config['interface'])

    def _cold_inventory(self):
        if not self.profiles.empty():
            raise RuntimeError('Cold trial requires empty in-memory parent and P2P profiles')
        self.p2p_command.request('P2P_FLUSH', timeout=3)
        if not self.profiles.peer_cache_empty():
            raise RuntimeError('Cold trial requires empty P2P peer cache')
        self.log.event('F2_COLD_PROFILE_VERIFIED', interfaces=[self.config['interface'],
                                                               self.config['p2p_device']])
        self.log.event('F2_COLD_PEER_CACHE_VERIFIED', interface=self.config['p2p_device'])

    def _start_go(self, deadline, persistent=False):
        self.log.event('F2_GO_CREATE_REQUESTED', control_interface=self.config['interface'])
        command = ('P2P_GROUP_ADD ' + ('persistent ' if persistent else '') +
                   'freq=' + str(self.config['frequency_mhz']))
        try:
            self.command.request(command, timeout=3)
            self.log.event('F2_GO_CREATE_ACCEPTED', control_interface=self.config['interface'])
        except TimeoutError:
            self.log.event('F2_GO_CREATE_REPLY_TIMEOUT')
            self._replace_command()
        self._wait(lambda _raw, _candidate: self.group is not None,
                   deadline, 'GO group creation')
        self._group_control(deadline)
        self.network = self.network_factory(self.config, self.folder, self.log)
        self.network.start(self.group)

    def _record_attempt(self, index, route, begin, status='passed', **extra):
        result = {'index': index, 'route': route, 'status': status,
                  'elapsed_s': round(self.clock()-begin, 6), **extra}
        self.log.event('F2_ATTEMPT_END', **result)
        self.attempts.append(result)
        return result

    def _run_negotiated(self):
        """Cold negotiation with a discoverable GO and explicit PBC PD.

        The GO first authorizes the discovered client. Only the client then
        initiates negotiation. This avoids symmetric FIND schedules in which
        both radios can miss each other until the attempt deadline.
        """
        slot = self.manifest['start_mono']
        until = min(slot + self.strategy['attempt_timeout_s'], self.deadline)
        self._wait(lambda _raw, _candidate: self.clock() >= slot, until, 'scheduled slot')
        route = 'negotiated_go' if self.config['role'] == 'go' else 'negotiated_client'
        self.log.event('F2_ATTEMPT_START', index=0, route=route, strategy=self.strategy)
        begin = self.clock()
        try:
            if self.config['role'] == 'go':
                self.command.request('P2P_LISTEN', timeout=3)
                self.log.event('F3_NEGOTIATION_LISTEN_START')
                self._wait(lambda _raw, _candidate: self.peer_address is not None,
                           until, 'client provision discovery')
                intent = 15
                command = ('P2P_CONNECT ' + self.peer_address + ' pbc auth go_intent=15'
                           ' freq=' + str(self.config['frequency_mhz']))
            else:
                self.discovery.start('social')
                self.log.event('F2_DISCOVERY_START', index=0, mode='social')
                self._wait(lambda _raw, _candidate: self.peer_address is not None,
                           until, 'negotiation GO discovery')
                self.log.event('F3_PROVISION_DISCOVERY_REQUESTED', peer=self.peer_address)
                try:
                    self.command.request('P2P_PROV_DISC ' + self.peer_address + ' pbc', timeout=3)
                    self.log.event('F3_PROVISION_DISCOVERY_COMMAND_ACCEPTED')
                except TimeoutError:
                    self.log.event('F3_PROVISION_DISCOVERY_REPLY_TIMEOUT')
                    self._replace_command()
                self._wait(lambda raw, _candidate: raw.startswith('P2P-PROV-DISC-PBC-RESP '),
                           until, 'provision discovery response')
                pd_ready = self.clock()
                # The remote GO needs a short window to process the request
                # and register its PBC authorization before our initiation.
                self._wait(lambda _raw, _candidate: self.clock() >= pd_ready + 5,
                           until, 'GO authorization guard')
                intent = 0
                command = ('P2P_CONNECT ' + self.peer_address + ' pbc go_intent=0'
                           ' freq=' + str(self.config['frequency_mhz']))
            self.log.event('F3_GO_NEGOTIATION_REQUESTED', peer=self.peer_address,
                           role=self.config['role'], go_intent=intent)
            try:
                self.command.request(command, timeout=3)
                self.log.event('F3_GO_NEGOTIATION_COMMAND_ACCEPTED', role=self.config['role'])
            except TimeoutError:
                self.log.event('F3_GO_NEGOTIATION_REPLY_TIMEOUT', role=self.config['role'])
                self._replace_command()
            self._wait(lambda _raw, _candidate: self.group is not None,
                       until, 'negotiated group')
            self._group_control(until)
            self.network = self.network_factory(self.config, self.folder, self.log)
            self.network.start(self.group)
            self._data_ready(until, 0)
            self._record_attempt(0, route, begin, group=self.group,
                                 address=self.network.address,
                                 addressing=self.strategy['addressing'],
                                 negotiation_observed=self.negotiation_observed)
            self._wait(lambda _raw, _candidate: self.clock() >=
                       slot + self.strategy['slot_s'], self.deadline,
                       'negotiation post-attempt hold')
        except Exception as exc:
            self._record_attempt(0, route, begin, status='failed', error=str(exc),
                                 negotiation_observed=self.negotiation_observed)
            raise

    def _run_live_go_profile(self):
        """Rejoin an enrolled client to the same still-running GO group."""
        start = self.manifest['start_mono']
        rejoin_method = self.strategy.get('rejoin_method', 'invite')
        self.command.request('SET persistent_reconnect 1')
        self.p2p_command.request('SET persistent_reconnect 1')
        if self.config['role'] == 'go':
            self._start_go(start + self.strategy['slot_s'], persistent=True)
        for index in range(2):
            slot = start + index * self.strategy['slot_s']
            until = min(slot + self.strategy['attempt_timeout_s'], self.deadline)
            refresh_s = self.strategy.get('peer_refresh_before_rejoin_s', 0)
            if index == 1 and refresh_s and self.config['role'] == 'client':
                self._wait(lambda _raw, _candidate: self.clock() >= slot - refresh_s,
                           until, 'B3 peer refresh slot')
                self.log.event('F4_B3_PEER_REFRESH_START',
                               relative_to_slot_s=round(self.clock() - slot, 6))
                self.discovery.start(mode='channel_hint')
                self._wait(lambda _raw, candidate: candidate is not None,
                           slot, 'B3 peer refresh discovery')
                try:
                    self.command.request('P2P_STOP_FIND', timeout=3)
                    self.log.event('F4_B3_PEER_REFRESH_STOP_ACCEPTED')
                except TimeoutError:
                    # The radio can finish discovery while the parent control
                    # socket has not replied. A timed-out reply does not prove
                    # STOP_FIND failed; reopen before issuing another command.
                    self.log.event('F4_B3_PEER_REFRESH_STOP_REPLY_TIMEOUT')
                    self._replace_command()
                    if self.command.request('PING', timeout=2) != 'PONG':
                        raise RuntimeError('B3 parent control not responsive after scan')
                cached = bool(self.peer_address and self.profiles.peer_cached(
                    self.peer_address))
                self.log.event('F4_B3_PEER_REFRESH_OBSERVED',
                               peer=self.peer_address, cached=cached,
                               relative_to_slot_s=round(self.clock() - slot, 6))
                if not cached:
                    raise RuntimeError('B3 peer refresh did not populate GO cache')
                if rejoin_method == 'invite':
                    self.command.request('P2P_LISTEN', timeout=3)
                    self.log.event('F4_B3_INVITE_LISTEN_REARMED')
            if index == 1 and rejoin_method == 'pbc_join' and self.config['role'] == 'go':
                # Arm PBC just before the client slot so a client command at
                # the slot cannot race a GO that has not opened its WPS window.
                self._wait(lambda _raw, _candidate: self.clock() >= slot - 5,
                           until, 'PBC rejoin pre-arm')
                self.group_control.request('WPS_PBC', timeout=3)
                self.log.event('F4_B3_PBC_PREARMED', relative_to_slot_s=round(
                    self.clock() - slot, 6))
            self._wait(lambda _raw, _candidate: self.clock() >= slot, until, 'profile slot')
            route = ('persistent_enrolment' if index == 0 else
                     'live_go_profile_invitation' if rejoin_method == 'invite' else
                     'live_go_profile_pbc_join')
            self.log.event('F2_ATTEMPT_START', index=index, route=route,
                           strategy=self.strategy)
            begin = self.clock()
            wps_before = self.wps_observed
            try:
                if index == 0:
                    if self.config['role'] == 'go':
                        self.group_control.request('WPS_PBC', timeout=3)
                        self.log.event('F2_WPS_PBC_ARMED', index=0)
                        self._data_ready(until, self.network.received,
                                         self.network.peer_probe_epoch)
                    else:
                        self.discovery.start()
                        self.log.event('F2_DISCOVERY_START', index=0,
                                       mode=self.strategy['discovery'])
                        self._wait(lambda _raw, candidate: candidate is not None,
                                   until, 'initial persistent peer discovery')
                        self.log.event('F2_JOIN_REQUESTED', index=0, peer=self.peer_address)
                        try:
                            self.command.request('P2P_CONNECT ' + self.peer_address +
                                                 ' pbc persistent join freq=' +
                                                 str(self.config['frequency_mhz']), timeout=3)
                            self.log.event('F2_JOIN_COMMAND_ACCEPTED', index=0)
                        except TimeoutError:
                            self.log.event('F2_JOIN_REPLY_TIMEOUT', index=0)
                            self._replace_command()
                        self._wait(lambda _raw, _candidate: self.group is not None,
                                   until, 'initial persistent client group')
                        self._group_control(until)
                        self.network = self.network_factory(self.config, self.folder, self.log)
                        self.network.start(self.group)
                        self._data_ready(until, 0)
                    profile_interface, profile_id = self.profiles.persistent_profile()
                    self.log.event('F3_PERSISTENT_PROFILE_READY',
                                   control_interface=profile_interface,
                                   network_id=profile_id)
                    previous = self.network.last_delivery or None
                    self._record_attempt(index, route, begin, group=self.group,
                                         address=self.network.address,
                                         group_ifindex=self.ifindex(self.group),
                                         profile_present=True)
                    if self.config['role'] == 'client':
                        defer = self.strategy.get('defer_client_remove_before_rejoin_s', 0)
                        if defer:
                            target = start + self.strategy['slot_s'] - defer
                            self._wait(lambda _raw, _candidate: self.clock() >= target,
                                       start + self.strategy['slot_s'],
                                       'deferred client removal')
                            self.log.event('F4_B3_DEFERRED_REMOVE_START',
                                           relative_to_slot_s=round(
                                               self.clock() - start -
                                               self.strategy['slot_s'], 6))
                        # Keep the final delivery observed while the old group
                        # was still usable, including probes during the wait.
                        previous = self.network.last_delivery or previous
                        self._remove_client_group(min(slot + self.strategy['slot_s'],
                                                      self.deadline))
                        self.persistent_group_observed = False
                        if not self.peer_address:
                            raise RuntimeError('Initial GO device address was not learned')
                        if rejoin_method == 'invite':
                            # An invitation into a running group needs explicit peer
                            # authorization even when a persistent profile exists.
                            self.command.request('P2P_CONNECT ' + self.peer_address +
                                                 ' pbc auth join', timeout=3)
                            self.log.event('F3_ACTIVE_GO_INVITATION_AUTHORIZED',
                                           peer=self.peer_address)
                            self.command.request('P2P_LISTEN', timeout=3)
                            self.log.event('F3_PROFILE_CLIENT_LISTENING')
                else:
                    profile_interface, profile_id = self.profiles.persistent_profile()
                    if self.config['role'] == 'go':
                        if rejoin_method == 'invite':
                            if not self.peer_address:
                                raise RuntimeError('GO did not observe client P2P device address')
                            self.log.event('F3_INVITE_REQUESTED', peer=self.peer_address,
                                           control_interface=self.config['interface'])
                            try:
                                self.command.request('P2P_INVITE group=' + self.group +
                                                     ' peer=' + self.peer_address, timeout=3)
                                self.log.event('F3_INVITE_COMMAND_ACCEPTED', peer=self.peer_address)
                            except TimeoutError:
                                self.log.event('F3_INVITE_REPLY_TIMEOUT', peer=self.peer_address)
                                self._replace_command()
                        new_delivery = self._data_ready(until, self.network.received,
                                                        self.network.peer_probe_epoch)
                    else:
                        if self.group is not None:
                            raise RuntimeError('Client rejoined before B3 scheduled command')
                        if rejoin_method == 'pbc_join':
                            cached = bool(self.peer_address and self.profiles.peer_cached(
                                self.peer_address))
                            self.log.event('F4_B3_PEER_CACHE_CHECK', cached=cached,
                                           peer=self.peer_address)
                            if not cached:
                                raise RuntimeError('B3 PBC rejoin requires cached GO identity')
                            self.log.event('F4_B3_DIRECT_PBC_REQUESTED',
                                           peer=self.peer_address)
                            try:
                                self.command.request('P2P_CONNECT ' + self.peer_address +
                                                     ' pbc join', timeout=3)
                                self.log.event('F4_B3_DIRECT_PBC_ACCEPTED',
                                               peer=self.peer_address)
                            except TimeoutError:
                                self.log.event('F4_B3_DIRECT_PBC_REPLY_TIMEOUT',
                                               peer=self.peer_address)
                                self._replace_command()
                        self._wait(lambda _raw, _candidate: self.group is not None,
                                   until, 'invited client group')
                        if rejoin_method == 'invite' and not self.persistent_group_observed:
                            raise RuntimeError('Invited group lacked persistent marker')
                        self._group_control(until)
                        self.network = self.network_factory(self.config, self.folder, self.log)
                        self.network.start(self.group)
                        new_delivery = self._data_ready(until, 0)
                    self._record_attempt(index, route, begin, group=self.group,
                                         address=self.network.address,
                                         group_ifindex=self.ifindex(self.group),
                                         profile_present=True,
                                         rejoin_method=rejoin_method,
                                         persistent_group_observed=self.persistent_group_observed,
                                         wps_event_observed=self.wps_observed > wps_before,
                                         no_wps_frame_confirmed=False,
                                         blackout_s=(round(new_delivery - previous, 6)
                                                     if previous and new_delivery else None))
            except Exception as exc:
                if not self.attempts or self.attempts[-1]['index'] != index:
                    self._record_attempt(index, route, begin, status='failed', error=str(exc))
                raise
        self._wait(lambda _raw, _candidate: self.clock() >= start + 2*self.strategy['slot_s'],
                   self.deadline, 'profile post-attempt hold')

    def run(self):
        self._cold_inventory()
        if self.strategy['group_lifecycle'] == 'negotiated':
            return self._run_negotiated()
        if self.strategy['credentials'] == 'persistent_reuse':
            return self._run_live_go_profile()
        start = self.manifest['start_mono']
        client_offset = self.strategy.get('client_start_offset_s', 0)
        go_lead = self.strategy.get('go_prepare_lead_s', 0)
        prepared_go = bool(client_offset and self.config['role'] == 'go')
        if self.config['role'] == 'go':
            if prepared_go:
                go_start = start + client_offset - go_lead
                self._wait(lambda _raw, _candidate: self.clock() >= go_start,
                           min(start + client_offset + self.strategy['attempt_timeout_s'],
                               self.deadline), 'scheduled GO preparation')
                self.log.event('F4_GO_PREPARATION_START',
                               lead_s=go_lead, client_offset_s=client_offset)
            go_deadline = (start + client_offset + self.strategy['attempt_timeout_s']
                           if prepared_go else start + self.strategy['slot_s'])
            self._start_go(min(go_deadline, self.deadline))
            if prepared_go:
                self.group_control.request('WPS_PBC', timeout=3)
                self.log.event('F2_WPS_PBC_ARMED', index=0)
                self.log.event('F4_GO_READY', lead_s=go_lead,
                               client_offset_s=client_offset,
                               relative_to_client_s=round(self.clock() -
                                                          (start + client_offset), 6))
        for index in range(self.strategy['attempts']):
            slot = start + client_offset + index * self.strategy['slot_s']
            until = min(slot + self.strategy['attempt_timeout_s'], self.deadline)
            if (index and self.strategy['failure_trigger'] == 'go_group_remove' and
                    self.config['role'] == 'go'):
                self._start_go(until)
            self._wait(lambda _raw, _candidate: self.clock() >= slot, until, 'scheduled slot')
            peer_cached = True
            cache_reason = None
            if index and self.config['role'] == 'client':
                if not self.profiles.empty():
                    raise RuntimeError('F2 profile appeared; WPS-only route is not valid')
                if not self.peer_address:
                    raise RuntimeError('F2 previous GO identity absent')
                present = self.profiles.peer_cached(self.peer_address)
                age = (self.clock() - self.peer_observed_mono
                       if self.peer_observed_mono is not None else None)
                if not present:
                    cache_reason = 'miss'
                elif (self.strategy['discovery'] == 'direct_cached' and
                      (age is None or age > self.strategy.get('cache_max_age_s', 60))):
                    cache_reason = 'stale'
                elif (self.strategy['discovery'] == 'direct_cached' and
                      self.strategy['failure_trigger'] != 'client_group_remove'):
                    # A restarted GO has a new group epoch even if P2P_PEER
                    # still knows its device address.
                    cache_reason = 'go_recreated'
                peer_cached = present and cache_reason is None
                self.log.event('F2_PEER_CACHE_CHECK', stage='before_attempt',
                               peer=self.peer_address, cached=present,
                               age_s=round(age, 3) if age is not None else None,
                               max_age_s=self.strategy.get('cache_max_age_s'),
                               usable=peer_cached, reason=cache_reason)
                cache_event = {'stale': 'F2_WARM_CACHE_STALE',
                               'go_recreated': 'F2_WARM_CACHE_INVALIDATED',
                               'miss': 'F2_WARM_CACHE_MISS'}.get(
                                   cache_reason, 'F2_WARM_CACHE_VERIFIED')
                self.log.event(cache_event, peer=self.peer_address)
            route = classify_attempt(index, self.config['role'], peer_cached=peer_cached)
            if cache_reason == 'stale':
                route = 'stale_peer_cache_wps_repeated'
            if index and self.strategy['failure_trigger'] == 'go_group_remove':
                route = ('recreated_go_wps' if self.config['role'] == 'go' else
                         'client_after_announced_go_removal_wps')
            if index and self.strategy['failure_trigger'] == 'external_rf_loss':
                route = 'after_external_rf_loss_wps'
            self.log.event('F2_ATTEMPT_START', index=index, route=route,
                           strategy=self.strategy, slot_s=round(slot-start, 3))
            begin = self.clock()
            try:
                if self.config['role'] == 'go':
                    if not prepared_go:
                        self.group_control.request('WPS_PBC', timeout=3)
                        self.log.event('F2_WPS_PBC_ARMED', index=index)
                    baseline = self.network.received
                    previous_epoch = getattr(self.network, 'peer_probe_epoch', None)
                    self._data_ready(until, baseline, previous_epoch)
                else:
                    direct = (index > 0 and peer_cached and
                              self.strategy['discovery'] == 'direct_cached')
                    fallback = {'miss': 'full_cache_miss_fallback',
                                'stale': 'full_cache_stale_fallback',
                                'go_recreated': 'full_go_recreated_fallback'}
                    discovery_path = ('direct_cached' if direct else
                                      fallback[cache_reason]
                                      if index > 0 and
                                      self.strategy['discovery'] == 'direct_cached' else
                                      'full' if self.strategy['discovery'] == 'direct_cached'
                                      else self.strategy['discovery'])
                    if direct:
                        self.log.event('F2_DISCOVERY_SKIPPED', index=index,
                                       peer=self.peer_address, reason='validated_peer_cache')
                    else:
                        radio_mode = ('full' if self.strategy['discovery'] == 'direct_cached'
                                      else self.strategy['discovery'])
                        self.discovery.start(radio_mode)
                        self.log.event('F2_DISCOVERY_START', index=index,
                                       mode=radio_mode, discovery_path=discovery_path)
                        self._wait(lambda _raw, candidate: candidate is not None,
                                   until, 'peer discovery')
                    self.log.event('F2_JOIN_REQUESTED', index=index, peer=self.peer_address)
                    try:
                        self.join.request(self.peer_address)
                        self.log.event('F2_JOIN_COMMAND_ACCEPTED', index=index,
                                       peer=self.peer_address)
                    except TimeoutError:
                        self.log.event('F2_JOIN_REPLY_TIMEOUT', index=index)
                        self._replace_command()
                    self._wait(lambda _raw, _candidate: self.group is not None,
                               until, 'client group')
                    self._group_control(until)
                    self.network = self.network_factory(self.config, self.folder, self.log)
                    self.network.start(self.group)
                    self._data_ready(until, 0)
                data_ready_elapsed = round(self.clock()-begin, 6)
                group_at_data = self.group
                address_at_data = self.network.address
                if index == 0 and self.strategy['failure_trigger'] == 'external_rf_loss':
                    # The operator must attenuate/move the radio and return it
                    # before slot 2. A software remove is never counted as RF loss.
                    old_group = self.group
                    self.station_disconnected = False
                    self.log.event('F3_RF_LOSS_OBSERVATION_ARMED',
                                   role=self.config['role'], interface=old_group)
                    loss_deadline = min(slot + self.strategy['slot_s'], self.deadline)
                    if self.config['role'] == 'go':
                        self._wait(lambda _raw, _candidate: self.station_disconnected,
                                   loss_deadline, 'external RF station loss')
                        if self.ifindex(old_group) is None:
                            raise RuntimeError('GO group disappeared; cannot classify as client RF loss')
                    else:
                        self._wait(lambda _raw, _candidate: self.ifindex(old_group) is None,
                                   loss_deadline, 'external RF client group loss')
                        self.network.stop()
                        self.network = None
                        self.group_control.close()
                        self.group_control = None
                        self.group = None
                        self.manifest['group'] = self.manifest['group_ifindex'] = None
                        atomic(self.folder / 'manifest.json', self.manifest)
                    self.rf_loss_observed = True
                    self.log.event('F3_RF_LOSS_OBSERVED', role=self.config['role'],
                                   interface=old_group)
                if self.config['role'] == 'client' and index + 1 < self.strategy['attempts']:
                    if self.strategy['failure_trigger'] == 'external_rf_loss':
                        pass  # Already lost by external radio condition.
                    elif self.strategy['failure_trigger'] == 'go_group_remove':
                        # The removal event may arrive during the guard wait and
                        # clear self.group before we start waiting for disappearance.
                        old_group = group_at_data
                        self._wait(lambda _raw, _candidate: self.clock() >= slot +
                                   self.strategy['attempt_timeout_s'] - 5,
                                   min(slot + self.strategy['slot_s'], self.deadline),
                                   'announced GO removal guard')
                        self._wait(lambda _raw, _candidate: self.ifindex(old_group) is None,
                                   min(slot + self.strategy['slot_s'], self.deadline),
                                   'announced GO removal')
                        self.network.stop()
                        self.network = None
                        self.group_control.close()
                        self.group_control = None
                        self.group = None
                        self.manifest['group'] = self.manifest['group_ifindex'] = None
                        atomic(self.folder / 'manifest.json', self.manifest)
                        self.log.event('F3_GO_REMOVAL_OBSERVED', interface=old_group)
                    else:
                        self._remove_client_group(min(slot + self.strategy['slot_s'], self.deadline))
                if (self.config['role'] == 'go' and index + 1 < self.strategy['attempts']
                        and self.strategy['failure_trigger'] == 'go_group_remove'):
                    self._wait(lambda _raw, _candidate: self.clock() >= slot +
                               self.strategy['attempt_timeout_s'] - 5,
                               min(slot + self.strategy['slot_s'], self.deadline),
                               'GO removal guard')
                    old_group = self.group
                    self.network.stop()
                    self.network = None
                    self.group_control.close()
                    self.group_control = None
                    self.expected_go_remove = True
                    self.log.event('F3_GO_REMOVE_REQUESTED', interface=old_group)
                    try:
                        self.command.request('P2P_GROUP_REMOVE ' + old_group, timeout=3)
                    except TimeoutError:
                        self.log.event('F3_GO_REMOVE_REPLY_TIMEOUT', interface=old_group)
                        self._replace_command()
                    self._wait(lambda _raw, _candidate: self.ifindex(old_group) is None,
                               min(slot + self.strategy['slot_s'], self.deadline),
                               'GO group removal')
                    self.expected_go_remove = False
                    self.group = None
                    self.manifest['group'] = self.manifest['group_ifindex'] = None
                    atomic(self.folder / 'manifest.json', self.manifest)
                    self.log.event('F3_GO_REMOVED', interface=old_group)
                result = {'index': index, 'route': route, 'status': 'passed',
                          'elapsed_s': data_ready_elapsed, 'group': group_at_data,
                          'address': address_at_data,
                          'addressing': self.strategy['addressing']}
                if self.config['role'] == 'client':
                    result['discovery_path'] = discovery_path
                self.log.event('F2_ATTEMPT_END', **result)
                self.attempts.append(result)
            except Exception as exc:
                result = {'index': index, 'route': route, 'status': 'failed',
                          'elapsed_s': round(self.clock()-begin, 6), 'error': str(exc)}
                self.attempts.append(result)
                self.log.event('F2_ATTEMPT_END', **result)
                raise
        # Keep both sides alive for the same declared slot horizon. Otherwise
        # the GO may tear down immediately after ACKing the final stable probe
        # while the client is still validating its own final ACK.
        hold_until = start + client_offset + self.strategy['attempts'] * self.strategy['slot_s']
        self.log.event('F2_POST_ATTEMPT_HOLD', until_slot_s=round(hold_until-start, 3))
        self._wait(lambda _raw, _candidate: self.clock() >= hold_until,
                   self.deadline, 'post-attempt hold')
        return True

    def close(self):
        if self.network:
            self.network.stop()
        if self.group_control:
            self.group_control.close()
        self.command.close()


def run_f2(config, folder, manifest, log, command, monitor, p2p_command,
           p2p_monitor, radio_events, private, stopping):
    session = F2Session(config, folder, manifest, log, command, monitor, p2p_command,
                        p2p_monitor, radio_events, private, stopping)
    status, reason = 'failed', None
    try:
        session.run()
        status = 'passed'
    except Exception as exc:
        reason = str(exc)
        log.event('EXPERIMENT_FAILED', phase='f2_sequence', error_type=type(exc).__name__,
                  error=reason)
    finally:
        try:
            session.close()
        except Exception as exc:
            log.event('F2_CLEANUP_WARNING', error=str(exc))
            status = 'failed'
            reason = reason or 'F2 local cleanup failed: ' + str(exc)
        atomic(Path(folder) / 'summary.json', {
            'status': status, 'acceptance': 'f2_sequence', 'role': config['role'],
            'run_id': config['run_id'], 'attempts': session.attempts,
            'all_attempts_passed': status == 'passed', 'reason': reason,
            'restore_verified': False})
        log.event('EXPERIMENT_END', status=status, reason=reason)
    return status == 'passed'
