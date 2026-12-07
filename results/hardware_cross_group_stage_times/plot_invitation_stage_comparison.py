#!/usr/bin/env python3
"""Replot the measured transfer phases with an invitation-join proxy.

Two phases use six completed direct inter-group deliveries. The SD phase
uses 16 matched MOVE_REQUEST responses from archived TurtleBot runs, including
ACCEPT and DENY. The combined join phase uses 13 separately measured successful initial invitation joins. Its
start marker is the client's invitation join request, not physical detachment;
this difference is stated explicitly in the figure.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
TRIALS = {
    'crossrun-r1r2-second-20261202a': ('R2',),
    'crossrun-r1r2-no-pbc-20261202b': ('R2',),
    'hw-invite-r1r2-20261202a': ('R2',),
    'enroll-r1-20261202a': ('R2',),
    'static-bin-20261202a': ('R3', 'R4', 'R5'),
    'static-bin-20261202b': ('R3', 'R4', 'R5'),
    'dpgr-pair-synth-20261204a': ('R2',),
    'dpgr-full-20261205-c': ('R4', 'R5'),
}

def invitation_seconds() -> list[tuple[str, str, float]]:
    rows = []
    for run, robots in TRIALS.items():
        for robot in robots:
            paths = list(ROOT.glob(f'**/{run}/{robot}/events.jsonl'))
            if len(paths) != 1:
                raise RuntimeError(f'Expected one event file for {run}/{robot}: {paths}')
            events = [json.loads(line) for line in paths[0].read_text(encoding='utf-8').splitlines() if line.strip()]
            request = next(e for e in events if e['event'] == 'WFD_INITIAL_JOIN_REQUESTED')
            observed = next(e for e in events if e['event'] == 'GROUP_OBSERVED'
                            and e.get('role') == 'CLIENT' and e['utc_ns'] > request['utc_ns'])
            accepted = [e for e in events if e['event'] == 'WFD_INVITATION_RESULT'
                        and e.get('status') == 0 and request['utc_ns'] <= e['utc_ns'] <= observed['utc_ns']]
            if not accepted:
                raise RuntimeError(f'No accepted invitation before group observed: {run}/{robot}')
            rows.append((run, robot, (observed['utc_ns'] - request['utc_ns']) / 1e9))
    return rows

def move_request_seconds() -> list[tuple[str, str, float]]:
    """Measure complete MOVE_REQUEST SD exchanges, deduplicating collected logs."""
    logs = {}
    for base in ('evidence', 'runs', 'results'):
        for path in (ROOT / base).glob('**/events.jsonl'):
            events = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
            if not events:
                continue
            key = (events[0]['run_id'], events[0]['robot_id'])
            if key not in logs or len(events) > len(logs[key]):
                logs[key] = events
    measurements = []
    for (run, robot), events in logs.items():
        scheduled = {(e.get('transaction'), e.get('message_id')): e
                     for e in events if e['event'] == 'SD_REQUEST_SCHEDULED'}
        for event in events:
            if event['event'] != 'SD_RESPONSE_MATCHED':
                continue
            key = (event.get('transaction'), event.get('message_id'))
            request = scheduled.get(key)
            if request and request.get('kind') == 'MOVE_REQUEST':
                measurements.append((run, robot, event['rtt_ms'] / 1000))
    return sorted(measurements)

def main() -> None:
    with (OUT / 'measurements.csv').open(encoding='utf-8', newline='') as f:
        transfer = list(csv.DictReader(f))
    invitation = invitation_seconds()
    move_request = move_request_seconds()
    if len(move_request) != 16:
        raise RuntimeError(f'Expected 16 matched MOVE_REQUEST exchanges, got {len(move_request)}')
    stage_names = [
        'GO nhận → đề nghị chuyển',
        'MOVE_REQUEST → phản hồi SD',
        'Chấp thuận → bắt đầu tách',
        'Gia nhập cụm bằng invitation*',
    ]
    labels = [
        'GO nhận →\nđề nghị',
        'MOVE_REQUEST →\nphản hồi SD',
        'Chấp thuận →\ntách',
        'Invitation →\ncụm mới*',
    ]
    source_names = [
        'GO nhận → đề nghị chuyển',
        None,
        'Chấp thuận → bắt đầu tách',
        None,
    ]
    samples = [
        (np.array([r[2] for r in move_request]) if index == 1 else
         np.array([r[2] for r in invitation]) if index == 3 else
         np.array([float(row[src]) for row in transfer]))
        for index, src in enumerate(source_names)
    ]
    colors = ['#4C78A8', '#F58518', '#E45756', '#72B7B2']
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 11})
    fig, ax = plt.subplots(figsize=(13.5, 5.8))
    for idx, (values, color) in enumerate(zip(samples, colors)):
        lo, avg, hi = values.min(), values.mean(), values.max()
        ax.vlines(idx, lo, hi, color=color, linewidth=4, alpha=.6)
        ax.plot(idx, lo, '_', color=color, markersize=14, markeredgewidth=2)
        ax.plot(idx, hi, '_', color=color, markersize=14, markeredgewidth=2)
        ax.scatter(idx, avg, s=120, color=color, edgecolor='white', linewidth=1.2, zorder=3)
        ax.annotate(f'{lo:.1f}', (idx, lo), xytext=(0, -15),
                    textcoords='offset points', ha='center', fontsize=9, color=color)
        ax.annotate(f'{hi:.1f}', (idx, hi), xytext=(0, 6),
                    textcoords='offset points', ha='center', fontsize=9, color=color)
        ax.annotate(f'{avg:.1f}', (idx, avg), xytext=(8, 4), textcoords='offset points', fontsize=10)
    ax.set_xticks(np.arange(len(labels)), labels)
    ax.set_xlim(-.25, len(labels)-.6)
    ax.set_ylim(-5, max(v.max() for v in samples)*1.13)
    ax.set_ylabel('Thời gian (giây)')
    ax.set_title('Thời gian các giai đoạn: trung bình và khoảng nhỏ nhất–lớn nhất',
                 loc='left', fontsize=14, weight='bold')
    ax.grid(axis='y', alpha=.22)
    ax.set_axisbelow(True)
    fig.text(.08, -.025,
             'Hai giai đoạn giao dữ liệu: 6 lượt ngoại cụm trực tiếp.  MOVE_REQUEST: 16 lượt hỏi–đáp SD thành công '
             '(gồm cả chấp thuận và từ chối).\n'
             '* Gia nhập: 13 lượt invitation thành công độc lập, từ yêu cầu gia nhập đến khi Client ghi nhận GO; '
             'không phải thời gian tách của 6 lượt giao dữ liệu.',
             ha='left', va='top', fontsize=9, color='#444444')
    fig.tight_layout(rect=(0, .08, 1, 1))
    for ext in ('png', 'pdf'):
        fig.savefig(OUT / f'direct_intergroup_stages_invitation.{ext}', dpi=200, bbox_inches='tight')
    plt.close(fig)
    with (OUT / 'invitation_stage_measurements.csv').open('w', encoding='utf-8', newline='') as f:
        w=csv.writer(f);w.writerow(('run_id','client','join_request_to_group_observed_s'))
        for row in invitation:w.writerow((row[0],row[1],f'{row[2]:.3f}'))
    with (OUT / 'move_request_sd_measurements.csv').open('w', encoding='utf-8', newline='') as f:
        w=csv.writer(f);w.writerow(('run_id','go','request_to_matched_response_s'))
        for row in move_request:w.writerow((row[0],row[1],f'{row[2]:.3f}'))
    with (OUT / 'invitation_stage_summary.csv').open('w', encoding='utf-8', newline='') as f:
        w=csv.writer(f);w.writerow(('stage','n','minimum_s','mean_s','maximum_s','population'))
        for name,values in zip(stage_names,samples):
            w.writerow((name,len(values),f'{values.min():.3f}',f'{values.mean():.3f}',f'{values.max():.3f}',
                        'matched_move_request_sd' if name == stage_names[1] else
                        'initial_invitation_joins' if name == stage_names[3] else
                        'direct_intergroup_deliveries'))
    print(OUT / 'direct_intergroup_stages_invitation.png')
    for name,values in zip(stage_names,samples):
        print(f'{name}: n={len(values)}, min={values.min():.3f}, mean={values.mean():.3f}, max={values.max():.3f}')

if __name__ == '__main__':
    main()
