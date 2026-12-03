"""One watchdog-protected WFD session with several agreed two-Pi cutovers.

This is a radio-primitive experiment. The seeded choice is deliberately not
the DPGR mobility policy. All durations are measured on each host's monotonic
clock; no timestamps from different Pis are subtracted.
"""
import datetime as dt
import hashlib
import os
from pathlib import Path
import random
import time

from .core import atomic
from .f2_runner import F2Session
from .network import Network

HOSTS = ('uoc02', 'uoc03')


def host_for(node_id):
    return {'pi-go': 'uoc02', 'pi-client': 'uoc03'}[node_id]


def agreed_go(seed, cycle):
    rng = random.Random(seed)
    return [rng.choice(HOSTS) for _ in range(cycle)][-1]


class ContinuousSession(F2Session):
    def __init__(self, config, *args):
        radio = dict(config, strategy={'discovery': 'channel_hint',
                                       'addressing': config['continuous']['addressing']})
        super().__init__(radio, *args)
        self.base_config = config
        self.current_go = host_for(config['node_id']) if config['role'] == 'go' else host_for(config['peer_id'])
        self.results = []

    def _until(self, target, deadline, phase):
        self._wait(lambda _raw, _candidate: self.clock() >= target, deadline, phase)

    def _control_wait(self, kind, cycle, nonce, next_go, deadline):
        def received(_raw, _candidate):
            for message, _source in self.network.pop_control():
                if (message.get('kind') == kind and message.get('cycle') == cycle and
                        message.get('nonce') == nonce and message.get('next_go') == next_go):
                    return True
            return False
        try:
            self._wait(received, min(self.clock() + .8, deadline), kind)
            return True
        except TimeoutError:
            return False

    def _send(self, kind, cycle, nonce, next_go):
        target = (self.network.peer_address if self.config['role'] == 'go'
                  else self.network.gateway)
        if not target:
            raise RuntimeError('Peer application address unavailable for agreement')
        self.network.send_control(kind, nonce, self.config['peer_id'], target,
                                  cycle=cycle, next_go=next_go)
        self.log.event('CYCLE_CONTROL_SENT', kind=kind, cycle=cycle, next_go=next_go)

    def _agree(self, cycle, next_go, cutover_utc):
        deadline = self.clock() + max(1, (cutover_utc - dt.datetime.now(dt.timezone.utc)).total_seconds() - 4)
        if not self.network or not self.network.passed():
            raise RuntimeError('Cannot agree without stable old-group data')
        if self.config['role'] == 'go':
            nonce = os.urandom(8).hex()
            while self.clock() < deadline:
                self._send('cycle_propose', cycle, nonce, next_go)
                if self._control_wait('cycle_ack', cycle, nonce, next_go, deadline):
                    break
            else:
                raise TimeoutError('No ACK for cycle proposal')
            while self.clock() < deadline:
                self._send('cycle_commit', cycle, nonce, next_go)
                if self._control_wait('cycle_commit_ack', cycle, nonce, next_go, deadline):
                    break
            else:
                raise TimeoutError('No ACK for cycle commit')
        else:
            nonce = None
            while self.clock() < deadline and nonce is None:
                def proposal(_raw, _candidate):
                    nonlocal nonce
                    for message, _source in self.network.pop_control():
                        if (message.get('kind') == 'cycle_propose' and
                                message.get('cycle') == cycle and
                                message.get('next_go') == next_go):
                            nonce = message['nonce']
                            return True
                    return False
                try:
                    self._wait(proposal, min(self.clock() + 1, deadline), 'proposal')
                except TimeoutError:
                    pass
            if nonce is None:
                raise TimeoutError('No cycle proposal received')
            while self.clock() < deadline:
                self._send('cycle_ack', cycle, nonce, next_go)
                if self._control_wait('cycle_commit', cycle, nonce, next_go, deadline):
                    break
            else:
                raise TimeoutError('No cycle commit received')
            for _ in range(3):
                self._send('cycle_commit_ack', cycle, nonce, next_go)
                self.pause(.08)
        self.log.event('CYCLE_AGREED', cycle=cycle, next_go=next_go,
                       cutover_utc=cutover_utc.isoformat(), nonce=nonce)
        if (cutover_utc - dt.datetime.now(dt.timezone.utc)).total_seconds() < 2:
            raise RuntimeError('Agreement completed too near cutover')

    def _remove(self, deadline):
        old = self.group
        if not old:
            raise RuntimeError('No old group to remove')
        if self.network:
            self.network.stop()
            self.network = None
        if self.group_control:
            self.group_control.close()
            self.group_control = None
        if self.config['role'] == 'go':
            self.expected_go_remove = True
        self.log.event('CYCLE_GROUP_REMOVE_REQUESTED', interface=old)
        rejected = False
        if self.ifindex(old) is None:
            # Removing the GO can tear down the client's interface first.
            self.log.event('CYCLE_GROUP_ALREADY_GONE', interface=old)
        else:
            try:
                self.command.request('P2P_GROUP_REMOVE ' + old, timeout=3)
            except TimeoutError:
                self._replace_command()
            except RuntimeError as exc:
                if str(exc) != 'P2P_GROUP_REMOVE rejected: FAIL':
                    raise
                rejected = True
                self.log.event('CYCLE_GROUP_REMOVE_REJECTED', interface=old,
                               reason='verify_interface_disappears')
        # A rejected command is benign only if the old interface really goes
        # away. Bound that race wait so a live, unremoved group fails promptly.
        removal_deadline = min(deadline, self.clock() + 8) if rejected else deadline
        try:
            self._wait(lambda _raw, _candidate: self.ifindex(old) is None,
                       removal_deadline, 'old group removal')
        except TimeoutError as exc:
            if rejected:
                raise RuntimeError('P2P_GROUP_REMOVE rejected and old group remains') from exc
            raise
        self.expected_go_remove = False
        self.group = self.group_role = None
        self.persistent_group_observed = False
        self.manifest['group'] = self.manifest['group_ifindex'] = None
        atomic(self.folder / 'manifest.json', self.manifest)
        # Old notifications must not be mistaken for a new group with a reused name.
        self.pending_events.clear()
        self._events()
        self.log.event('CYCLE_GROUP_REMOVED', interface=old)

    def _client_join(self, deadline, persistent=True):
        self.peer_address = None
        self.discovery.start(mode='channel_hint')
        self.log.event('CYCLE_DISCOVERY_START', frequency_mhz=self.config['frequency_mhz'])
        self._wait(lambda _raw, candidate: candidate is not None,
                   deadline, 'planned GO discovery')
        peer = self.peer_address
        self.log.event('CYCLE_JOIN_REQUESTED', peer=peer)
        command = 'P2P_CONNECT ' + peer + (' pbc persistent join freq=' if persistent else
                                           ' pbc join freq=') + str(self.config['frequency_mhz'])
        try:
            self.command.request(command, timeout=3)
        except TimeoutError:
            self._replace_command()
            self.log.event('CYCLE_JOIN_REPLY_TIMEOUT', peer=peer)
        self._wait(lambda _raw, _candidate: self.group is not None,
                   deadline, 'planned client group')
        group_time = self.clock()
        self._group_control(deadline)
        self.network = self.network_factory(self.config, self.folder, self.log)
        self.network.start(self.group)
        first = self._data_ready(deadline, 0)
        return group_time, first

    def _initial(self, deadline):
        self.command.request('SET persistent_reconnect 1')
        self.p2p_command.request('SET persistent_reconnect 1')
        if self.config['role'] == 'go':
            self._start_go(deadline, persistent=True)
            self.group_control.request('WPS_PBC', timeout=3)
            self._data_ready(deadline, 0)
        else:
            self._client_join(deadline)
        self.log.event('CYCLE_INITIAL_READY', role=self.config['role'],
                       group=self.group, address=self.network.address)

    def _reconnect(self, cycle, next_go, cutover, deadline):
        old_go = self.current_go
        old_role = self.config['role']
        previous_delivery = self.network.last_delivery or None
        self.log.event('CYCLE_CUTOVER_START', cycle=cycle, old_go=old_go,
                       next_go=next_go, old_role=old_role)
        recreate = (next_go == old_go and
                    self.base_config['continuous'].get('same_go_route', 'invitation') == 'recreate')
        if next_go == old_go and not recreate:
            route = 'live_go_persistent_invitation'
            if old_role == 'client':
                peer = self.peer_address
                self._remove(deadline)
                if not peer:
                    raise RuntimeError('Old GO device identity absent before invitation')
                self.command.request('P2P_CONNECT ' + peer + ' pbc auth join', timeout=3)
                self.command.request('P2P_LISTEN', timeout=3)
                self.log.event('CYCLE_INVITATION_AUTHORIZED', peer=peer)
                self._wait(lambda _raw, _candidate: self.group is not None,
                           deadline, 'invited client group')
                group_time = self.clock()
                if not self.persistent_group_observed:
                    raise RuntimeError('Invitation did not recreate a persistent client group')
                self._group_control(deadline)
                self.network = self.network_factory(self.config, self.folder, self.log)
                self.network.start(self.group)
                first = self._data_ready(deadline, 0)
            else:
                guard = self.base_config['continuous'].get('invitation_guard_s', 2.0)
                self._until(cutover + guard, deadline, 'client invitation authorization guard')
                if not self.peer_address:
                    raise RuntimeError('Client P2P device address absent for invitation')
                self.command.request('P2P_INVITE group=' + self.group +
                                     ' peer=' + self.peer_address, timeout=3)
                self.log.event('CYCLE_INVITE_REQUESTED', peer=self.peer_address)
                group_time = cutover
                first = self._data_ready(deadline, self.network.received,
                                         self.network.peer_probe_epoch)
        else:
            route = 'same_go_recreate_wps_pbc' if recreate else 'new_go_wps_pbc'
            known_peer = self.peer_address
            self._remove(deadline)
            new_role = 'go' if host_for(self.config['node_id']) == next_go else 'client'
            self.config = dict(self.config, role=new_role)
            self.discovery.expected_name = ('TCV-' +
                hashlib.sha256(self.config['run_id'].encode()).hexdigest()[:8] + '-' +
                hashlib.sha256(self.config['peer_id'].encode()).hexdigest()[:8])
            self.seen_events.clear()
            # The GO needs the peer's P2P device address for a later
            # invitation. Promotion does not invalidate that identity;
            # demotion discovers the new GO again in _client_join.
            self.peer_address = known_peer if new_role == 'go' else None
            if new_role == 'go':
                self._start_go(deadline, persistent=True)
                group_time = self.clock()
                self.group_control.request('WPS_PBC', timeout=3)
                first = self._data_ready(deadline, 0)
            else:
                if recreate:
                    # On the Pi, the previous attempt reached the old cached
                    # peer before the new GO armed WPS and provisioning failed.
                    # This comparator deliberately pays for a fresh WPS join.
                    self._until(cutover + 1.25, deadline, 'recreated GO WPS readiness')
                group_time, first = self._client_join(deadline,
                                                      persistent=not recreate)
        self.current_go = next_go
        stable = self.clock()
        ip_time = self.network.ip_ready_mono
        return {'cycle': cycle, 'old_go': old_go, 'new_go': next_go,
                'old_role': old_role, 'new_role': self.config['role'],
                'route': route, 'status': 'passed',
                'group': self.group, 'address': self.network.address,
                'cutover_to_group_s': round(max(0, group_time-cutover), 6),
                'cutover_to_ip_s': round(max(0, ip_time-cutover), 6) if ip_time else None,
                'group_to_ip_s': round(max(0, ip_time-group_time), 6) if ip_time else None,
                'cutover_to_first_data_s': round(first-cutover, 6) if first else None,
                'cutover_to_stable_s': round(stable-cutover, 6),
                'last_old_data_to_first_new_data_s':
                    round(first-previous_delivery, 6) if first and previous_delivery else None}

    def run(self):
        continuous = self.base_config['continuous']
        start = self.manifest['start_mono']
        first_cutover = continuous['first_cutover_s']
        self._initial(min(start + first_cutover - 10, self.deadline))
        for cycle in range(1, continuous['cycles'] + 1):
            cutover_mono = start + first_cutover + (cycle-1)*continuous['period_s']
            cutover_utc = dt.datetime.fromisoformat(self.base_config['start_at_utc']) + \
                dt.timedelta(seconds=first_cutover + (cycle-1)*continuous['period_s'])
            next_go = agreed_go(continuous['seed'], cycle)
            self._until(cutover_mono-15, self.deadline, 'next decision window')
            self._agree(cycle, next_go, cutover_utc)
            self._until(cutover_mono, self.deadline, 'agreed cutover')
            cutover = self.clock()
            next_due = (start + first_cutover + cycle*continuous['period_s'] - 16
                        if cycle < continuous['cycles'] else self.deadline-10)
            deadline = min(cutover + self.config['join_timeout_s'], next_due)
            try:
                result = self._reconnect(cycle, next_go, cutover, deadline)
                self.results.append(result)
                self.log.event('CYCLE_RECONNECTED', **result)
            except Exception as exc:
                self.results.append({'cycle': cycle, 'old_go': self.current_go,
                                     'new_go': next_go, 'status': 'failed',
                                     'reason': str(exc)})
                raise
        self._until(self.deadline-5, self.deadline, 'final stable data guard')


def run_continuous(config, folder, manifest, log, command, monitor, p2p_command,
                   p2p_monitor, radio_events, private, stopping):
    session = ContinuousSession(config, folder, manifest, log, command, monitor,
                                p2p_command, p2p_monitor, radio_events, private,
                                stopping)
    status, reason = 'failed', None
    try:
        session.run()
        status = 'passed'
    except Exception as exc:
        reason = str(exc)
        log.event('EXPERIMENT_FAILED', phase='continuous_random',
                  error_type=type(exc).__name__, error=reason)
    finally:
        try:
            session.close()
        except Exception as exc:
            status = 'failed'
            reason = reason or 'Cleanup failed: ' + str(exc)
        atomic(Path(folder) / 'summary.json', {
            'status': status, 'acceptance': 'continuous_random',
            'run_id': config['run_id'], 'node_id': config['node_id'],
            'initial_role': config['role'], 'final_role': session.config['role'],
            'cycles': session.results, 'completed_cycles': sum(
                row['status'] == 'passed' for row in session.results),
            'expected_cycles': config['continuous']['cycles'],
            'reason': reason, 'restore_verified': False})
        log.event('EXPERIMENT_END', status=status, reason=reason)
    return status == 'passed'
