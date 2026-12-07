"""Summarize verified intra-group deliveries from archived TurtleBot runs."""

import bisect
import csv
import json
import statistics
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


PROJECT = Path(__file__).resolve().parents[2]
RUNS = (
    PROJECT / "evidence/full_static_binary_20261202/static-bin-20261202b",
    PROJECT / "runs/pi5_selective_live/dpgr-static15-20261205-a",
    PROJECT / "runs/pi5_selective_live/dpgr-full-20261205-c",
)
OUT = Path(__file__).resolve().parent


def read_deliveries(root):
    events = []
    for path in root.glob("R*/events.jsonl"):
        with path.open(encoding="utf-8") as stream:
            events.extend(json.loads(line) for line in stream)
    events.sort(key=lambda e: e["utc_ns"])
    groups = {f"R{i}": [] for i in range(1, 6)}
    jobs, sends, receives = {}, {}, {}
    for event in events:
        kind = event["event"]
        robot = event["robot_id"]
        job_id = event.get("job_id")
        if kind == "GROUP_OBSERVED":
            groups[robot].append((event["utc_ns"], event["group_id"]))
        elif kind == "WFD_GROUP_REMOVED":
            groups[robot].append((event["utc_ns"], None))
        elif kind == "JOB_RELEASED":
            jobs[job_id] = event
        elif kind == "IMAGE_TX":
            sends.setdefault(job_id, []).append(event)
        elif kind == "IMAGE_RX_VERIFIED":
            receives.setdefault(job_id, []).append(event)

    def group_at(robot, timestamp):
        timeline = groups[robot]
        index = bisect.bisect_right([t for t, _ in timeline], timestamp) - 1
        return timeline[index][1] if index >= 0 else None

    values = []
    for job_id, job in jobs.items():
        source = job["robot_id"]
        destination = job["destination"]
        source_group = group_at(source, job["utc_ns"])
        if source_group is None or source_group != group_at(destination, job["utc_ns"]):
            continue
        received = [e for e in receives.get(job_id, []) if e["robot_id"] == destination]
        sent = [e for e in sends.get(job_id, []) if e["robot_id"] == source]
        if not received or not sent:
            continue
        end = min(e["utc_ns"] for e in received)
        start_send = min(e["utc_ns"] for e in sent)
        if end < start_send or start_send < job["capture_utc_ns"]:
            continue
        values.append(((end - job["capture_utc_ns"]) / 1e9,
                       (end - start_send) / 1e9))
    return values


def main():
    rows = sorted((row for root in RUNS for row in read_deliveries(root)),
                  key=lambda row: row[0])
    if len(rows) != 15:
        raise RuntimeError(f"Expected 15 verified intra-group deliveries; found {len(rows)}")

    with (OUT / "intragroup_delivery_times.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("index", "demand_to_destination_s", "send_to_destination_s"))
        writer.writerows((i, f"{total:.6f}", f"{send:.6f}")
                         for i, (total, send) in enumerate(rows, 1))

    values = [send for _, send in rows]
    minimum, maximum = min(values), max(values)
    average = statistics.mean(values)
    fig, ax = plt.subplots(figsize=(10.8, 2.3), dpi=170)
    color = "#4f80ad"
    ax.errorbar(average, 0, xerr=[[average - minimum], [maximum - average]],
                fmt="o", markersize=11, color=color, ecolor=color,
                elinewidth=3, capsize=9, capthick=2, zorder=3)
    format_number = lambda value: f"{value:.3f}".replace(".", ",")
    ax.annotate(format_number(minimum), (minimum, 0), xytext=(0, 15),
                textcoords="offset points", ha="center", color=color)
    ax.annotate(f"Trung bình {format_number(average)}", (average, 0),
                xytext=(0, 16), textcoords="offset points", ha="center", color=color)
    ax.annotate(format_number(maximum), (maximum, 0), xytext=(0, 15),
                textcoords="offset points", ha="center", color=color)
    ax.set(xlabel="Thời gian từ khi bắt đầu gửi đến khi đích nhận đủ (giây)",
           title="Thời gian truyền nội cụm: trung bình và khoảng nhỏ nhất–lớn nhất")
    ax.set_yticks([0], ["Nội cụm"])
    ax.set_ylim(-0.22, 0.25)
    ax.set_xlim(0, maximum + 0.3)
    ax.grid(axis="x", alpha=0.22)
    fig.tight_layout()
    fig.savefig(OUT / "intragroup_delivery_times.png")
    fig.savefig(OUT / "intragroup_delivery_times.pdf")
    plt.close(fig)


if __name__ == "__main__":
    main()
