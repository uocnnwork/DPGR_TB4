"""Versioned, credential-free phase observations for WFD latency experiments.

These are host observation times, not radio frame transmit times. One source
log event can produce at most one phase observation. Unknown phases stay
unknown; a successful control command never proves a radio transition.
"""
import json
import os
from pathlib import Path
import re
import threading

SCHEMA_VERSION = 2

# Only named, non-secret fields are copied from the ordinary session log.
FIELDS = ('interface', 'peer', 'role', 'frequency_mhz', 'address', 'seq', 'index',
          'control_interface', 'reason', 'status', 'ifindex', 'old_role',
          'new_role', 'cycle', 'old_go', 'next_go', 'new_go', 'route',
          'error_type', 'category', 'daemon_timestamp', 'stage', 'cached',
          'lead_s', 'client_offset_s', 'relative_to_client_s')

EVENT_PHASES = {
    'EXPERIMENT_START': ('experiment_start', 'program'),
    'F2_ATTEMPT_START': ('attempt_start', 'program'),
    'F2_ATTEMPT_END': ('attempt_end', 'program'),
    'CYCLE_AGREED': ('cycle_agreed', 'application'),
    'CYCLE_CUTOVER_START': ('cutover_start', 'program'),
    'CYCLE_GROUP_REMOVE_REQUESTED': ('group_remove_requested', 'program'),
    'CYCLE_GROUP_REMOVED': ('group_removed_observed', 'program'),
    'CYCLE_DISCOVERY_START': ('discovery_command_accepted', 'control_reply'),
    'CYCLE_JOIN_REQUESTED': ('join_requested', 'program'),
    'CYCLE_INVITE_REQUESTED': ('invite_requested', 'program'),
    'CYCLE_RECONNECTED': ('cycle_reconnected', 'application'),
    'F2_PEER_CACHE_CHECK': ('peer_cache_checked', 'control_reply'),
    'F2_DISCOVERY_START': ('discovery_command_accepted', 'control_reply'),
    'F2_GO_CREATE_REQUESTED': ('go_create_requested', 'program'),
    'F4_GO_PREPARATION_START': ('go_preparation_start', 'program'),
    'F4_GO_READY': ('go_prepared', 'program'),
    'F2_GO_CREATE_ACCEPTED': ('go_create_command_accepted', 'control_reply'),
    'F2_JOIN_REQUESTED': ('join_requested', 'program'),
    'F2_JOIN_COMMAND_ACCEPTED': ('join_command_accepted', 'control_reply'),
    'F2_JOIN_REPLY_TIMEOUT': ('join_reply_timeout', 'program'),
    'F2_WPS_PBC_ARMED': ('wps_pbc_command_accepted', 'control_reply'),
    'F2_GROUP_REMOVE_REQUESTED': ('group_remove_requested', 'program'),
    'F2_GROUP_REMOVED': ('group_removed_observed', 'program'),
    'F3_GO_NEGOTIATION_REQUESTED': ('go_negotiation_requested', 'program'),
    'F3_NEGOTIATION_LISTEN_START': ('negotiation_listen_command_accepted', 'control_reply'),
    'F3_PROVISION_DISCOVERY_REQUESTED': ('provision_discovery_requested', 'program'),
    'F3_PROVISION_DISCOVERY_COMMAND_ACCEPTED': ('provision_discovery_command_accepted', 'control_reply'),
    'F3_PROVISION_DISCOVERY_REPLY_TIMEOUT': ('provision_discovery_reply_timeout', 'program'),
    'F3_GO_NEGOTIATION_COMMAND_ACCEPTED': ('go_negotiation_command_accepted', 'control_reply'),
    'F3_GO_NEGOTIATION_REPLY_TIMEOUT': ('go_negotiation_reply_timeout', 'program'),
    'F3_PERSISTENT_PROFILE_READY': ('persistent_profile_ready', 'control_reply'),
    'F3_PROFILE_CLIENT_LISTENING': ('profile_client_listening', 'control_reply'),
    'F3_INVITE_REQUESTED': ('invite_requested', 'program'),
    'F3_INVITE_COMMAND_ACCEPTED': ('invite_command_accepted', 'control_reply'),
    'F3_INVITE_REPLY_TIMEOUT': ('invite_reply_timeout', 'program'),
    'F3_GO_REMOVE_REQUESTED': ('group_remove_requested', 'program'),
    'F3_GO_REMOVED': ('group_removed_observed', 'program'),
    'F3_GO_REMOVAL_OBSERVED': ('group_removed_observed', 'program'),
    'GROUP_CREATE_ACCEPTED': ('go_create_command_accepted', 'control_reply'),
    'GROUP_CREATE_REQUESTED': ('go_create_requested', 'program'),
    'PERSISTENT_INVITATION_REQUESTED': ('invitation_requested', 'program'),
    'DISCOVERY_START': ('discovery_command_accepted', 'control_reply'),
    'NEW_GO_DISCOVERY_START': ('discovery_command_accepted', 'control_reply'),
    'INVITATION_DISCOVERY_START': ('discovery_command_accepted', 'control_reply'),
    'PERSISTENT_REJOIN_START': ('cutover_start', 'program'),
    'ROLE_SWITCH_START': ('cutover_start', 'program'),
    'GROUP_REMOVE_REQUESTED': ('group_remove_requested', 'program'),
    'DISCOVERY_REQUESTED': ('discovery_requested', 'program'),
    'JOIN_REQUESTED': ('join_requested', 'program'),
    'JOIN_REQUEST_ACCEPTED': ('join_command_accepted', 'control_reply'),
    'JOIN_REQUEST_PENDING': ('join_reply_timeout', 'program'),
    'JOIN_REQUEST_FAILED': ('join_command_rejected', 'control_reply'),
    'PERSISTENT_INVITATION_ACCEPTED': ('invite_command_accepted', 'control_reply'),
    'PERSISTENT_INVITATION_PENDING': ('invite_reply_timeout', 'program'),
    'GROUP_STARTED': ('local_group_started', 'supplicant_event'),
    'GROUP_CONTROL_READY': ('group_control_ready', 'control_reply'),
    'WPS_PBC_ARMED': ('wps_pbc_command_accepted', 'control_reply'),
    'DHCP_START': ('address_service_started', 'program'),
    'ADDRESS_STATIC_APPLIED': ('static_address_applied', 'program'),
    'IP_READY': ('ip_applied', 'program'),
    'UDP_SENT': ('probe_sent', 'application'),
    'UDP_ACK': ('data_received', 'application'),
    'UDP_RECEIVED': ('data_received', 'application'),
    'UDP_TIMEOUT': ('probe_timed_out', 'application'),
    'UDP_STABLE': ('data_stable', 'application'),
    'EXPERIMENT_FAILED': ('experiment_failed', 'program'),
    'EXPERIMENT_END': ('experiment_end', 'program'),
    'RESTORE_VERIFIED': ('restore_verified', 'program'),
    'RESTORE_INCOMPLETE': ('restore_incomplete', 'program'),
}

