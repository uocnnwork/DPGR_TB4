"""Image and STATUS over one verified WFD IP interface, never over management IP."""
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import threading
import time

from .config import canonical_hash


MAX_HEADER = 8192


class DeferredTransfer(ValueError):
    """The old GO has frozen this member for MOVE; retry after roster refresh."""


def recv_exact(sock, count):
    chunks = []
    while count:
        part = sock.recv(min(count, 65536))
        if not part:
            raise ConnectionError('truncated WFD stream')
        chunks.append(part)
        count -= len(part)
    return b''.join(chunks)


def send_header(sock, obj):
    raw = json.dumps(obj, separators=(',', ':'), sort_keys=True).encode()
    if len(raw) > MAX_HEADER:
        raise ValueError('header too large')
    sock.sendall(struct.pack('!I', len(raw)) + raw)


def read_header(sock):
    size = struct.unpack('!I', recv_exact(sock, 4))[0]
    if size < 2 or size > MAX_HEADER:
        raise ValueError('invalid header size')
    obj = json.loads(recv_exact(sock, size))
    if not isinstance(obj, dict):
        raise ValueError('invalid header object')
    return obj


def interface_has_address(interface, address):
    # Direct kernel query avoids spawning `ip` for every STATUS packet. On TB4,
    # repeated subprocess queries stalled and exhausted TCP handler threads.
    if not interface or len(interface.encode()) > 15:
        return False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            raw = fcntl.ioctl(probe.fileno(), 0x8915,
                              struct.pack('256s', interface.encode()))
        return socket.inet_ntoa(raw[20:24]) == address
    except OSError:
        return False


@dataclass(frozen=True)
class GroupSnapshot:
    role: str  # GO / CLIENT / DISCONNECTED
    group_id: str
    epoch: int
    go_id: str
    go_ip: str
    members: dict  # robot_id -> WFD IPv4; source is fresh STATUS/observed group only

    def same_group(self, robot_id):
        return robot_id in self.members or robot_id == self.go_id


class Membership:
    def __init__(self):
        self.lock = threading.RLock()
        self.state = GroupSnapshot('DISCONNECTED', '', 0, '', '', {})

    def set(self, state):
        if state.role not in ('GO', 'CLIENT', 'DISCONNECTED'):
            raise ValueError('invalid role')
        with self.lock:
            self.state = state

    def get(self):
        with self.lock:
            s = self.state
            return GroupSnapshot(s.role, s.group_id, s.epoch, s.go_id,
                                 s.go_ip, dict(s.members))


