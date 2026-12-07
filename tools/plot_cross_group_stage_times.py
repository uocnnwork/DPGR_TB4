#!/usr/bin/env python3
"""Plot measured direct inter-group deliveries from TurtleBot event logs.

The clock starts when the source GO first assesses the relevant job. This
excludes the initial client-to-GO reporting delay and the two relay trials.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "hardware_cross_group_stage_times"

# Stable identifiers, chosen after matching JOB_RELEASED to IMAGE_RX_VERIFIED.
TRIALS = [
    ("F2.3a", "evidence/f2_3_20261122/f23-move-20261122a", "808dc7a0", "R5", "R1", True),
    ("F2.3b*", "evidence/f2_3_20261122/f23-move-20261122b", "b3d6196a", "R5", "R1", False),
    ("F2.3c", "evidence/f2_3_20261122/f23-move-20261122c", "8b0189eb", "R5", "R1", True),
    ("F3.2", "evidence/f3_2_20261122/f32-contention-20261122c", "9762d51a", "R5", "R1", True),
    ("WFD 2", "runs/wfd_scenarios/wfd-s2-r3-20261128a", "ee46f0f0", "R3", "R1", True),
    ("5 robot tĩnh", "evidence/full_static_binary_20261202/static-bin-20261202b", "bb1f47a3", "R3", "R2", True),
]

STAGES = [
    "GO nhận → đề nghị chuyển",
    "Đề nghị → chấp thuận SD",
    "Chấp thuận → bắt đầu tách",
    "Tách → thấy liên kết mới",
    "Liên kết → gia nhập cụm",
    "Gia nhập → dữ liệu tới đích",
]
COLORS = ["#4C78A8", "#F58518", "#E45756", "#72B7B2", "#54A24B", "#B279A2"]


def read_events(folder: Path) -> list[dict]:
    events = []
    for path in folder.glob("*/events.jsonl"):
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    events.append(json.loads(line))
    return events


def first(events: list[dict], event: str, *, job_id: str | None = None,
          robot_id: str | None = None, go_id: str | None = None,
          after: int | None = None, before: int | None = None) -> dict:
    matches = [e for e in events if e.get("event") == event
               and (job_id is None or e.get("job_id") == job_id)
               and (robot_id is None or e.get("robot_id") == robot_id)
               and (go_id is None or e.get("go_id") == go_id)
               and (after is None or e["utc_ns"] >= after)
               and (before is None or e["utc_ns"] <= before)]
    if not matches:
        raise ValueError(f"Missing {event}: job={job_id} robot={robot_id} go={go_id}")
    return min(matches, key=lambda e: e["utc_ns"])


def measure(trial: tuple) -> dict:
    label, rel, prefix, mover, target_go, verified = trial
    events = read_events(ROOT / rel)
    released = next(e for e in events if e.get("event") == "JOB_RELEASED"
                    and e.get("job_id", "").startswith(prefix))
    job_id = released["job_id"]
    received = first(events, "IMAGE_RX_VERIFIED", job_id=job_id,
                     robot_id=released["destination"])
    request = first(events, "MOVE_REQUEST", job_id=job_id,
                    after=released["utc_ns"], before=received["utc_ns"])
    go_source = request["robot_id"]
    assessment = first(events, "GO_DEMAND_ASSESSMENT", job_id=job_id,
                       robot_id=go_source, after=released["utc_ns"],
                       before=request["utc_ns"])
    accepted = first(events, "MOVE_ACCEPTED", robot_id=go_source,
                     after=request["utc_ns"], before=received["utc_ns"])
    detached = first(events, "MOVE_DETACH_REQUESTED", robot_id=mover,
                     after=accepted["utc_ns"], before=received["utc_ns"])
    linked = first(events, "MOVE_LINK_OBSERVED", robot_id=mover,
                   after=detached["utc_ns"], before=received["utc_ns"])
    joined = first(events, "GROUP_OBSERVED", robot_id=mover, go_id=target_go,
                   after=linked["utc_ns"], before=received["utc_ns"])
    markers = [assessment, request, accepted, detached, linked, joined, received]
    times = [(b["utc_ns"] - a["utc_ns"]) / 1e9
             for a, b in zip(markers, markers[1:])]
    assert all(value >= 0 for value in times)
    return {
        "trial": label,
        "run_id": released["run_id"],
        "job_id": job_id,
        "protocol_order_valid": verified,
        "source": released["robot_id"],
        "destination": released["destination"],
        "source_to_go_s": (assessment["utc_ns"] - released["utc_ns"]) / 1e9,
        "phase_s": times,
        "go_to_delivery_s": sum(times),
        "release_to_delivery_s": (received["utc_ns"] - released["utc_ns"]) / 1e9,
    }


def save_csv(rows: list[dict]) -> None:
    with (OUT / "measurements.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["trial", "run_id", "job_id", "source", "destination",
                         "protocol_order_valid", "source_to_go_s", *STAGES,
                         "go_to_delivery_s", "release_to_delivery_s"])
        for row in rows:
            writer.writerow([row["trial"], row["run_id"], row["job_id"],
                             row["source"], row["destination"],
                             row["protocol_order_valid"],
                             f'{row["source_to_go_s"]:.3f}',
                             *(f"{v:.3f}" for v in row["phase_s"]),
                             f'{row["go_to_delivery_s"]:.3f}',
                             f'{row["release_to_delivery_s"]:.3f}'])


def plot(rows: list[dict]) -> None:
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10})
    matrix = np.array([row["phase_s"] for row in rows])
    fig = plt.figure(figsize=(14.5, 10.3), constrained_layout=True)
    gridspec = fig.add_gridspec(2, 1, height_ratios=[1.8, 1.15])
    ax = fig.add_subplot(gridspec[0])
    y = np.arange(len(rows))
    left = np.zeros(len(rows))
    for index, (name, color) in enumerate(zip(STAGES, COLORS)):
        values = matrix[:, index]
        ax.barh(y, values, left=left, height=0.66, color=color,
                edgecolor="white", linewidth=0.7, label=name)
        left += values
    for index, row in enumerate(rows):
        ax.text(left[index] + 1.3, y[index], f"{left[index]:.1f} s",
                va="center", fontsize=9.5)
    ax.set_yticks(y, [row["trial"] for row in rows])
    ax.invert_yaxis()
    ax.set_xlim(0, max(left) * 1.16)
    ax.set_xlabel("Thời gian từ khi GO nguồn nhận nhu cầu (s)")
    ax.set_title("Thời gian từng giai đoạn của sáu lượt giao ngoại cụm trực tiếp",
                 fontsize=14, weight="bold", loc="left")
    ax.grid(axis="x", alpha=0.22)
    ax.set_axisbelow(True)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=3,
              frameon=False, fontsize=9)

    bottom = fig.add_subplot(gridspec[1])
    means = matrix.mean(axis=0)
    minima = matrix.min(axis=0)
    maxima = matrix.max(axis=0)
    x = np.arange(len(STAGES))
    for index, color in enumerate(COLORS):
        bottom.vlines(index, minima[index], maxima[index], color=color, lw=4, alpha=0.55)
        bottom.plot(index, minima[index], "_", color=color, ms=13, mew=2)
        bottom.plot(index, maxima[index], "_", color=color, ms=13, mew=2)
        bottom.scatter(index, means[index], color=color, edgecolor="white",
                       linewidth=1.2, s=115, zorder=3)
        bottom.annotate(f"{means[index]:.1f}", (index, means[index]),
                        xytext=(8, 4), textcoords="offset points", fontsize=9)
    bottom.set_xticks(x, ["GO nhận →\nđề nghị", "Đề nghị →\nchấp thuận", "Chấp thuận →\ntách",
                          "Tách →\nliên kết", "Liên kết →\ncụm mới", "Cụm mới →\nđích nhận"])
    bottom.set_ylabel("Giây")
    bottom.set_title("Trung bình (chấm) và khoảng nhỏ nhất–lớn nhất (đường)",
                     fontsize=12, loc="left")
    bottom.grid(axis="y", alpha=0.22)
    bottom.set_axisbelow(True)
    fig.text(0.05, -0.025,
             "Mốc bắt đầu: GO nguồn xét nhu cầu; không gồm báo nhu cầu Client→GO và hai lượt relay. "
             "* F2.3b đã giao dữ liệu nhưng không đạt kiểm toán thứ tự xác minh ứng dụng.",
             fontsize=9, color="#444444")
    for suffix in ("png", "pdf"):
        fig.savefig(OUT / f"direct_intergroup_stages.{suffix}", dpi=180,
                    bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = [measure(trial) for trial in TRIALS]
    save_csv(rows)
    plot(rows)
    print(f"Saved {OUT}")
    for row in rows:
        print(row["trial"], f'{row["go_to_delivery_s"]:.3f} s',
              f'(source→GO {row["source_to_go_s"]:.3f} s excluded)')


if __name__ == "__main__":
    main()