DEBUG_PHASES = {
    'nl80211_scan': 'nl80211_scan_hint',
    'nl80211_authenticate': 'nl80211_authentication_hint',
    'nl80211_associate': 'nl80211_association_hint',
    'nl80211_connect': 'nl80211_connect_hint',
    'nl80211_disconnect': 'nl80211_disconnect_hint',
    'wps_start': 'wps_start_hint',
    'wps_success': 'wps_success_hint',
    'wps_failure': 'wps_failure_hint',
    'eapol_four_way': 'four_way_in_progress_hint',
    'eapol_completed': 'eapol_completion_hint',
    'sme_authenticate': 'sme_authentication_hint',
    'sme_associate': 'sme_association_hint',
    'p2p_find': 'p2p_find_hint',
}

RAW_PHASES = {
    'P2P-DEVICE-FOUND': 'peer_observed',
    'P2P-FIND-STOPPED': 'discovery_stopped',
    'P2P-GO-NEG-REQUEST': 'go_negotiation_request_observed',
    'P2P-GO-NEG-SUCCESS': 'go_negotiation_success_observed',
    'P2P-PROV-DISC-PBC-REQ': 'provision_discovery_observed',
    'P2P-PROV-DISC-PBC-RESP': 'provision_discovery_observed',
    'P2P-GROUP-FORMATION-FAILURE': 'group_formation_failed',
    'P2P-GROUP-REMOVED': 'group_removed_observed',
    'P2P-INVITATION-RESULT': 'invitation_result_observed',
    'WPS-SUCCESS': 'wps_success_observed',
    'WPS-FAIL': 'wps_failed_observed',
    'WPS-STARTED': 'wps_started_observed',
    'CTRL-EVENT-EAP-STARTED': 'eap_started_observed',
    'CTRL-EVENT-ASSOC': 'association_observed',
    'CTRL-EVENT-CONNECTED': 'security_connected_observed',
    'CTRL-EVENT-DISCONNECTED': 'disconnection_observed',
    'AP-STA-CONNECTED': 'go_station_authorized_observed',
    'AP-STA-DISCONNECTED': 'go_station_disconnected_observed',
}


