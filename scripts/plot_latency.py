"""Generate latency comparison and trend charts from data/latency_log.csv."""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

MODEL_ORDER = [
    "dwd_icon_det",
    "dwd_icon_ens",
    "dwd_aicon_det",
    "noaa_gfs_det",
    "noaa_gefs_ens",
    "noaa_aigfs_det",
    "noaa_aigefs_ens",
    "ecmwf_ifs_det",
    "ecmwf_ifs_ens",
    "ecmwf_aifs_det",
    "ecmwf_aifs_ens",
]


def load_data(csv_path: Path) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    for col in ("upstream_f072_min", "upstream_full_min", "openmeteo_api_min", "openmeteo_overhead_min"):
        df[col] = pd.to_numeric(df[col], errors="coerce") / 60.0  # Convert to hours
    df["run_init_dt"] = pd.to_datetime(df["run_init_utc"], utc=True)
    return df


def plot_comparison(df: pd.DataFrame, out_path: Path) -> None:
    agg = (
        df.groupby(["model_id", "display_name", "family", "model_type", "mode"], as_index=False)
        .agg(
            up_f72=("upstream_f072_min", "median"),
            up_full=("upstream_full_min", "median"),
            om_full=("openmeteo_api_min", "median"),
            n_up=("upstream_full_min", "count"),
            n_om=("openmeteo_api_min", "count"),
        )
    )
    order_map = {m: i for i, m in enumerate(MODEL_ORDER)}
    agg["sort_idx"] = agg["model_id"].map(lambda x: order_map.get(x, 999))
    agg = agg.sort_values("sort_idx", ascending=False).reset_index(drop=True)

    fig, ax = plt.subplots(figsize=(12.5, 6.8), dpi=160)
    y = np.arange(len(agg))
    h = 0.25

    b1 = ax.barh(y + h, agg["up_f72"].fillna(0), height=h, color="#0ea5e9", label="Upstream +72h Ready (Median)")
    b2 = ax.barh(y, agg["up_full"].fillna(0), height=h, color="#1e3a8a", label="Upstream Full Run Ready (Median)")
    b3 = ax.barh(y - h, agg["om_full"].fillna(0), height=h, color="#f59e0b", label="Open-Meteo API Ready (Median)")

    for idx, row in agg.iterrows():
        for val, offset, has_val in [
            (row["up_f72"], h, pd.notna(row["up_f72"])),
            (row["up_full"], 0.0, pd.notna(row["up_full"])),
            (row["om_full"], -h, pd.notna(row["om_full"])),
        ]:
            if has_val and val > 0:
                ax.text(val + 0.08, idx + offset, f"{val:.2f}h", va="center", fontsize=8.0, color="#1f2937")

    labels = [
        f"{r['display_name']}  (up={int(r['n_up'])}, om={int(r['n_om'])})"
        for _, r in agg.iterrows()
    ]
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=9.2)
    ax.set_xlabel("Release Latency After Model Init Time (Hours)", fontsize=10, fontweight="bold")
    ax.set_title(
        "NWP & AI Weather Model Latency: Upstream Open Data vs. Open-Meteo",
        fontsize=12.5,
        fontweight="bold",
        pad=28,
    )
    max_x = max(9.8, float(np.nanmax([agg["up_full"].max(), agg["om_full"].max(), 8.0])) + 1.0)
    ax.set_xlim(0, max_x)
    ax.grid(axis="x", linestyle="--", alpha=0.35)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, 1.06),
        ncol=3,
        frameon=False,
        fontsize=8.8,
    )

    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def plot_trend(df: pd.DataFrame, out_path: Path) -> None:
    cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=30)
    sub = df[df["run_init_dt"] >= cutoff].copy()
    if sub.empty:
        sub = df.copy()

    families = ["DWD ICON", "NOAA GFS", "ECMWF"]
    fig, axes = plt.subplots(1, 3, figsize=(16.5, 6.2), dpi=160, sharey=True)

    palette = {
        "Deterministic|Physics": ("#1e3a8a", "o", "-"),
        "Ensemble|Physics": ("#0284c7", "s", "--"),
        "Deterministic|AI": ("#dc2626", "^", "-"),
        "Ensemble|AI": ("#ea580c", "D", "--"),
    }

    for ax, fam in zip(axes, families):
        f_df = sub[sub["family"] == fam].sort_values("run_init_dt")
        for _, grp in f_df.groupby("model_id"):
            style_key = f"{grp['mode'].iloc[0]}|{grp['model_type'].iloc[0]}"
            color, marker, ls = palette.get(style_key, ("#334155", "o", "-"))
            label = grp["display_name"].iloc[0]

            up_pts = grp.dropna(subset=["upstream_full_min"])
            if not up_pts.empty:
                ax.plot(
                    up_pts["run_init_dt"],
                    up_pts["upstream_full_min"],
                    marker=marker,
                    linestyle=ls,
                    linewidth=1.6,
                    markersize=4.5,
                    color=color,
                    label=f"{label} (Upstream)",
                )
            om_pts = grp.dropna(subset=["openmeteo_api_min"])
            if not om_pts.empty:
                ax.plot(
                    om_pts["run_init_dt"],
                    om_pts["openmeteo_api_min"],
                    marker="x",
                    linestyle=":",
                    linewidth=1.2,
                    markersize=5.0,
                    color=color,
                    alpha=0.85,
                    label=f"{label} (Open-Meteo)",
                )

        ax.set_title(fam, fontsize=11, fontweight="bold")
        ax.grid(True, linestyle="--", alpha=0.3)
        ax.tick_params(axis="x", rotation=28, labelsize=8)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        if ax.has_data():
            ax.legend(
                fontsize=7.2,
                loc="upper center",
                bbox_to_anchor=(0.5, -0.18),
                ncol=1,
                frameon=False,
            )

    axes[0].set_ylabel("Latency (Hours)", fontsize=10, fontweight="bold")
    fig.suptitle(
        "30-Day Operational Release Latency Trend by Model Family (Upstream vs. Open-Meteo)",
        fontsize=12.5,
        fontweight="bold",
        y=0.98,
    )
    fig.tight_layout(rect=[0, 0.04, 1, 0.95])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description="Plot NWP latency charts from latency_log.csv.")
    parser.add_argument("--csv", default="data/latency_log.csv", help="Input CSV log path")
    parser.add_argument("--out-dir", default="charts", help="Output chart directory")
    args = parser.parse_args()

    csv_path = Path(args.csv)
    if not csv_path.exists():
        print(f"ERROR: missing CSV file: {csv_path}")
        return 1

    df = load_data(csv_path)
    out_dir = Path(args.out_dir)
    plot_comparison(df, out_dir / "latency_comparison.png")
    plot_trend(df, out_dir / "latency_trend.png")
    print(f"OK|plotted_rows={len(df)}|out_dir={out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
