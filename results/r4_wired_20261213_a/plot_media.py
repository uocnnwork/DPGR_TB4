"""Plot received photos and video from the archived R4 wired-observer run.

Photo latency is camera capture -> Pi5 receipt, not WFD-only send -> receipt:
the pilot configuration did not log OBS_PHOTO_TX_START.
"""

import collections
import csv
import json
import statistics
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


HERE = Path(__file__).resolve().parent
RUN_ID = "r4-wired-20261213-a"
CLIENTS = {"R1", "R2", "R5"}


def load():
    with (HERE / "media-events.jsonl").open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    rows = [row for row in rows if row.get("run_id") == RUN_ID]
    rows.sort(key=lambda row: row["received_ns"])
    return rows


def photo_chart(rows):
    photos = [row for row in rows if row["media_type"] == "photo"
              and row["source"] in CLIENTS]
    # Every plotted image must also have a successful source-side HTTP receipt.
    verified = set()
    for source in CLIENTS:
        with (HERE / source / "events.jsonl").open(encoding="utf-8") as stream:
            verified.update((source, row["capture_ns"])
                            for line in stream if (row := json.loads(line)).get("event")
                            == "PILOT_PHOTO_SENT")
    if len(photos) != len({(p["source"], p["capture_ns"]) for p in photos}):
        raise ValueError("duplicate received photo")
    if any((p["source"], p["capture_ns"]) not in verified for p in photos):
        raise ValueError("received photo without successful source-side log")

    samples = [(p["bytes"] / 1024,
                (p["received_ns"] - p["capture_ns"]) / 1e6, p) for p in photos]
    if any(ms <= 0 for _, ms, _ in samples):
        raise ValueError("capture/receiver clocks are inconsistent")
    milliseconds = [ms for _, ms, _ in samples]
    median = statistics.median(milliseconds)
    with (HERE / "photo_capture_to_pi5.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("source", "capture_ns", "received_ns", "bytes",
                         "capture_to_pi5_ms", "path"))
        for kib, ms, p in samples:
            writer.writerow((p["source"], p["capture_ns"], p["received_ns"],
                             p["bytes"], f"{ms:.6f}", "WFD+Ethernet"))

    fig, (ax, hist) = plt.subplots(1, 2, figsize=(11.4, 4.7), dpi=180,
                                   gridspec_kw={"width_ratios": [3.5, 1.5]})
    blue, red = "#6996bf", "#e34b4b"
    for i, (kib, ms, _) in enumerate(samples):
        # Deterministic subpixel spread makes overlapping observations visible.
        offset = ((i * 37) % 11 - 5) * 0.018
        ax.scatter(kib + offset, ms, s=12, color=blue, alpha=0.72,
                   edgecolors="none")
    ax.set(xlabel="Dung lượng ảnh (KiB)",
           ylabel="Từ lúc chụp đến Pi5 nhận đủ (ms)",
           title="Thời gian nhận ảnh theo dung lượng")
    ax.set_yscale("log")
    ax.set_ylim(40, max(3000, max(milliseconds) * 1.2))
    ax.set_xlim(0, max(kib for kib, _, _ in samples) + 1.5)
    ax.set_yticks([50, 100, 200, 500, 1000, 3000])
    ax.set_yticklabels(["50", "100", "200", "500", "1000", "3000"])
    ax.grid(axis="y", which="both", alpha=0.15)
    ax.axhline(median, color=red, linestyle="--", linewidth=1.2)
    ax.text(ax.get_xlim()[1] - 0.2, median * 1.04,
            f"Trung vị: {median:.1f} ms", color=red, ha="right", fontsize=9)

    edges = [50, 60, 70, 80, 100, 200, 500, 1000, 3000]
    counts, _ = np.histogram(milliseconds, bins=edges)
    labels = [f"{a}–{b}" for a, b in zip(edges[:-1], edges[1:])]
    positions = np.arange(len(labels))
    hist.barh(positions, counts, color=blue, alpha=0.9)
    hist.set_yticks(positions, labels)
    hist.invert_yaxis()
    hist.set(xlabel="Số ảnh", ylabel="Khoảng thời gian (ms)",
             title="Phân bố thời gian")
    hist.grid(axis="x", alpha=0.15)
    for y, n in zip(positions, counts):
        if n:
            hist.text(n + 0.3, y, str(n), va="center", fontsize=8)
    hist.set_xlim(0, max(counts) * 1.16)
    fig.tight_layout()
    for suffix in ("png", "pdf"):
        fig.savefig(HERE / f"intragroup_photo_capture_to_pi5.{suffix}")
    plt.close(fig)
    return {"photos": len(photos), "by_source": dict(collections.Counter(
            p["source"] for p in photos)), "median_ms": median,
            "min_ms": min(milliseconds), "max_ms": max(milliseconds),
            "mean_ms": statistics.mean(milliseconds)}


