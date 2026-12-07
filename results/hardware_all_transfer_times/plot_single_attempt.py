"""Plot completed transfers with exactly one application-level IMAGE_TX."""

import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


HERE = Path(__file__).resolve().parent
INPUT = HERE / "all_verified_transfers.csv"
OUTPUT = HERE / "single_attempt_transfer_distribution"
LABELS = {
    "intra_no_move": "Nội cụm, không chuyển",
    "post_move": "Gửi sau chuyển cụm",
    "relay_after_move": "Relay, chặng cuối",
}
COLORS = {
    "intra_no_move": "#4477AA",
    "post_move": "#EE6677",
    "relay_after_move": "#228833",
}
MARKERS = {
    "intra_no_move": "o",
    "post_move": "D",
    "relay_after_move": "s",
}


def main():
    with INPUT.open(newline="", encoding="utf-8") as stream:
        rows = [
            row for row in csv.DictReader(stream)
            if int(row["tx_attempts"]) == 1
        ]
    if not rows:
        raise RuntimeError("No completed single-attempt transfers found")

    seconds = np.asarray([float(row["send_to_rx_s"]) for row in rows])
    count_under = int(np.count_nonzero(seconds < 0.1))
    n = len(rows)

    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "savefig.facecolor": "white",
    })
    fig, (ax_scatter, ax_cdf) = plt.subplots(
        1, 2, figsize=(12, 4.8), constrained_layout=True,
        gridspec_kw={"width_ratios": [1.1, 1]},
    )
    fig.suptitle(f"Thời gian truyền dữ liệu: {n} lượt không gửi lại ở tầng ứng dụng",
                 fontsize=13, fontweight="bold")

    for category in LABELS:
        subset = [row for row in rows if row["category"] == category]
        if not subset:
            continue
        ax_scatter.scatter(
            [int(row["bytes"]) / 1024 for row in subset],
            [float(row["send_to_rx_s"]) for row in subset],
            label=f"{LABELS[category]} ({len(subset)})",
            c=COLORS[category], marker=MARKERS[category], s=42,
            alpha=0.75, edgecolors="white", linewidths=0.45,
        )
    ax_scatter.axhline(0.1, color="#333333", linestyle="--", linewidth=1.1,
                       label="Mốc 0,1 s")
    ax_scatter.set(xlabel="Dung lượng dữ liệu (KiB)",
                   ylabel="Từ bắt đầu gửi đến nhận đủ (s)",
                   title="Thời gian theo dung lượng", yscale="log",
                   ylim=(0.005, 6), xlim=(0, 69))
    ax_scatter.grid(axis="y", which="both", alpha=0.22)
    ax_scatter.legend(loc="upper right", fontsize=8, frameon=True)

    sorted_seconds = np.sort(seconds)
    cumulative = np.arange(1, n + 1) / n * 100
    ax_cdf.step(sorted_seconds, cumulative, where="post", color="#4477AA",
                linewidth=2.2)
    ax_cdf.axvline(0.1, color="#333333", linestyle="--", linewidth=1.1)
    ax_cdf.scatter([0.1], [count_under / n * 100], s=72, color="#EE6677",
                   zorder=3, edgecolors="white", linewidths=0.7)
    ax_cdf.annotate(
        f"{count_under}/{n} lượt ({count_under / n:.1%})\ndưới 0,1 s",
        xy=(0.1, count_under / n * 100), xytext=(0.18, 52),
        arrowprops={"arrowstyle": "->", "color": "#555555"},
        fontsize=9, ha="left", va="center",
        bbox={"boxstyle": "round,pad=0.3", "facecolor": "white",
              "edgecolor": "#cccccc"},
    )
    ax_cdf.set(xlabel="Từ bắt đầu gửi đến nhận đủ (s)",
               ylabel="Tỷ lệ lượt đã nhận đủ (%)",
               title="Phân bố tích lũy", xscale="log", xlim=(0.005, 6),
               ylim=(0, 102))
    ax_cdf.grid(alpha=0.22)
    fig.supxlabel("Thời gian đo từ IMAGE_TX đến IMAGE_RX_VERIFIED; chỉ lấy lượt có một IMAGE_TX",
                 fontsize=8, color="#555555")

    for suffix in ("png", "pdf"):
        fig.savefig(OUTPUT.with_suffix(f".{suffix}"), dpi=300)
    plt.close(fig)
    print(f"n={n}, under_0.1_s={count_under}, median={np.median(seconds):.6f}s")
    print(OUTPUT.with_suffix(".png"))


if __name__ == "__main__":
    main()
