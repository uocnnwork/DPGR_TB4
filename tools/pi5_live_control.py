"""Pi5 browser selection limited to the current, authenticated WFD GO roster."""
import ipaddress
import json
from pathlib import Path
import threading
import urllib.error
import urllib.request


ROBOTS = tuple(f'R{i}' for i in range(1, 6))


class LiveSelection:
    def __init__(self, gateway_state, token, control_port=42372):
        self.gateway_state = Path(gateway_state)
        self.token = token
        self.control_port = control_port
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.lock = threading.RLock()
        self.selected = None

    def _request(self, ip, path, data=None):
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(
            f'http://{ip}:{self.control_port}{path}', data=body,
            headers={'X-DPGR-Token': self.token,
                     'Content-Type': 'application/json'})
        with self.opener.open(request, timeout=1.5) as response:
            return json.load(response)

    def roster(self):
        try:
            state = json.loads(self.gateway_state.read_text())
            if not state.get('group_interface') or not state.get('run_id'):
                return None
            row = self._request(state['go_address'] if 'go_address' in state
                                else '10.77.1.1', '/roster')
            if (row.get('run_id') != state['run_id'] or
                    row.get('go_id') != state.get('go_id') or
                    not row.get('group_id')):
                return None
            members = row.get('members', {})
            if not isinstance(members, dict):
                return None
            network = ipaddress.ip_network('10.77.1.0/24')
            row['members'] = {rid: ip for rid, ip in members.items()
                              if rid in ROBOTS and isinstance(ip, str) and
                              ipaddress.ip_address(ip) in network}
            return row
        except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError):
            return None

    def peers(self):
        with self.lock:
            row = self.roster()
            current = self.selected
            if current:
                if (not row or current['robot_id'] not in row['members'] or
                        row['group_id'] != current['group_id'] or
                        row['run_id'] != current['run_id']):
                    self.selected = None
                else:
                    try:
                        self._request(current['control_ip'], current['control_path'] + 'renew', current)
                    except (OSError, ValueError, urllib.error.URLError):
                        self.selected = None
            return {'available': sorted(row['members']) if row else [],
                    'selected': self.selected['robot_id'] if self.selected else None,
                    'group_id': row['group_id'] if row else None}

    def select(self, rid):
        if rid is not None and rid not in ROBOTS:
            raise ValueError('unknown robot')
        with self.lock:
            row = self.roster()
            previous = self.selected
            if rid is not None and (row is None or rid not in row['members']):
                raise ValueError('robot is not in the current WFD group')
            if previous and (rid is None or rid != previous['robot_id']):
                try:
                    self._request(previous['control_ip'], previous['control_path'] + 'stop', previous)
                except (OSError, ValueError, urllib.error.URLError):
                    pass  # The robot's six-second lease still stops the stream.
            self.selected = None
            if rid is not None:
                proxy = rid != row['go_id']
                state = json.loads(self.gateway_state.read_text())
                go_control_ip = (state['go_address']
                                 if state.get('transport') == 'ethernet'
                                 else row['members'][row['go_id']])
                selected = {'robot_id': rid, 'ip': row['members'][rid],
                            'group_id': row['group_id'], 'run_id': row['run_id'],
                            'control_ip': go_control_ip,
                            'control_path': '/live/proxy/' if proxy else '/live/'}
                self._request(selected['control_ip'], selected['control_path'] + 'start', selected)
                self.selected = selected
            return {'selected': rid}

    def accepts(self, source, run_id, group_id):
        with self.lock:
            current = self.selected
            return bool(current and source == current['robot_id'] and
                        run_id == current['run_id'] and
                        group_id == current['group_id'])
