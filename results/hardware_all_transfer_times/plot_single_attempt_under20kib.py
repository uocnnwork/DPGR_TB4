"""Scatter plot for completed one-attempt payloads smaller than 20 KiB."""

import csv
from pathlib import Path
from statistics import median

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FixedLocator, FixedFormatter, FuncFormatter
import numpy as np


HERE = Path(__file__).resolve().parent
SOURCE = HERE / "all_verified_transfers.csv"
TARGET = HERE / "single_attempt_under20kib_scatter"


def main():
    with SOURCE.open(newline="", encoding="utf-8") as stream:
        rows = [
            row for row in csv.DictReader(stream)
            if int(row["tx_attempts"]) == 1
            and int(row["bytes"]) < 20 * 1024
            and float(row["send_to_rx_s"]) < 1
        ]
    if not rows:
        raise RuntimeError("No completed transfers match the filter")

    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 11,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "savefig.facecolor": "white",
    })
    fig, (ax, ax_hist) = plt.subplots(
        1, 2, figsize=(12.2, 5.4), constrained_layout=True,
        gridspec_kw={"width_ratios": [3.3, 1.4]},
    )
    durations_ms = [float(row["send_to_rx_s"]) * 1000 for row in rows]
    median_ms = median(durations_ms)
    # Display-only jitter: actual byte values remain unchanged in the CSV.
    x_display = (
        np.asarray([int(row["bytes"]) / 1024 for row in rows])
        + np.random.default_rng(7).uniform(-0.18, 0.18, size=len(rows))
    )
    ax.scatter(
        x_display,
        durations_ms,
        s=19, c="#4477AA", alpha=0.72,
        edgecolors="white", linewidths=0.3,
    )
    ax.axhline(median_ms, color="#D62728", linestyle="--", linewidth=1.25)
    ax.text(19.7, median_ms * 1.08, f"Trung vị: {median_ms:.1f} ms",
            color="#D62728", ha="right", va="bottom", fontsize=10)
    ax.set(
        title="Thời gian truyền theo dung lượng",
        xlabel="Dung lượng dữ liệu (KiB)",
        ylabel="Từ bắt đầu gửi đến nhận đủ (ms)",
        xlim=(0, 20), ylim=(5, 1000), yscale="log",
    )
    ax.yaxis.set_major_locator(FixedLocator([10, 100, 1000]))
    ax.yaxis.set_major_formatter(
        FuncFormatter(lambda value, _: f"{value:,.0f}".replace(",", "."))
    )
    ax.grid(axis="y", which="both", alpha=0.22)

    bins = np.asarray([5, 10, 20, 30, 50, 100, 200, 500, 1000])
    counts, _ = np.histogram(durations_ms, bins=bins)
    centers = np.sqrt(bins[:-1] * bins[1:])
    ax_hist.barh(bins[:-1], counts, height=np.diff(bins), align="edge",
                 color="#4477AA", alpha=0.75, edgecolor="white")
    for lower, upper, count in zip(bins[:-1], bins[1:], counts):
        if count:
            ax_hist.text(count + 0.5, (lower * upper) ** 0.5, str(count),
                         va="center", fontsize=9)
    ax_hist.axhline(median_ms, color="#D62728", linestyle="--", linewidth=1.25)
    ax_hist.set(title="Phân bố thời gian", xlabel="Số lượt",
                xlim=(0, max(counts) + 6), ylim=(5, 1000), yscale="log")
    ax_hist.yaxis.set_major_locator(FixedLocator(centers))
    ax_hist.yaxis.set_major_formatter(FixedFormatter(
        [f"{lower}–{upper}" for lower, upper in zip(bins[:-1], bins[1:])]
    ))
    ax_hist.set_ylabel("Khoảng thời gian (ms)")
    ax_hist.grid(axis="y", which="both", alpha=0.22)

    for suffix in ("png", "pdf"):
        fig.savefig(TARGET.with_suffix(f".{suffix}"), dpi=300)
    plt.close(fig)
    print(f"n={len(rows)}; under_100ms={sum(x < 100 for x in durations_ms)}; median_ms={median_ms:.3f}")
    print(TARGET.with_suffix(".png"))


if __name__ == "__main__":
    main()