def _raw_event(row):
    if row['event'] != 'RADIO_OBSERVED':
        return None
    raw = row.get('detail', '')
    return raw.split(maxsplit=1)[0] if raw else None


def _process_phase(row):
    if row['event'] != 'PROCESS_OUTPUT' or row.get('source') != 'dhcp':
        return None
    output = row.get('text', '').lower()
    if 'dhcpdiscover' in output or 'broadcasting discover' in output or 'sending discover' in output:
        return 'dhcp_discover_observed'
    if 'dhcpoffer' in output:
        return 'dhcp_offer_observed'
    if 'dhcprequest' in output or 'broadcasting select' in output or 'sending select' in output or 'sending request' in output:
        return 'dhcp_request_observed'
    if 'dhcpack' in output:
        return 'dhcp_ack_observed'
    if 'lease of ' in output and ' obtained' in output:
        return 'dhcp_lease_observed'
    return None


def _raw_fields(row):
    raw = row.get('detail', '')
    result = {}
    for name, pattern in (
        ('peer_device_address', r'\b(?:p2p_dev_addr|go_dev_addr)=([0-9a-fA-F:]{17})'),
        ('bssid', r'\bbssid=([0-9a-fA-F:]{17})'),
        ('frequency_mhz', r'\bfreq=(\d+)'),
        ('status_code', r'\bstatus=(\d+)'),
        ('reason_code', r'\breason=(\d+)'),
    ):
        match = re.search(pattern, raw)
        if match:
            result[name] = (int(match.group(1)) if name in
                            ('frequency_mhz', 'status_code', 'reason_code')
                            else match.group(1).lower())
    return result


