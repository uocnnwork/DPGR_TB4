"""Immutable payload jobs: capture/create once and retry the same bytes."""
from dataclasses import dataclass, asdict
import hashlib
import json
import os
from pathlib import Path
import secrets
import threading
import time


@dataclass(frozen=True)
class ImageJob:
    job_id: str
    source: str
    destination: str
    capture_utc_ns: int
    release_utc_ns: int
    deadline_utc_ns: int
    size_bytes: int
    sha256: str
    image_path: str


class JobSpool:
    def __init__(self, root, run_id, robot_id, max_image_bytes):
        self.folder = Path(root).expanduser() / run_id / robot_id
        self.folder.mkdir(parents=True, exist_ok=True)
        os.chmod(self.folder, 0o700)
        self.max_image_bytes = max_image_bytes

    def create(self, source, destination, jpeg, capture_utc_ns, deadline_s,
               payload_kind='jpeg'):
        if payload_kind not in ('jpeg', 'binary'):
            raise ValueError('unsupported payload kind')
        if not jpeg or len(jpeg) > self.max_image_bytes or (
                payload_kind == 'jpeg' and not jpeg.startswith(b'\xff\xd8')):
            raise ValueError('invalid or oversized payload')
        release = time.time_ns()
        if capture_utc_ns > release + 1_000_000_000:
            raise ValueError('camera timestamp in future')
        job_id = secrets.token_hex(12)
        path = self.folder / (job_id + ('.jpg' if payload_kind == 'jpeg' else '.bin'))
        with path.open('xb') as f:
            os.chmod(path, 0o600)
            f.write(jpeg)
            f.flush()
            os.fsync(f.fileno())
        result = ImageJob(job_id, source, destination, capture_utc_ns, release,
                          release + int(deadline_s * 1e9), len(jpeg),
                          hashlib.sha256(jpeg).hexdigest(), str(path))
        meta = self.folder / (job_id + '.json')
        with meta.open('x') as f:
            json.dump(asdict(result), f, sort_keys=True)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        return result

    @staticmethod
    def read_bytes(job):
        data = Path(job.image_path).read_bytes()
        if len(data) != job.size_bytes or hashlib.sha256(data).hexdigest() != job.sha256:
            raise IOError('spooled payload changed')
        return data


class FrameStore:
    """Trigger consumes only a frame captured after the demand formed."""
    def __init__(self):
        self.lock = threading.Condition()
        self.frame = None
        self.capture_utc_ns = 0
        self.serial = 0

    def update(self, jpeg, capture_utc_ns):
        with self.lock:
            self.frame = bytes(jpeg)
            self.capture_utc_ns = capture_utc_ns
            self.serial += 1
            self.lock.notify_all()

    def wait_new(self, trigger_utc_ns, timeout_s):
        end = time.monotonic() + timeout_s
        with self.lock:
            while self.capture_utc_ns < trigger_utc_ns or not self.frame:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('no fresh camera frame after demand trigger')
                self.lock.wait(remaining)
            return self.frame, self.capture_utc_ns


class RawFrameStore:
    """Latest uncompressed BGR8 preview frame for the opt-in WFD RAW pilot."""
    def __init__(self):
        self.lock = threading.Condition()
        self.frame = None
        self.capture_utc_ns = 0

    def update(self, data, stamp_ns, width, height, step):
        with self.lock:
            self.frame = (bytes(data), int(stamp_ns), int(width), int(height), int(step))
            self.capture_utc_ns = int(stamp_ns)
            self.lock.notify_all()

    def wait_new(self, trigger_utc_ns, timeout_s):
        end = time.monotonic() + timeout_s
        with self.lock:
            while self.capture_utc_ns < trigger_utc_ns or self.frame is None:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('no fresh uncompressed camera frame')
                self.lock.wait(remaining)
            return self.frame