def video_chart(rows):
    video = [row for row in rows if row["media_type"] == "video-frame"]
    if not video:
        raise ValueError("no video frames")
    # Source switches or gaps over 3 s delimit a viewing session. A gap between
    # sessions is not assigned 0 FPS because no camera was necessarily selected.
    sessions = []
    current = [video[0]]
    for row in video[1:]:
        previous = current[-1]
        if (row["source"] != previous["source"] or
                row["received_ns"] - previous["received_ns"] > 3_000_000_000):
            sessions.append(current)
            current = [row]
        else:
            current.append(row)
    sessions.append(current)

    first_second = video[0]["received_ns"] // 1_000_000_000
    per_second = collections.Counter(row["received_ns"] // 1_000_000_000
                                     for row in video)
    active_seconds = set()
    for session in sessions:
        start = session[0]["received_ns"] // 1_000_000_000
        end = session[-1]["received_ns"] // 1_000_000_000
        active_seconds.update(range(start, end + 1))
    last_second = video[-1]["received_ns"] // 1_000_000_000
    time_axis = np.arange(first_second, last_second + 1)
    rates = np.array([per_second[t] if t in active_seconds else np.nan
                      for t in time_axis], dtype=float)
    mean = len(video) / len(active_seconds)
    with (HERE / "received_video_fps_per_second.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("second_from_first_frame", "received_fps", "active_view"))
        for second, rate in zip(time_axis, rates):
            writer.writerow((second - first_second,
                             "" if np.isnan(rate) else int(rate),
                             int(not np.isnan(rate))))

    fig, ax = plt.subplots(figsize=(11.4, 4.0), dpi=180)
    ax.plot(time_axis - first_second, rates, color="#4f80ad", linewidth=1.1)
    ax.axhline(mean, color="#e34b4b", linewidth=1.2, linestyle="--",
               label=f"Trung bình lúc xem: {mean:.2f} FPS")
    ax.set(xlabel="Thời gian từ frame video đầu tiên (giây)",
           ylabel="Frame Pi5 nhận trong mỗi giây (FPS)",
           title="FPS video nhận tại Pi5 theo thời gian")
    ax.set_ylim(0, max(11, np.nanmax(rates) + 1))
    ax.grid(alpha=0.18)
    ax.legend(loc="upper right", frameon=False)
    fig.tight_layout()
    for suffix in ("png", "pdf"):
        fig.savefig(HERE / f"received_video_fps_per_second.{suffix}")
    plt.close(fig)
    return {"frames": len(video), "by_source": dict(collections.Counter(
            row["source"] for row in video)), "sessions": len(sessions),
            "active_seconds": len(active_seconds), "mean_active_fps": mean,
            "max_one_second_fps": max(per_second.values())}


if __name__ == "__main__":
    rows = load()
    summary = {"run_id": RUN_ID, "photo": photo_chart(rows),
               "video": video_chart(rows),
               "photo_latency_definition": "camera capture to Pi5 receipt via WFD and Ethernet",
               "video_fps_definition": "Pi5 received frames in each active viewing second"}
    (HERE / "summary.json").write_text(json.dumps(summary, indent=2,
                                                 ensure_ascii=False) + "\n",
                                       encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