class PhaseTrace:
    """Observe existing durable log rows and append a structured phase trace."""

    def __init__(self, folder, run_id, node_id, initial_role=None):
        self.path = Path(folder) / 'phase-trace.jsonl'
        self.run_id, self.node_id = run_id, node_id
        self.lock = threading.Lock()
        self.index = -1
        self.epoch = 0
        self.current_attempt = None
        self.last_data_ns = None
        self.role = initial_role
        self.current_cycle = None

    def _new_attempt(self, row):
        self.index += 1
        self.current_attempt = f'{self.run_id}:{self.node_id}:{self.index}'
        self.previous_data_ns = self.last_data_ns
        self.last_data_ns = None

    def __call__(self, row):
        with self.lock:
            name = row['event']
            if name == 'EXPERIMENT_START' and self.current_attempt is None:
                self._new_attempt(row)
            elif name == 'F2_ATTEMPT_START' and row.get('index', 0) > 0:
                self._new_attempt(row)
            elif name in ('ROLE_SWITCH_START', 'PERSISTENT_REJOIN_START',
                          'CYCLE_CUTOVER_START'):
                self._new_attempt(row)
                if name == 'CYCLE_CUTOVER_START':
                    self.current_cycle = row.get('cycle')
            elif self.current_attempt is None and name in (
                    'GROUP_CREATE_ACCEPTED', 'DISCOVERY_START', 'RADIO_OBSERVED'):
                self._new_attempt(row)
            raw_name = _raw_event(row)
            if name == 'RADIO_OBSERVED':
                phase = RAW_PHASES.get(raw_name)
                evidence = 'supplicant_event'
            elif name == 'SUPPLICANT_DEBUG_HINT':
                phase = DEBUG_PHASES.get(row.get('category'))
                evidence = 'supplicant_debug_hint'
            elif name == 'IW_EVENT':
                phase = 'iw_' + row['category'] + '_hint' if row.get('category') else None
                evidence = 'iw_event_hint'
            elif name == 'PROCESS_OUTPUT':
                phase = _process_phase(row)
                evidence = 'dhcp_process_output'
            else:
                phase, evidence = EVENT_PHASES.get(name, (None, None))
            if phase is None:
                return
            before_role = row.get('old_role', self.role)
            after_role = row.get('new_role', row.get('role', self.role))
            if after_role in ('go', 'client'):
                self.role = after_role
            if name == 'GROUP_STARTED':
                self.epoch += 1
            if name in ('UDP_ACK', 'UDP_RECEIVED'):
                self.last_data_ns = row['mono_ns']
            data = {key: row[key] for key in FIELDS if key in row and
                    type(row[key]) in (str, int, float, bool)}
            if self.current_cycle is not None:
                data.setdefault('cycle', self.current_cycle)
            if raw_name:
                data.update(_raw_fields(row))
            if phase == 'cutover_start' and self.previous_data_ns is not None:
                data['last_data_before_cutover_mono_ns'] = self.previous_data_ns
            if phase == 'attempt_start' and self.previous_data_ns is not None:
                data['last_data_before_attempt_mono_ns'] = self.previous_data_ns
            if phase in ('disconnection_observed', 'go_station_disconnected_observed') and \
                    self.last_data_ns is not None:
                data['last_data_before_loss_mono_ns'] = self.last_data_ns
            observation = {
                'schema_version': SCHEMA_VERSION,
                'utc': row['utc'], 'mono_ns': row['mono_ns'],
                'run_id': self.run_id, 'node_id': self.node_id,
                'attempt_id': self.current_attempt,
                'group_epoch': self.epoch,
                'role_before': before_role, 'role_after': after_role,
                'peer_device_address': data.get('peer_device_address', data.get('peer')),
                'bssid': data.get('bssid'),
                'command_interface': data.get('control_interface'),
                'error_code': data.get('status_code', data.get('reason_code')),
                'source': (row.get('source', 'unknown') if name in
                           ('RADIO_OBSERVED', 'PROCESS_OUTPUT') else evidence),
                'evidence': evidence, 'event': name, 'phase': phase,
                'data': data,
                'outcome': ('command_accepted' if evidence == 'control_reply' and
                            phase.endswith('accepted') else
                            'command_rejected' if evidence == 'control_reply' and
                            phase.endswith('rejected') else
                            'hint' if evidence in ('supplicant_debug_hint',
                                                   'iw_event_hint') else
                            'observed' if evidence in ('supplicant_event',
                                                       'dhcp_process_output', 'application')
                            else 'program_state'),
            }
            payload = (json.dumps(observation, separators=(',', ':'), ensure_ascii=False) + '\n').encode()
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                owner = self.path.parent.stat()
                os.fchown(fd, owner.st_uid, owner.st_gid)
                os.write(fd, payload)
                os.fsync(fd)
            finally:
                os.close(fd)
