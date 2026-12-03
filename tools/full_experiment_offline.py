#!/usr/bin/env python3
"""Collect and inspect a five-robot DPGR experiment after radios are restored.

Observer photos/video never enter the main JOB_RELEASED delivery denominator.
The program does not start robots, Wi-Fi Direct, ROS, or motion.
"""
import argparse
from collections import defaultdict
import getpass
import hashlib
import json
from pathlib import Path
import shlex
import statistics
import sys

import yaml

from f1_4_remote import remote
from f2_1_trial import _rsync_pull, REMOTE_HASH_SCRIPT
from f2_audit import read_events

ROOT = Path(__file__).resolve().parents[1]
NODES = tuple(f'R{i}' for i in range(1, 6))


def robot_events(folder, run_id):
    return {rid: read_events(folder.parent, run_id, rid)[1] for rid in NODES}


def media_events(folder, run_id):
    path = folder / 'pi5-media-events.jsonl'
    if not path.exists():
        return []
    return [row for line in path.open(encoding='utf-8')
            if (row := json.loads(line)).get('run_id') == run_id]


def collect(args):
    """Copy logs after the run; preserve per-robot hashes and restore proof."""
    import run_pi5_selective_live as live
    from f2_1_trial import ROBOTS
    robot_password = getpass.getpass('Robot SSH password: ')
    pi5_password = getpass.getpass('Pi5 SSH password: ')
    folder = args.out / args.run_id
    folder.mkdir(parents=True, exist_ok=True)
    report = {'run_id': args.run_id, 'robots': {}, 'complete': True}
    for rid in NODES:
        ip = ROBOTS[rid]['ip']
        local = folder / rid
        local.mkdir(exist_ok=True)
        pulled = _rsync_pull(ip, robot_password,
                             f'~/DPGR_TB4/logs/{args.run_id}/{rid}/', str(local) + '/')
        if pulled['rc'] != 0:
            report['robots'][rid] = {'verified': False, 'reason': 'log_pull_failed'}
            report['complete'] = False
            continue
        _rsync_pull(ip, robot_password,
                    f'~/DPGR_TB4/state/{args.run_id}-{rid}.restore.json',
                    str(folder / f'{rid}.restore.json'))
        command = ('python3 -c ' + shlex.quote(REMOTE_HASH_SCRIPT) + ' ' +
                   shlex.quote(args.run_id) + ' ' + shlex.quote(rid))
        answer = remote(ip, robot_password, command, timeout=30)
        try:
            expected = json.loads(answer['out'].strip().splitlines()[-1])
            actual = {str(f.relative_to(local)): hashlib.sha256(f.read_bytes()).hexdigest()
                      for f in local.rglob('*') if f.is_file()}
            restored = json.loads((folder / f'{rid}.restore.json').read_text()).get('passed') is True
            verified = answer['rc'] == 0 and expected == actual and restored
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            verified, restored = False, False
        report['robots'][rid] = {'verified': verified, 'restored': restored}
        report['complete'] &= verified
        print(rid, 'verified' if verified else 'INCOMPLETE', flush=True)
    destination = folder / 'pi5-media-events.jsonl'
    try:
        live.pi5_call(['scp', '-o', 'ConnectTimeout=8',
                       '-o', 'StrictHostKeyChecking=accept-new',
                       '-o', 'UserKnownHostsFile=' + str(ROOT / 'known_hosts'),
                       *live.PI5_SSH_OPTIONS,
                       live.PI5_SSH_TARGET + ':/home/pi5/DPGR_TB4/media/media-events.jsonl',
                       str(destination)], pi5_password)
        report['pi5_media_log'] = destination.is_file()
    except (OSError, RuntimeError, TimeoutError) as exc:
        report['pi5_media_log'] = False
        report['pi5_error'] = type(exc).__name__
    report['complete'] &= report['pi5_media_log']
    (folder / 'collection-audit.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
    if not report['complete']:
        raise SystemExit(2)


def summarize(rows, media, run_id):
    events = [event for records in rows.values() for event in records]
    jobs = {e['job_id']: e for e in events if e['event'] == 'JOB_RELEASED'}
    delivered = {e['job_id']: e for e in events if e['event'] == 'IMAGE_RX_VERIFIED'
                 and e.get('job_id') in jobs and
                 e['robot_id'] == jobs[e['job_id']]['destination']}
    delays = [(delivered[job]['utc_ns'] - item.get('capture_utc_ns', item['utc_ns'])) / 1e9
              for job, item in jobs.items() if job in delivered]
    photos_tx = [e for e in events if e['event'] == 'OBS_PHOTO_DELIVERED']
    photo_rates = [8 * e['bytes'] / e['transfer_duration_ns'] * 1000
                   for e in photos_tx if e.get('transfer_duration_ns', 0) > 0]
    photos_rx = [e for e in media if e.get('media_type') == 'photo']
    video_rx = [e for e in media if e.get('media_type') == 'video-frame']
    started = {(e.get('source'), e.get('capture_ns')): e for e in events
               if e['event'] == 'OBS_PHOTO_TX_START'}
    end_to_end_rates = []
    for received in photos_rx:
        sent = started.get((received.get('source'), received.get('capture_ns')))
        if sent and 0 < received['received_ns'] - sent['utc_ns'] < 600_000_000_000:
            end_to_end_rates.append(
                8 * received['bytes'] / (received['received_ns'] - sent['utc_ns']) * 1000)
    return {'run_id': run_id,
            'main': {'released': len(jobs), 'received_at_destination': len(delivered),
                     'unfinished_at_collection': len(jobs) - len(delivered),
                     'delivery_delay_s': {'min': min(delays) if delays else None,
                                          'median': statistics.median(delays) if delays else None,
                                          'max': max(delays) if delays else None}},
            'observer': {'photo_source_deliveries': len(photos_tx),
                         'photo_pi5_receipts': len(photos_rx),
                         'video_pi5_frames': len(video_rx),
                         'photo_end_to_end_goodput_mbps_median':
                             statistics.median(end_to_end_rates) if end_to_end_rates else None,
                         'photo_source_hop_goodput_mbps_median':
                             statistics.median(photo_rates) if photo_rates else None}}


def analyze(args):
    folder = args.out / args.run_id
    rows = robot_events(folder, args.run_id)
    media = media_events(folder, args.run_id)
    summary = summarize(rows, media, args.run_id)
    (folder / 'analysis.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))
    import matplotlib.pyplot as plt
    events = [e for records in rows.values() for e in records]
    origin = min(e['utc_ns'] for e in events) if events else 0
    fig, (video_ax, photo_ax) = plt.subplots(2, 1, figsize=(11, 7), sharex=True)
    bucket_ns = 5_000_000_000
    by_source = defaultdict(lambda: defaultdict(int))
    for event in media:
        if event.get('media_type') == 'video-frame':
            by_source[event['source']][(event['received_ns'] - origin) // bucket_ns] += 1
    for source, bins in sorted(by_source.items()):
        indices = range(min(bins), max(bins) + 1)
        video_ax.plot([(i + .5) * 5 for i in indices],
                      [bins.get(i, 0) / 5 for i in indices], marker='o',
                      markersize=2, label=source)
    video_ax.set_ylabel('FPS tại Pi5 (cửa sổ 5 s)')
    if by_source:
        video_ax.legend()
    starts = {(e.get('source'), e.get('capture_ns')): e for e in events
              if e['event'] == 'OBS_PHOTO_TX_START'}
    for rid in NODES:
        points = [(e, starts[(rid, e['capture_ns'])]) for e in media
                  if e.get('media_type') == 'photo' and e.get('source') == rid
                  and (rid, e.get('capture_ns')) in starts and
                  0 < e['received_ns'] - starts[(rid, e['capture_ns'])]['utc_ns']
                    < 600_000_000_000]
        if points:
            photo_ax.scatter([(e['received_ns'] - origin) / 1e9 for e, _ in points],
                             [8 * e['bytes'] / (e['received_ns'] - start['utc_ns']) * 1000
                              for e, start in points], label=rid, s=22)
    photo_ax.set(xlabel='Thời gian từ đầu lượt (s)',
                 ylabel='Thông lượng ảnh tới Pi5 (Mb/s)')
    if photo_ax.has_data():
        photo_ax.legend()
    for axis in (video_ax, photo_ax):
        axis.grid(alpha=.25)
    fig.tight_layout()
    fig.savefig(folder / 'observer-media.png', dpi=160)
    if args.window:
        plt.show()
    plt.close(fig)


def replay(args):
    """Windowed replay of actual pose/group/job events; no scripted trajectories."""
    import matplotlib.pyplot as plt
    from matplotlib.animation import FuncAnimation, PillowWriter
    folder = args.out / args.run_id
    rows = robot_events(folder, args.run_id)
    events = sorted((e for records in rows.values() for e in records),
                    key=lambda e: (e['utc_ns'], e['robot_id'], e['seq']))
    if not events:
        raise ValueError('no events to replay')
    start, end = events[0]['utc_ns'], events[-1]['utc_ns']
    polygon = yaml.safe_load((ROOT / 'config/arena.yaml').read_text())['polygon_m']
    px, py = zip(*(polygon + [polygon[0]]))
    fig, ax = plt.subplots(figsize=(8, 8))
    state = {rid: {'role': 'DISCONNECTED', 'go': None, 'pose': None,
                   'waypoint': None} for rid in NODES}
    active = {}
    cursor = 0
    colors = {'R1': '#2667a5', 'R2': '#e18c35', 'R3': '#4a9f65',
              'R4': '#9b69b7', 'R5': '#b46161'}

    def render(index):
        nonlocal cursor
        now = min(end, start + int(index * args.step_s * 1e9))
        while cursor < len(events) and events[cursor]['utc_ns'] <= now:
            e = events[cursor]
            cursor += 1
            rid, kind = e['robot_id'], e['event']
            if kind == 'GROUP_OBSERVED':
                state[rid].update(role=e['role'], go=e.get('go_id'))
            elif kind == 'WFD_GROUP_REMOVED':
                state[rid].update(role='DISCONNECTED', go=None)
            elif kind == 'POSE' and e.get('accepted') and e.get('x') is not None:
                state[rid]['pose'] = (e['x'], e['y'])
            elif kind == 'WAYPOINT_SELECTED':
                state[rid]['waypoint'] = (e['x'], e['y'])
            elif kind in ('WAYPOINT_RESULT', 'WAYPOINT_TIMEOUT', 'MOBILITY_HOLD'):
                state[rid]['waypoint'] = None
            elif kind == 'JOB_RELEASED':
                active[e['job_id']] = (rid, e['destination'])
            elif kind in ('IMAGE_RX_VERIFIED', 'JOB_EXPIRED'):
                active.pop(e.get('job_id'), None)
        ax.clear()
        ax.plot(px, py, color='#777', linewidth=1.1)
        for rid, entry in state.items():
            pos = entry['pose']
            if not pos:
                continue
            go = rid if entry['role'] == 'GO' else entry['go']
            color = colors.get(go, '#888')
            if entry['role'] == 'CLIENT' and go in state and state[go]['pose']:
                gx, gy = state[go]['pose']
                ax.plot([pos[0], gx], [pos[1], gy], color=color,
                        linewidth=.8, alpha=.7)
            marker = 's' if entry['role'] == 'GO' else 'o' if entry['role'] == 'CLIENT' else 'x'
            ax.scatter(*pos, marker=marker, c=[color], s=95, zorder=4)
            ax.text(pos[0] + .12, pos[1] + .12, rid, fontsize=9)
            waypoint = entry['waypoint']
            if waypoint:
                ax.plot([pos[0], waypoint[0]], [pos[1], waypoint[1]],
                        ':', color='#777', linewidth=.9)
        for source, destination in active.values():
            a, b = state[source]['pose'], state[destination]['pose']
            if a and b:
                ax.plot([a[0], b[0]], [a[1], b[1]], '--', color='#c85649',
                        linewidth=.8, alpha=.55)
        ax.set(title=f'{args.run_id} — t={(now-start)/1e9:.0f} s',
               xlabel='x (m)', ylabel='y (m)', aspect='equal')
        ax.set_xlim(min(px)-1, max(px)+1)
        ax.set_ylim(min(py)-1, max(py)+1)
        ax.grid(alpha=.15)

    frame_count = int((end - start) / 1e9 / args.step_s) + 1
    movie = FuncAnimation(fig, render, frames=frame_count,
                          interval=max(40, int(args.step_s * 1000 / args.speed)),
                          repeat=False)
    if args.gif:
        movie.save(folder / 'network-replay.gif', writer=PillowWriter(fps=args.speed))
    if args.window:
        plt.show()
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('collect', 'analyze', 'replay'))
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--out', type=Path,
                        default=ROOT / 'runs/pi5_selective_live')
    parser.add_argument('--window', action='store_true')
    parser.add_argument('--gif', action='store_true')
    parser.add_argument('--step-s', type=float, default=1)
    parser.add_argument('--speed', type=float, default=3)
    args = parser.parse_args()
    if args.step_s <= 0 or args.speed <= 0:
        parser.error('step and speed must be positive')
    {'collect': collect, 'analyze': analyze, 'replay': replay}[args.command](args)


if __name__ == '__main__':
    main()