class ImageTransport:
    def __init__(self, robot_id, run_id, interface, bind_address, port,
                 spool_dir, membership, telemetry, max_payload_bytes=5_000_000,
                 timeout_s=15, member_admission=None, on_status=None,
                 test_drop_first_app_ack=False, test_image_ack_delay_s=0,
                 on_image_ack_sent=None, custody_store=None,
                 custody_admission=None, go_pose_provider=None,
                 payload_allowed=None, startup_ready_provider=None,
                 on_status_wake=None, on_member_idle=None,
                 on_local_idle=None):
        if not interface or not bind_address:
            raise ValueError('WFD interface and address required')
        if not interface_has_address(interface, bind_address):
            raise RuntimeError('bind address is not on WFD interface')
        self.robot_id, self.run_id = robot_id, run_id
        self.interface, self.bind_address, self.port = interface, bind_address, port
        self.spool_dir = Path(spool_dir)
        self.spool_dir.mkdir(parents=True, exist_ok=True)
        self.membership, self.telemetry = membership, telemetry
        self.max_payload_bytes, self.timeout_s = max_payload_bytes, timeout_s
        self.server = None
        self.stop_event = threading.Event()
        self.thread = None
        self.received = {}
        self.member_admission = member_admission
        self.on_status = on_status
        self.go_pose_provider = go_pose_provider
        self.startup_ready_provider = startup_ready_provider
        self.payload_allowed = payload_allowed
        self.on_image_ack_sent = on_image_ack_sent
        self.on_status_wake = on_status_wake
        self.on_member_idle = on_member_idle
        self.on_local_idle = on_local_idle
        self.custody_store = custody_store
        self.custody_admission = custody_admission
        self.test_drop_first_app_ack = bool(test_drop_first_app_ack)
        self.test_image_ack_delay_s = float(test_image_ack_delay_s)
        self._test_ack_dropped = False
        self._test_ack_lock = threading.Lock()
        self._traffic_lock = threading.RLock()
        self._active_images = {}
        self._active_job_ids = {}
        self._unacked_bytes = {}
        self._frozen = set()

    def active_for(self, robot_id):
        with self._traffic_lock:
            return self._active_images.get(robot_id, 0)

    def freeze(self, robot_id):
        with self._traffic_lock:
            self._frozen.add(robot_id)
            return (self._active_images.get(robot_id, 0) == 0 and
                    self._unacked_bytes.get(robot_id, 0) == 0)

    def bytes_unacked_for(self, robot_id):
        with self._traffic_lock:
            return self._unacked_bytes.get(robot_id, 0)

    def active_transfer_ids_for(self, robot_id):
        with self._traffic_lock:
            return sorted(self._active_job_ids.get(robot_id, {}))

    def _track_image(self, participants, byte_delta, active_delta, job_id=None):
        if not hasattr(self, '_active_job_ids'):
            self._active_job_ids = {}
        for rid in participants:
            self._active_images[rid] = self._active_images.get(rid, 0) + active_delta
            self._unacked_bytes[rid] = self._unacked_bytes.get(rid, 0) + byte_delta
            if job_id:
                jobs = self._active_job_ids.setdefault(rid, {})
                jobs[job_id] = jobs.get(job_id, 0) + active_delta
                if not jobs[job_id]:
                    jobs.pop(job_id)
                if not jobs:
                    self._active_job_ids.pop(rid)
            if not self._active_images[rid]:
                self._active_images.pop(rid)
            if not self._unacked_bytes[rid]:
                self._unacked_bytes.pop(rid)

    def _idle_frozen_members(self, participants):
        """Caller holds _traffic_lock; callbacks run only after releasing it."""
        return [rid for rid in participants if rid in self._frozen and
                not self._active_images.get(rid, 0) and
                not self._unacked_bytes.get(rid, 0)]

    def _report_idle_members(self, members):
        if self.on_member_idle:
            for rid in members:
                self.on_member_idle(rid)
        if (self.on_local_idle and not self.active_for(self.robot_id) and
                not self.bytes_unacked_for(self.robot_id)):
            self.on_local_idle()

    def unfreeze(self, robot_id):
        with self._traffic_lock:
            self._frozen.discard(robot_id)

    def _bind_device(self, sock):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE,
                        self.interface.encode() + b'\0')

    def start(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._bind_device(server)
        server.bind((self.bind_address, self.port))
        server.listen(16)
        server.settimeout(1)
        self.server = server
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.server:
            self.server.close()
        if self.thread:
            self.thread.join(timeout=3)

    def _serve(self):
        while not self.stop_event.is_set():
            try:
                conn, addr = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn, addr[0]), daemon=True).start()

    def _handle(self, conn, peer_ip):
        with conn:
            conn.settimeout(self.timeout_s)
            try:
                local_ip = conn.getsockname()[0]
                if local_ip != self.bind_address or not interface_has_address(
                        self.interface, local_ip):
                    raise ValueError('accepted socket is not on WFD interface')
                header = read_header(conn)
                self.telemetry.event('WFD_SOCKET_RX', interface=self.interface,
                                     local_ip=local_ip, peer_ip=peer_ip,
                                     message_type=header.get('type'))
                if header.get('run_id') != self.run_id:
                    raise ValueError('wrong run')
                if header.get('type') == 'STATUS':
                    response = self._status(header, peer_ip)
                elif header.get('type') == 'STATUS_WAKE':
                    response = self._status_wake(header, peer_ip)
                elif header.get('type') in ('IMAGE', 'CUSTODY'):
                    if self.payload_allowed and not self.payload_allowed(
                            header.get('source')):
                        send_header(conn, {'ok': False, 'type': 'DEFER',
                                           'reason': 'outside_virtual_coverage'})
                        return
                    participants = ({header.get('source'), header.get('relay')}
                                    if header['type'] == 'CUSTODY' else
                                    {header.get('source'), header.get('destination')})
                    image_bytes = header.get('size_bytes')
                    image_bytes = image_bytes if type(image_bytes) is int and image_bytes > 0 else 0
                    with self._traffic_lock:
                        if self.membership.get().role == 'GO' and participants & self._frozen:
                            self.telemetry.event('IMAGE_DEFERRED', job_id=header.get('job_id'),
                                                 source=header.get('source'),
                                                 destination=header.get('destination'),
                                                 reason='member_frozen_for_move')
                            send_header(conn, {'ok': False, 'type': 'DEFER',
                                               'reason': 'member_frozen_for_move'})
                            return
                        self._track_image(participants, image_bytes, 1,
                                          header.get('job_id'))
                    try:
                        response = (self._image(header, conn, peer_ip)
                                    if header['type'] == 'IMAGE' else
                                    self._custody(header, conn, peer_ip))
                        if (response.get('type') == 'APP_ACK' and
                                self.test_drop_first_app_ack):
                            with self._test_ack_lock:
                                if not self._test_ack_dropped:
                                    self._test_ack_dropped = True
                                    self.telemetry.event('TEST_APP_ACK_DROPPED',
                                                         job_id=response.get('job_id'))
                                    return
                        send_header(conn, response)
                        if response.get('type') == 'APP_ACK' and self.on_image_ack_sent:
                            self.on_image_ack_sent(response['job_id'])
                        return
                    finally:
                        with self._traffic_lock:
                            self._track_image(participants, -image_bytes, -1,
                                              header.get('job_id'))
                            idle_members = self._idle_frozen_members(participants)
                        self._report_idle_members(idle_members)
                else:
                    raise ValueError('unknown WFD message')
                send_header(conn, response)
            except (OSError, ValueError, KeyError, ConnectionError,
                    subprocess.TimeoutExpired) as exc:
                self.telemetry.event('WFD_RX_REJECTED', reason=type(exc).__name__,
                                     detail=str(exc)[:120], peer_ip=peer_ip)
                try:
                    send_header(conn, {'ok': False, 'reason': str(exc)[:80]})
                except OSError:
                    pass

    def _status(self, header, peer_ip):
        state = self.membership.get()
        src = header['source']
        jobs = header.get('jobs', [])
        if (not isinstance(src, str) or not isinstance(jobs, list) or
                len(jobs) > 8 or not isinstance(header.get('demand_digest'), str)):
            raise ValueError('invalid STATUS fields')
        if header['demand_digest'] != canonical_hash(jobs):
            raise ValueError('STATUS demand digest mismatch')
        if state.role != 'GO' or header.get('group_id') != state.group_id or src == self.robot_id:
            raise ValueError('STATUS outside local GO group')
        # A source may update only its own WFD address; association must have
        # already placed it in the locally observed membership set.
        if src not in state.members:
            if self.member_admission is None or not self.member_admission(src, peer_ip):
                raise ValueError('STATUS from unassociated local member')
            state.members[src] = peer_ip
            self.membership.set(state)
            self.telemetry.event('LOCAL_MEMBER_ADMITTED', member_id=src,
                                 wfd_ip=peer_ip, group_id=state.group_id)
        if state.members[src] != peer_ip:
            if self.member_admission is None or not self.member_admission(src, peer_ip):
                raise ValueError('STATUS address differs from observed WFD address')
            state.members[src] = peer_ip
            self.membership.set(state)
        self.telemetry.event('STATUS_RX', source=src, bytes=0,
                             digest=header.get('demand_digest', ''),
                             job_count=len(jobs))
        if self.on_status:
            pose = header.get('pose')
            control = self.on_status(src, jobs, header.get('move_ack'), pose,
                                     header.get('p2p_device_mac'),
                                     header.get('persistent_go_ids'))
        else:
            control = None
        response = {'ok': True, 'type': 'STATUS_ACK', 'group_id': state.group_id,
                    'epoch': state.epoch,
                    'members': sorted(set(state.members) | {self.robot_id})}
        if self.startup_ready_provider is not None:
            response['startup_ready'] = bool(self.startup_ready_provider())
        if control:
            response['move'] = control
        if self.go_pose_provider:
            go_pose = self.go_pose_provider()
            if go_pose is not None:
                response['go_pose'] = go_pose
        return response

    def _status_wake(self, header, peer_ip):
        """A WFD-only hint to report STATUS now; it never changes membership."""
        state = self.membership.get()
        wake_id = header.get('wake_id')
        if (state.role != 'CLIENT' or not state.group_id or
                header.get('group_id') != state.group_id or
                header.get('source') != state.go_id or
                header.get('target') != self.robot_id or
                peer_ip != state.go_ip or
                not isinstance(wake_id, str) or not 1 <= len(wake_id) <= 64):
            raise ValueError('STATUS_WAKE outside current GO group')
        self.telemetry.event('STATUS_WAKE_RX', wake_id=wake_id,
                             source=state.go_id)
        if self.on_status_wake:
            self.on_status_wake()
        return {'ok': True, 'type': 'STATUS_WAKE_ACK', 'wake_id': wake_id}

    def send_status_wake(self, client_id, wake_id):
        state = self.membership.get()
        address = state.members.get(client_id)
        if (state.role != 'GO' or not state.group_id or not address or
                client_id == self.robot_id):
            raise ValueError('STATUS_WAKE target is not a current local Client')
        response = self._send(address, {
            'type': 'STATUS_WAKE', 'run_id': self.run_id,
            'source': self.robot_id, 'target': client_id,
            'group_id': state.group_id, 'wake_id': wake_id})
        if (response.get('type') != 'STATUS_WAKE_ACK' or not response.get('ok') or
                response.get('wake_id') != wake_id):
            raise ValueError('STATUS_WAKE was not acknowledged by Client')
        self.telemetry.event('STATUS_WAKE_TX', wake_id=wake_id,
                             client=client_id)
        return response

    def _image(self, header, conn, peer_ip):
        state = self.membership.get()
        src, dst = header['source'], header['destination']
        n = header['size_bytes']
        if type(n) is not int or n < 1 or n > self.max_payload_bytes:
            raise ValueError('image size invalid')
        if not isinstance(src, str) or not isinstance(dst, str) or not isinstance(
                header.get('sha256'), str):
            raise ValueError('image identity/hash invalid')
        if header.get('group_id') != state.group_id or not state.group_id:
            raise ValueError('image from another group')
        if dst != self.robot_id and state.role != 'GO':
            raise ValueError('only local GO may forward client image')
        if (src not in state.members and src != state.go_id and
                not (state.role == 'CLIENT' and peer_ip == state.go_ip)):
            raise ValueError('source not in group')
        expected_ip = state.members.get(src, state.go_ip)
        if peer_ip != expected_ip and not (state.role == 'CLIENT' and peer_ip == state.go_ip):
            raise ValueError('source not reachable via expected WFD peer')
        send_header(conn, {'ok': True, 'type': 'IMAGE_READY'})
        data = recv_exact(conn, n)
        digest = hashlib.sha256(data).hexdigest()
        if digest != header['sha256']:
            raise ValueError('image hash mismatch')
        job_id = header['job_id']
        if not isinstance(job_id, str) or len(job_id) > 64 or not job_id.isalnum():
            raise ValueError('invalid job ID')
        if dst != self.robot_id:
            if dst not in state.members:
                raise ValueError('destination not in local group')
            self.telemetry.event('IMAGE_RELAY', job_id=job_id, source=src,
                                 origin_source=header.get('origin_source', src),
                                 custody_tx=header.get('custody_tx'),
                                 destination=dst, bytes=n)
            return self._send(state.members[dst], header, data)
        payload_kind = header.get('payload_kind', 'jpeg')
        if payload_kind not in ('jpeg', 'binary'):
            raise ValueError('unsupported payload kind')
        path = self.spool_dir / (job_id + ('.jpg' if payload_kind == 'jpeg' else '.bin'))
        if path.exists():
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError('duplicate job with different content')
        else:
            with path.open('xb') as f:
                os.chmod(path, 0o600)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        ack = {'ok': True, 'type': 'APP_ACK', 'job_id': job_id,
               'receiver': self.robot_id, 'sha256': digest, 'bytes': n,
               'utc_ns': time.time_ns()}
        self.telemetry.event('IMAGE_RX_VERIFIED', job_id=job_id, source=src,
                             origin_source=header.get('origin_source', src),
                             custody_tx=header.get('custody_tx'),
                             bytes=n, sha256=digest, peer_ip=peer_ip)
        if header.get('custody_tx'):
            self.telemetry.event('DEST_IMAGE_VERIFIED', job_id=job_id,
                                 origin_source=header.get('origin_source'),
                                 transaction_id=header['custody_tx'],
                                 bytes=n, sha256=digest)
        if self.test_image_ack_delay_s > 0:
            self.telemetry.event('TEST_IMAGE_ACK_DELAY', job_id=job_id,
                                 delay_s=self.test_image_ack_delay_s)
            time.sleep(self.test_image_ack_delay_s)
        return ack

    def _custody(self, header, conn, peer_ip):
        state = self.membership.get()
        source, relay = header.get('source'), header.get('relay')
        size = header.get('size_bytes')
        if (state.role == 'DISCONNECTED' or not state.group_id or
                header.get('group_id') != state.group_id or
                header.get('old_epoch') != state.epoch or
                not isinstance(source, str) or not isinstance(relay, str) or
                not state.same_group(source) or not state.same_group(relay) or
                type(size) is not int or size < 1 or size > self.max_payload_bytes):
            raise ValueError('custody outside local group or oversize')
        expected = state.members.get(source, state.go_ip)
        if peer_ip != expected and not (state.role == 'CLIENT' and peer_ip == state.go_ip):
            raise ValueError('custody source not on expected WFD peer')
        if relay != self.robot_id and state.role != 'GO':
            raise ValueError('only GO may forward custody')
        if (relay != self.robot_id and
                (not self.custody_admission or
                 not self.custody_admission(header))):
            raise ValueError('custody not admitted by old GO')
        if relay == self.robot_id and not self.custody_store:
            raise ValueError('custody receiver disabled')
        send_header(conn, {'ok': True, 'type': 'IMAGE_READY'})
        data = recv_exact(conn, size)
        if hashlib.sha256(data).hexdigest() != header.get('sha256'):
            raise ValueError('custody hash mismatch')
        if relay != self.robot_id:
            self.telemetry.event('CUSTODY_FORWARD', job_id=header.get('job_id'),
                                 relay=relay, bytes=size)
            return self._send(state.members[relay], header, data)
        record, created = self.custody_store.accept(header, data)
        self.telemetry.event('CUSTODY_VERIFIED', job_id=record.job_id,
                             transaction_id=record.transaction_id,
                             source=source, destination=record.destination,
                             bytes=size, sha256=record.sha256, created=created)
        return {'ok': True, 'type': 'CUSTODY_ACK', 'job_id': record.job_id,
                'transaction_id': record.transaction_id, 'relay': relay,
                'sha256': record.sha256, 'bytes': size}

    def _send(self, address, header, data=b''):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            self._bind_device(sock)
            sock.bind((self.bind_address, 0))
            sock.settimeout(self.timeout_s)
            sock.connect((address, self.port))
            local_ip = sock.getsockname()[0]
            if local_ip != self.bind_address or not interface_has_address(
                    self.interface, local_ip):
                raise ValueError('outbound socket is not on WFD interface')
            self.telemetry.event('WFD_SOCKET_TX', interface=self.interface,
                                 local_ip=local_ip, peer_ip=address,
                                 message_type=header.get('type'))
            send_header(sock, header)
            if header.get('type') in ('IMAGE', 'CUSTODY'):
                readiness = read_header(sock)
                if readiness.get('type') == 'DEFER':
                    self.telemetry.event('IMAGE_DEFERRED', job_id=header.get('job_id'),
                                         source=header.get('source'),
                                         destination=header.get('destination'),
                                         reason=readiness.get('reason'))
                    raise DeferredTransfer('image deferred until membership refresh')
                if readiness.get('type') != 'IMAGE_READY' or not readiness.get('ok'):
                    raise ValueError('image receiver rejected preflight')
            if data:
                sock.sendall(data)
            return read_header(sock)

    def send_status(self, digest, jobs=None, move_ack=None, pose=None,
                    p2p_device_mac=None, persistent_go_ids=None):
        state = self.membership.get()
        if state.role != 'CLIENT' or not state.go_ip:
            return {'ok': False, 'reason': 'not_client_with_go'}
        header = {'type': 'STATUS', 'run_id': self.run_id,
                                            'source': self.robot_id,
                                            'group_id': state.group_id,
                                            'demand_digest': digest,
                                            'jobs': jobs or [], 'move_ack': move_ack}
        if pose is not None:
            header['pose'] = pose
        if p2p_device_mac is not None:
            header['p2p_device_mac'] = p2p_device_mac
        if persistent_go_ids is not None:
            header['persistent_go_ids'] = sorted(persistent_go_ids)
        response = self._send(state.go_ip, header)
        if (response.get('ok') and response.get('group_id') == state.group_id and
            isinstance(response.get('epoch'), int) and
            response['epoch'] >= state.epoch and
            isinstance(response.get('members'), list)):
            # Only the current GO's WFD response may add IDs to the local roster.
            members = {rid: state.members.get(rid, '') for rid in response['members']
                       if isinstance(rid, str)}
            members[self.robot_id] = self.bind_address
            self.membership.set(GroupSnapshot('CLIENT', state.group_id, response['epoch'],
                                              state.go_id, state.go_ip, members))
        return response

    def send_image(self, job, data, *, origin_source=None, custody_tx=None):
        state = self.membership.get()
        if (getattr(self, 'payload_allowed', None) and
                not self.payload_allowed(job.destination)):
            raise DeferredTransfer('outside virtual coverage or pose not verified')
        if not state.group_id or not state.same_group(job.destination):
            raise ValueError('job destination not in current group')
        if hashlib.sha256(data).hexdigest() != job.sha256:
            raise ValueError('source image hash mismatch')
        if state.role == 'CLIENT':
            address = state.go_ip
        elif state.role == 'GO':
            address = state.members.get(job.destination)
        else:
            raise ValueError('disconnected')
        if not address:
            raise ValueError('no current WFD address for destination')
        header = {'type': 'IMAGE', 'run_id': self.run_id, 'source': job.source,
                  'destination': job.destination, 'group_id': state.group_id,
                  'job_id': job.job_id, 'size_bytes': job.size_bytes,
                  'sha256': job.sha256,
                  'payload_kind': ('binary' if getattr(job, 'image_path', '').endswith('.bin')
                                   else 'jpeg')}
        if origin_source and origin_source != job.source:
            header['origin_source'] = origin_source
            header['custody_tx'] = custody_tx
        with self._traffic_lock:
            if ({job.source, job.destination} & self._frozen):
                self.telemetry.event('IMAGE_DEFERRED', job_id=job.job_id,
                                     source=job.source, destination=job.destination,
                                     reason='member_frozen_for_move')
                raise DeferredTransfer('member frozen for MOVE')
            self._track_image({job.source, job.destination}, job.size_bytes, 1,
                              job.job_id)
        try:
            self.telemetry.event('IMAGE_TX', job_id=job.job_id,
                                 destination=job.destination, bytes=len(data), via_ip=address)
            reply = self._send(address, header, data)
        finally:
            with self._traffic_lock:
                self._track_image({job.source, job.destination}, -job.size_bytes, -1,
                                  job.job_id)
                idle_members = self._idle_frozen_members(
                    {job.source, job.destination})
            self._report_idle_members(idle_members)
        if (reply.get('type') != 'APP_ACK' or reply.get('job_id') != job.job_id or
            reply.get('sha256') != job.sha256 or reply.get('receiver') != job.destination):
            raise ValueError('missing or invalid end-to-end APP_ACK')
        self.telemetry.event('IMAGE_ACK', job_id=job.job_id,
                             destination=job.destination, bytes=job.size_bytes,
                             receiver_utc_ns=reply.get('utc_ns'))
        return reply

    def send_custody(self, job, relay, transaction_id, old_go, target_go,
                     target_epoch, data):
        state = self.membership.get()
        if (getattr(self, 'payload_allowed', None) and
                not self.payload_allowed(relay)):
            raise DeferredTransfer('outside virtual coverage or pose not verified')
        if (state.role not in ('GO', 'CLIENT') or state.go_id != old_go or
                not state.same_group(relay) or relay == self.robot_id or
                type(target_epoch) is not int or target_epoch < 0 or
                time.time_ns() >= job.deadline_utc_ns or
                len(data) != job.size_bytes or
                hashlib.sha256(data).hexdigest() != job.sha256):
            raise ValueError('custody preconditions not met')
        header = {'type': 'CUSTODY', 'run_id': self.run_id,
                  'group_id': state.group_id, 'job_id': job.job_id,
                  'transaction_id': transaction_id, 'source': job.source,
                  'destination': job.destination, 'relay': relay,
                  'old_go': old_go, 'target_go': target_go,
                  'old_group': state.group_id, 'old_epoch': state.epoch,
                  'target_epoch': target_epoch,
                  'release_utc_ns': job.release_utc_ns,
                  'deadline_utc_ns': job.deadline_utc_ns,
                  'size_bytes': job.size_bytes, 'sha256': job.sha256}
        self.telemetry.event('CUSTODY_TX', job_id=job.job_id,
                             transaction_id=transaction_id, relay=relay,
                             bytes=job.size_bytes, sha256=job.sha256)
        address = state.go_ip if state.role == 'CLIENT' else state.members.get(relay)
        if not address:
            raise ValueError('relay has no WFD address')
        response = self._send(address, header, data)
        if (response.get('type') != 'CUSTODY_ACK' or
                response.get('job_id') != job.job_id or
                response.get('transaction_id') != transaction_id or
                response.get('relay') != relay or
                response.get('sha256') != job.sha256 or
                response.get('bytes') != job.size_bytes):
            raise ValueError('custody ACK mismatch')
        self.telemetry.event('CUSTODY_ACK', job_id=job.job_id,
                             transaction_id=transaction_id, relay=relay,
                             bytes=job.size_bytes, sha256=job.sha256)
        return response
