"""Plot interval-averaged sender video rate from the archived pilot logs.

This is not receiver FPS: the November 30 Pi5 per-frame media log was not
preserved. Intervals include any time for which live view was not selected.
"""

import csv
import json
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates


ROOT = Path(__file__).resolve().parent
ROBOTS = ("R1", "R2", "R3", "R5")
COLORS = {"R1": "#2563eb", "R2": "#e76f51", "R3": "#2a9d8f", "R5": "#8e62ad"}


def samples(robot):
    rows = []
    with (ROOT / robot / "events.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            if event.get("event") == "LIVE_STREAM_STOPPED":
                rows.append((event["utc_ns"] / 1e9, event["frames_sent"]))
    # A duplicated stop event does not add a new measurement.
    return [(t, n) for i, (t, n) in enumerate(rows)
            if i == 0 or (t, n) != rows[i - 1]]


def main():
    intervals = []
    for robot in ROBOTS:
        rows = samples(robot)
        for (start, before), (end, after) in zip(rows, rows[1:]):
            if end <= start or after <= before:
                continue
            intervals.append(dict(robot=robot, start_utc=datetime.fromtimestamp(start).isoformat(),
                                  end_utc=datetime.fromtimestamp(end).isoformat(),
                                  duration_s=round(end - start, 3), frames_delta=after - before,
                                  avg_sent_fps=round((after - before) / (end - start), 3),
                                  interpretation="whole-interval average; idle time included"))
    with (ROOT / "video_sparse_intervals.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(intervals[0]))
        writer.writeheader()
        writer.writerows(intervals)

    fig, ax = plt.subplots(figsize=(11.5, 5.2), dpi=160)
    for robot in ROBOTS:
        selected = [row for row in intervals if row["robot"] == robot]
        for row in selected:
            x0 = datetime.fromisoformat(row["start_utc"])
            x1 = datetime.fromisoformat(row["end_utc"])
            y = row["avg_sent_fps"]
            ax.plot([x0, x1], [y, y], color=COLORS[robot], linewidth=3,
                    solid_capstyle="butt", label=robot if row is selected[0] else None)
            ax.plot([x0, x1], [y, y], "|", color=COLORS[robot], markersize=12)
            ax.text(x0 + (x1 - x0) / 2, y + 0.17,
                    f'{y:.2f} ({row["frames_delta"]} frame)',
                    ha="center", va="bottom", color=COLORS[robot], fontsize=8)
    ax.set_title("Lượt bốn robot: tốc độ gửi video bình quân giữa các mốc log")
    ax.set_ylabel("Frame gửi thành công / giây (trung bình toàn khoảng)")
    ax.set_xlabel("Thời điểm ngày 30/11/2026")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S"))
    ax.grid(axis="y", alpha=0.25)
    ax.set_ylim(bottom=0)
    ax.legend(loc="upper left", title="Robot nguồn")
    fig.text(0.01, 0.015,
             "Không phải FPS nhận tại Pi5; khoảng đo có thể gồm lúc không phát live. "
             "R5 chỉ có một mốc dừng nên không tính được tốc độ.", fontsize=8)
    fig.autofmt_xdate(rotation=0)
    fig.tight_layout(rect=(0, 0.055, 1, 1))
    fig.savefig(ROOT / "video_sparse_rate_timeline.png")
    fig.savefig(ROOT / "video_sparse_rate_timeline.pdf")
    plt.close(fig)


if __name__ == "__main__":
    main()
