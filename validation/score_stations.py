"""Score station_matchups.csv: how often does the map say "snow" at each measured depth?

Reads only the saved table, so it runs offline in seconds. Writes results.csv and
detection_by_depth.png and prints the same numbers.
"""
import csv
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
DEPTHS = [("0 cm", 0, 0), ("1–4 cm", 1, 49), ("5–14 cm", 50, 149), ("15+ cm", 150, 10**6)]   # limits in mm
BOXES = {1: 1, 3: 5, 11: 61}      # box width in pixels: clear pixels needed (over half the box)
MAIN_BOX = 3


def mapped_snow(row, box):
    """True or False for the map's answer in the box, or None if too little of it was cloud-free."""
    clear, snow = int(row[f"clear_{box}"]), int(row[f"snow_{box}"])
    return snow / clear >= 0.5 if clear >= BOXES[box] else None


def interval(by_station, n=5000, seed=1):
    """95% bootstrap interval. Resamples whole stations, because days at one station are not independent."""
    hits = np.array([sum(v) for v in by_station.values()])
    total = np.array([len(v) for v in by_station.values()])
    pick = np.random.default_rng(seed).integers(0, len(hits), (n, len(hits)))
    return np.percentile(100 * hits[pick].sum(1) / total[pick].sum(1), [2.5, 97.5])


def score(rows, box):
    out = []
    for group in ("UK", "Norway"):
        for label, lo, hi in DEPTHS:
            chosen = [r for r in rows if r["group"] == group and lo <= int(r["depth_mm"]) <= hi]
            by_station = defaultdict(list)
            for r in chosen:
                answer = mapped_snow(r, box)
                if answer is not None:
                    by_station[r["station"]].append(answer)
            clear, snow = sum(map(len, by_station.values())), sum(map(sum, by_station.values()))
            if not clear:
                continue
            low, high = interval(by_station) if len(by_station) >= 5 else ("", "")
            out.append({"box_m": box * 20, "group": group, "measured_depth": label, "passes_read": len(chosen),
                        "clear_views": clear, "stations": len(by_station), "mapped_as_snow": snow,
                        "pct_mapped_as_snow": round(100 * snow / clear, 1),
                        "ci_low": low if low == "" else round(low, 1), "ci_high": high if high == "" else round(high, 1)})
    return out


def plot(results, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ink, muted = "#0b0b0b", "#52514e"
    fig, ax = plt.subplots(figsize=(8, 4.2), facecolor="#ffffff")
    ax.set_facecolor("#ffffff")
    labels = [d[0] for d in DEPTHS]
    for group, colour, shift in (("UK", "#257de0", -0.13), ("Norway", "#f47230", 0.13)):
        for i, r in enumerate(x for x in results if x["group"] == group):
            x = labels.index(r["measured_depth"]) + shift
            if r["ci_low"] != "":
                ax.plot([x, x], [r["ci_low"], r["ci_high"]], color=colour, lw=2, solid_capstyle="round")
            ax.plot(x, r["pct_mapped_as_snow"], "o", ms=9, color=colour, mec="#ffffff", mew=1.5,
                    label=group if i == 0 else None)
            ax.annotate(f"{r['pct_mapped_as_snow']:g}%\nn={r['clear_views']}", (x, r["pct_mapped_as_snow"]),
                        xytext=(-8 if shift < 0 else 8, 0), textcoords="offset points", va="center",
                        ha="right" if shift < 0 else "left", fontsize=8.5, color=ink)
    ax.set_xticks(range(len(labels)), labels)
    ax.set_xlim(-0.6, len(labels) - 0.4)
    ax.set_ylim(-6, 106)
    ax.set_yticks(range(0, 101, 25), [f"{v}%" for v in range(0, 101, 25)])
    ax.set_xlabel("Snow depth measured at the station", color=muted)
    ax.set_title("Share of clear views that SnowWatch mapped as snow", loc="left", fontsize=11, color=ink)
    ax.grid(axis="y", color="#e1e0d9", lw=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=muted, length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.legend(frameon=False, loc="lower right", labelcolor=ink)
    fig.text(0.01, 0.01, "Lines: 95% intervals, resampling stations. n = clear views. One clear UK view at 15+ cm, so no interval.",
             fontsize=8, color=muted)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path, dpi=130)
    plt.close(fig)


def main():
    with (HERE / "station_matchups.csv").open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    results = [r for box in BOXES for r in score(rows, box)]
    with (HERE / "results.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, results[0].keys())
        w.writeheader()
        w.writerows(results)
    for r in results:
        print(f"{r['box_m']:4d} m  {r['group']:7s}{r['measured_depth']:>8s}  {r['mapped_as_snow']:3d}/{r['clear_views']:<3d}"
              f" = {r['pct_mapped_as_snow']:5.1f}%  [{r['ci_low']}–{r['ci_high']}]  {r['stations']} stations")
    plot([r for r in results if r["box_m"] == MAIN_BOX * 20], HERE / "detection_by_depth.png")


if __name__ == "__main__":
    main()
