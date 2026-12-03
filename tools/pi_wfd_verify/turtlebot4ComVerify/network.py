"""DHCP and a small UDP exchange limited to the P2P group interface."""
import ipaddress
import json
import os
import secrets
from pathlib import Path
from collections import deque
import shlex
import socket
import subprocess
import sys
import threading
import time

from .core import run


def _capture(process, log, label):
    for line in process.stdout:
        log.event('PROCESS_OUTPUT', source=label, text=line.rstrip()[:600])


class Network:
    def __init__(self, config, folder, log):
        self.config, self.folder, self.log = config, Path(folder), log
        self.net = ipaddress.ip_network(config['subnet'])
        self.gateway = str(self.net.network_address + 1)
        self.process = None
        self.static_address = None
        self.sock = None
        self.address = None
        self.interface = None
        self.sent = self.received = self.acks = 0
        self.last_send = 0
        self.last_delivery = 0
        self.first_delivery = None
        self.ip_ready_mono = None
        self.peer_address = None
        self.control_messages = deque()
        self.load_sent = self.load_received = 0
        self.load_sent_bytes = self.load_received_bytes = 0
        self._window_sent = self._window_received = 0
        self._window_sent_bytes = self._window_received_bytes = 0
        self._window_start = None
        self._next_load = None
        self._stable_logged = False
        self._last_delivery_seq = None
        self._delivery_streak = 0
        self._streak_started = None
        self._delivery_times = deque(maxlen=config.get('measurement', {}).get('stable_probes', 3))
        self.probe_epoch = secrets.token_hex(8)
        self.pending_probes = {}
        self.pending_probe_times = {}
        self.peer_probe_epoch = None

    def _delivery(self, seq):
        if (type(seq) is not int or seq <= 0 or
                self._last_delivery_seq is not None and seq <= self._last_delivery_seq):
            return
        now = time.monotonic()
        window = self.config.get('measurement', {}).get('stable_window_s', 5.0)
        if self._last_delivery_seq is None or seq != self._last_delivery_seq + 1:
            self._delivery_times.clear()
        self._delivery_times.append(now)
        while self._delivery_times and now - self._delivery_times[0] > window:
            self._delivery_times.popleft()
        self._delivery_streak = len(self._delivery_times)
        self._streak_started = self._delivery_times[0]
        self._last_delivery_seq = seq

    def start(self, interface):
        self.interface = interface
        run(['ip', 'link', 'set', interface, 'up'])
        if self.config.get('strategy', {}).get('addressing') == 'static':
            # F2 has exactly one client per GO. .2 is a managed laboratory
            # address, not a Wi-Fi Direct default or a retained DHCP lease.
            host = 1 if self.config['role'] == 'go' else 2
            self.static_address = str(self.net.network_address + host) + '/24'
            run(['ip', '-4', 'address', 'add', self.static_address, 'dev', interface])
            self.address = str(self.net.network_address + host)
            self.log.event('ADDRESS_STATIC_APPLIED', interface=interface,
                           address=self.address)
            return
        if self.config['role'] == 'go':
            self.address = self.gateway
            run(['ip', '-4', 'address', 'add', self.gateway + '/24', 'dev', interface])
            # The F6 phase trace reads this process pipe. Without an explicit
            # facility dnsmasq sends DHCP exchange logs to syslog instead.
            args = ['dnsmasq', '--keep-in-foreground', '--log-facility=-',
                    '--conf-file=/dev/null', '--port=0',
                    '--bind-interfaces', '--interface=' + interface, '--except-interface=lo',
                    '--dhcp-authoritative', '--dhcp-option=3', '--dhcp-option=6',
                    '--dhcp-range=' + str(self.net.network_address + 10) + ',' +
                    str(self.net.network_address + 200) + ',255.255.255.0,5m',
                    '--dhcp-leasefile=' + str(self.folder / 'leases'), '--log-dhcp']
        else:
            lease = self.folder / 'lease.json'
            lease.unlink(missing_ok=True)
            hook = self.folder / 'dhcp-hook'
            hook.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) +
                            ' -m turtlebot4ComVerify.dhcp_hook "$@"\n')
            hook.chmod(0o700)
            args = ['udhcpc', '-f', '-n', '-i', interface, '-s', str(hook), '-t', '10', '-T', '2']
        env = dict(os.environ, TCV_LEASE=str(self.folder / 'lease.json'),
                   TCV_INTERFACE=interface, TCV_SUBNET=str(self.net))
        self.process = subprocess.Popen(args, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, env=env)
        threading.Thread(target=_capture, args=(self.process, self.log, 'dhcp'), daemon=True).start()
        self.log.event('DHCP_START', interface=interface, role=self.config['role'])

    def tick(self):
        if self.process and self.process.poll() is not None:
            raise RuntimeError('DHCP process exited; inspect PROCESS_OUTPUT in session.log')
        if self.config['role'] == 'client' and not self.address:
            lease = self.folder / 'lease.json'
            if lease.exists():
                self.address = json.loads(lease.read_text())['address']
        if self.address and not self.sock:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, self.interface.encode() + b'\0')
            s.bind((self.address, self.config['port']))
            s.setblocking(False)
            self.sock = s
            self.ip_ready_mono = time.monotonic()
            self.log.event('IP_READY', address=self.address, interface=self.interface)
        if not self.sock:
            return
        for _ in range(64):
            try:
                raw, source = self.sock.recvfrom(2048)
            except BlockingIOError:
                break
            try:
                msg = json.loads(raw)
            except (ValueError, UnicodeError):
                self.log.event('INVALID_UDP', bytes=len(raw))
                continue
            if not isinstance(msg, dict):
                self.log.event('INVALID_UDP', bytes=len(raw))
                continue
            if msg.get('run_id') != self.config['run_id']:
                continue
            if self.config['role'] == 'go' and msg.get('kind') == 'probe':
                if (type(msg.get('seq')) is not int or msg['seq'] <= 0 or
                        msg.get('sender') != self.config.get('peer_id') or
                        not isinstance(msg.get('epoch'), str) or
                        len(msg['epoch']) != 16 or
                        not isinstance(msg.get('nonce'), str) or len(msg['nonce']) != 16):
                    continue
                if self.peer_probe_epoch != msg['epoch']:
                    self.peer_probe_epoch = msg['epoch']
                    self._last_delivery_seq = None
                    self._delivery_streak = 0
                    self._streak_started = None
                    self._delivery_times.clear()
                    self._stable_logged = False
                    self.first_delivery = None
                    self.last_delivery = 0
                self._delivery(msg['seq'])
                self.peer_address = source[0]
                self.received += 1
                self.last_delivery = time.monotonic()
                if self.first_delivery is None:
                    self.first_delivery = self.last_delivery
                self.log.event('UDP_RECEIVED', seq=msg['seq'], source=source[0])
                self._send({'kind': 'ack', 'seq': msg['seq'], 'nonce': msg['nonce'],
                            'epoch': msg['epoch'], 'sender': self.config['node_id']}, source[0])
            elif (self.config['role'] == 'client' and msg.get('kind') == 'ack'
                  and source[0] == self.gateway):
                if (type(msg.get('seq')) is not int or msg['seq'] <= 0 or
                        msg.get('sender') != self.config.get('peer_id') or
                        msg.get('epoch') != self.probe_epoch or
                        self.pending_probes.get(msg['seq']) != msg.get('nonce')):
                    continue
                del self.pending_probes[msg['seq']]
                self.pending_probe_times.pop(msg['seq'], None)
                self._delivery(msg.get('seq'))
                self.acks += 1
                self.last_delivery = time.monotonic()
                if self.first_delivery is None:
                    self.first_delivery = self.last_delivery
                self.log.event('UDP_ACK', seq=msg.get('seq'))
            elif (self.config['role'] == 'client' and msg.get('kind') == 'promote'
                  and source[0] == self.gateway and msg.get('target') == self.config['node_id']
                  and isinstance(msg.get('nonce'), str) and len(msg['nonce']) == 16):
                self.control_messages.append((msg, source[0]))
            elif (self.config['role'] == 'go' and msg.get('kind') == 'promote_ack'
                  and source[0] == self.peer_address
                  and msg.get('target') == self.config['node_id']
                  and isinstance(msg.get('nonce'), str)):
                self.control_messages.append((msg, source[0]))
            elif (msg.get('kind') in ('cycle_propose', 'cycle_ack',
                                      'cycle_commit', 'cycle_commit_ack') and
                  msg.get('target') == self.config['node_id'] and
                  msg.get('sender') == self.config.get('peer_id') and
                  type(msg.get('cycle')) is int and
                  msg.get('next_go') in ('uoc02', 'uoc03') and
                  isinstance(msg.get('nonce'), str) and len(msg['nonce']) == 16 and
                  source[0] == (self.gateway if self.config['role'] == 'client'
                                else self.peer_address)):
                self.control_messages.append((msg, source[0]))
            elif (self.config['role'] == 'go' and msg.get('kind') == 'load'
                  and type(msg.get('seq')) is int and msg['seq'] > 0):
                if self._window_start is None:
                    self._window_start = time.monotonic()
                    self.log.event('UDP_LOAD_START', role='go', source=source[0])
                self.load_received += 1
                self.load_received_bytes += len(raw)
                self._window_received += 1
                self._window_received_bytes += len(raw)
        now = time.monotonic()
        for old_seq, sent_at in tuple(self.pending_probe_times.items()):
            if now - sent_at >= 2:
                self.pending_probe_times.pop(old_seq, None)
                self.pending_probes.pop(old_seq, None)
                self.log.event('UDP_TIMEOUT', seq=old_seq)
        if (self.config['role'] == 'client' and
                now - self.last_send >= self.config.get('measurement', {}).get('probe_interval_s', 1.0)):
            self.sent += 1
            nonce = secrets.token_hex(8)
            self.pending_probes[self.sent] = nonce
            self.pending_probe_times[self.sent] = now
            for old_seq in tuple(self.pending_probes):
                if old_seq < self.sent - 64:
                    del self.pending_probes[old_seq]
                    self.pending_probe_times.pop(old_seq, None)
            self._send({'kind': 'probe', 'seq': self.sent, 'nonce': nonce,
                        'epoch': self.probe_epoch, 'sender': self.config['node_id']}, self.gateway)
            self.log.event('UDP_SENT', seq=self.sent, destination=self.gateway)
            self.last_send = now
        if self.passed() and not self._stable_logged:
            self._stable_logged = True
            self.log.event('UDP_STABLE', role=self.config['role'],
                           delivered=(self.received if self.config['role'] == 'go' else self.acks))
        traffic = self.config.get('traffic', {})
        rate = traffic.get('offered_kbps', 0)
        if self.config['role'] == 'client' and rate and self._stable_logged:
            interval = traffic.get('payload_bytes', 512) * 8 / (rate * 1000)
            if self._next_load is None:
                self._next_load = now
                self._window_start = now
                self.log.event('UDP_LOAD_START', role='client', destination=self.gateway)
            # Bound catch-up after a stalled event loop; actual offered bytes
            # are recorded, so skipped sends cannot masquerade as radio loss.
            for _ in range(32):
                if self._next_load > now:
                    break
                self.load_sent += 1
                size = traffic.get('payload_bytes', 512)
                message = {'kind': 'load', 'seq': self.load_sent, 'padding': ''}
                base = len(json.dumps(dict(message, run_id=self.config['run_id']),
                                      separators=(',', ':')).encode())
                message['padding'] = 'x' * (size - base)
                sent_bytes = self._send(message, self.gateway)
                self.load_sent_bytes += sent_bytes
                self._window_sent += 1
                self._window_sent_bytes += sent_bytes
                self._next_load += interval
            if self._next_load <= now:
                self._next_load = now + interval
        if self._window_start is not None and now - self._window_start >= 1:
            self._flush_window(now)

    def _send(self, payload, target):
        payload['run_id'] = self.config['run_id']
        raw = json.dumps(payload, separators=(',', ':')).encode()
        self.sock.sendto(raw, (target, self.config['port']))
        return len(raw)

    def _flush_window(self, now):
        if self._window_start is None:
            return
        if self.config.get('traffic', {}).get('offered_kbps', 0):
            self.log.event('UDP_LOAD_WINDOW', role=self.config['role'],
                           duration_s=round(now - self._window_start, 3),
                           sent=self._window_sent, sent_bytes=self._window_sent_bytes,
                           received=self._window_received,
                           received_bytes=self._window_received_bytes)
        self._window_start = now
        self._window_sent = self._window_received = 0
        self._window_sent_bytes = self._window_received_bytes = 0

    def send_control(self, kind, nonce, target_node, address, **fields):
        if not self.sock:
            raise RuntimeError('P2P data socket unavailable for handoff')
        self._send({'kind': kind, 'nonce': nonce, 'target': target_node,
                    'sender': self.config['node_id'], **fields}, address)

    def pop_control(self):
        messages = list(self.control_messages)
        self.control_messages.clear()
        return messages

    def passed(self):
        required = self.config.get('measurement', {}).get('stable_probes', 3)
        window = self.config.get('measurement', {}).get('stable_window_s', 5.0)
        return (self._delivery_streak >= required and
                self._streak_started is not None and
                time.monotonic() - self._streak_started <= window and
                time.monotonic() - self.last_delivery < 5)

    def stop(self):
        if self._window_start is not None:
            self._flush_window(time.monotonic())
            self._window_start = None
        if self.sock:
            self.sock.close()
            self.sock = None
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        if self.static_address and self.interface:
            run(['ip', '-4', 'address', 'del', self.static_address,
                 'dev', self.interface], check=False)
            self.static_address = None
