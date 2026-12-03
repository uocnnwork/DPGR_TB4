"""Minimal wpa_supplicant control client with separate command and event sockets."""
import os
from pathlib import Path
import re
import select
import socket
import tempfile


class Control:
    def __init__(self, directory, interface, monitor=False):
        self.temp = tempfile.TemporaryDirectory(prefix='tcv-ctrl-', dir='/run')
        self.path = str(Path(self.temp.name) / 'socket')
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self.sock.bind(self.path)
            self.sock.connect(str(Path(directory) / interface))
            self.sock.settimeout(1)
            if monitor:
                self.request('ATTACH')
        except Exception:
            self.close()
            raise

    def request(self, command, timeout=1):
        self.sock.settimeout(timeout)
        self.sock.send(command.encode())
        try:
            response = self.sock.recv(65535).decode(errors='replace').strip()
        except TimeoutError as exc:
            raise TimeoutError(command.split()[0] + ' timed out') from exc
        finally:
            self.sock.settimeout(1)
        if response.startswith(('FAIL', 'UNKNOWN COMMAND')):
            raise RuntimeError(command.split()[0] + ' rejected: ' + response[:120])
        return response

    def events(self):
        result = []
        while select.select([self.sock], [], [], 0)[0]:
            raw = self.sock.recv(65535).decode(errors='replace').strip()
            result.append(normalize_event(raw))
        return result

    def close(self):
        if hasattr(self, 'sock'):
            self.sock.close()
        if hasattr(self, 'path'):
            Path(self.path).unlink(missing_ok=True)
        if hasattr(self, 'temp'):
            self.temp.cleanup()


def safe_event(raw):
    """Redact common credential fields before persisting supplicant output."""
    raw = re.sub(r'\b(passphrase|psk|wpa_psk|pin|wps_pin|password|sae_password|secret)=("[^"]*"|\S+)',
                 r'\1=<redacted>', raw, flags=re.I)
    return re.sub(r'(\bWPS:\s*(?:PIN|passphrase|PSK)\s+)(\S+)',
                  r'\1<redacted>', raw, flags=re.I)


def normalize_event(raw):
    raw = re.sub(r'^IFNAME=\S+\s+', '', raw.strip())
    raw = re.sub(r'^<\d+>', '', raw)
    return re.sub(r'^\S+: (?=(?:P2P-|AP-STA-|WPS-|CTRL-EVENT-))', '', raw)


def peer_name(info):
    for line in info.splitlines():
        if line.startswith('device_name='):
            return line.split('=', 1)[1]
    return ''


def discovered_peer(event):
    """Return the device address and advertised name from P2P-DEVICE-FOUND."""
    if not event.startswith('P2P-DEVICE-FOUND '):
        return None
    address = re.search(r'\bp2p_dev_addr=([0-9a-fA-F:]{17})\b', event)
    name = re.search(r"\bname=(?:'([^']*)'|\"([^\"]*)\"|(\S+))", event)
    if not address or not name:
        return None
    return address.group(1).lower(), next(value for value in name.groups() if value is not None)


def peer_is_group_owner(event):
    capability = re.search(r'\bgroup_capab=0x([0-9a-fA-F]+)\b', event)
    return bool(capability and int(capability.group(1), 16) & 0x01)
