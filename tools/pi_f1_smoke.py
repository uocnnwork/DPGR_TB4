#!/usr/bin/env python3
"""Pi-only F1 software smoke. The three peers here are loopback, not WFD peers.

Run this separately on P1/P2/P3. It never changes Wi-Fi or requires ROS.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dpgr_tb4.jobs import FrameStore, JobSpool
from dpgr_tb4.telemetry import EventLog
from dpgr_tb4.transport import GroupSnapshot, ImageTransport, Membership


class NullLog:
    def event(self, *_args, **_kwargs):
        pass


def source_hash():
    digest = hashlib.sha256()
    for path in sorted((ROOT / 'dpgr_tb4').glob('*.py')):
        digest.update(path.name.encode() + b'\0' + path.read_bytes())
    return digest.hexdigest()


def run(robot_id, run_id):
    if robot_id not in ('P1', 'P2', 'P3'):
        raise ValueError('Pi pilot identity must be P1, P2 or P3')
    manifest = {'run_id': run_id, 'robot_id': robot_id,
                'scope': 'pi_f1_loopback_software_only', 'source_sha256': source_hash(),
                'config_sha256': hashlib.sha256((ROOT / 'config/pi_pilot.yaml').read_bytes()).hexdigest(),
                'wfd_tested': False, 'ros_tested': False, 'camera_tested': False}
    log = EventLog(ROOT / 'logs', run_id, robot_id, manifest)
    services = {}
    try:
        log.event('PI_SMOKE_STARTED', network='loopback', hardware_camera=False)
        frame = (ROOT / 'tests/fixtures/pi-smoke.jpg').read_bytes()
        frames = FrameStore()
        trigger = time.time_ns()
        frames.update(frame, trigger - 1)
        try:
            frames.wait_new(trigger, .01)
            raise AssertionError('old frame was incorrectly accepted')
        except TimeoutError:
            pass
        capture_ns = time.time_ns()
        frames.update(frame, capture_ns)
        jpeg, stamp = frames.wait_new(trigger, .2)
        destination = 'P3' if robot_id != 'P3' else 'P2'
        spool = JobSpool(ROOT / 'spool', run_id, robot_id, 5_000_000)
        job = spool.create(robot_id, destination, jpeg, stamp, 60)
        log.event('IMAGE_SPOOLED', job_id=job.job_id, destination=destination,
                  sha256=job.sha256, bytes=job.size_bytes, synthetic_frame=True)

        addresses = {'P1': '127.0.0.1', 'P2': '127.0.0.2', 'P3': '127.0.0.3'}
        for rid, addr in addresses.items():
            membership = Membership()
            membership.set(GroupSnapshot('GO' if rid == 'P1' else 'CLIENT',
                                         'pi-loopback', 1, 'P1', addresses['P1'],
                                         dict(addresses)))
            # Loopback aliases are legal bind targets on Linux, but are not
            # listed by `ip addr`; this patch is confined to this smoke tool.
            with patch('dpgr_tb4.transport.interface_has_address', return_value=True):
                services[rid] = ImageTransport(
                    rid, run_id, 'lo', addr, 42437, ROOT / 'spool' / run_id / 'rx' / rid,
                    membership, log if rid == robot_id else NullLog(), timeout_s=3)
        for service in services.values():
            service.start()
        if robot_id != 'P1':
            reply = services[robot_id].send_status('pi-smoke-demand', [
                {'job_id': job.job_id, 'destination': destination,
                 'bytes': job.size_bytes, 'deadline_utc_ns': job.deadline_utc_ns}])
            if reply.get('type') != 'STATUS_ACK':
                raise AssertionError('STATUS did not reach local GO')
        reply = services[robot_id].send_image(job, spool.read_bytes(job))
        if (reply.get('type') != 'APP_ACK' or reply.get('receiver') != destination or
                reply.get('sha256') != job.sha256):
            raise AssertionError('image ACK/hash mismatch')
        log.event('PI_SMOKE_PASS', job_id=job.job_id, receiver=destination,
                  sha256=job.sha256, network='loopback')
        return {'passed': True, 'robot_id': robot_id, 'run_id': run_id,
                'image_bytes': job.size_bytes, 'image_sha256': job.sha256,
                'source_sha256': manifest['source_sha256'], 'network': 'loopback'}
    finally:
        for service in services.values():
            service.stop()
        log.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--robot-id', required=True)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.robot_id, args.run_id), sort_keys=True))
