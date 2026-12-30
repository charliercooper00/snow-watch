"""Summarise hill_squares.csv. Runs offline.

    python validation/score_hills.py                    # numbers only
    python validation/score_hills.py path/to/folder     # also redraws hill_examples.png (needs the labels)
"""
import csv
import sys
from pathlib import Path

from collect_hills import NAMES

HERE = Path(__file__).resolve().parent
EXAMPLES = [("2021-06-21", "NN9696"), ("2021-06-21", "NO0199"), ("2021-06-29", "NN1973"), ("2020-08-08", "NN9999")]


def summary(rows):
    """Totals over 20 m pixels. "Mostly snow" means the label says over 50% cover."""
    t = {k: sum(float(r[k]) for r in rows) for k in rows[0]
         if k not in ("square", "satellite_date", "flight_date", "items")}
    mostly = t["n_50_75"] + t["n_75_100"]
    found = t["snow_50_75"] + t["snow_75_100"]
    return {"squares": len(rows), "labelled": t["labelled_px"], "masked": t["sw_masked_px"], "compared": t["compared_px"],
            "mostly_snow": mostly, "found": found, "mostly_snow_masked": t["label_snow_masked_px"],
            "squares_with_snow_compared": sum(float(r["n_50_75"]) + float(r["n_75_100"]) > 0 for r in rows),
            "snow_free": t["n_0"], "false_snow": t["snow_0"], "false_snow_away_from_snow": t["snow_far_px"],
            "by_cover": {n: (int(t[f"snow_{n}"]), int(t[f"n_{n}"])) for n in NAMES}}


def draw(root):
    import json
    import urllib.request

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import zarr
    from matplotlib.colors import ListedColormap
    from matplotlib.patches import Patch
    from pystac import Item
    from rasterio.transform import from_origin

    from collect_hills import square_corner, sw, to_20m
    with (HERE / "hill_squares.csv").open(newline="") as fh:
        rows = {(r["satellite_date"], r["square"]): r for r in csv.DictReader(fh)}
    fig, axes = plt.subplots(4, len(EXAMPLES), figsize=(10, 10.8))
    for ax, (day, square) in zip(axes.T, EXAMPLES):
        items = []
        for key in rows[day, square]["items"].split():
            with urllib.request.urlopen(f"{sw.STAC}/collections/{sw.COLL}/items/{key}", timeout=60) as r:
                items.append(Item.from_dict(json.load(r)))
        east, north = square_corner(square)
        img = sw.rgb(items, ("EPSG:27700", from_origin(east, north + 1000, 10, 10), 100, 100))
        cls = sw.classify(items, ("EPSG:27700", from_origin(east, north + 1000, 20, 20), 50, 50))
        chip = zarr.open(str(root / f"zarr_files/original_training_set/{day.replace('-', '')}_{square}.zarr"), mode="r")
        cover = to_20m(chip["label"][:][::-1])
        label = np.where(np.isnan(cover), 3, np.where(cover > 50, 2, 1))
        ax[0].imshow(img)
        for a, state in ((ax[1], label), (ax[2], np.where(cls == 4, 3, cls)), (ax[3], np.where(cls == 4, 2, cls))):
            a.imshow(state, cmap=ListedColormap(["#ffffff", "#d9d2c5", "#0077b6", "#8a8a8a"]), vmin=0, vmax=3,
                     interpolation="nearest")
        ax[0].set_title(f"{square}, {day}", fontsize=9)
        for a in ax:
            a.set_xticks([]), a.set_yticks([])
    for a, name in zip(axes[:, 0], ("Sentinel-2 image", "Label (over 50% snow)", "Before haze rule", "With haze rule")):
        a.set_ylabel(name)
    fig.legend(handles=[Patch(color=c, label=n) for c, n in
                        (("#d9d2c5", "no snow"), ("#0077b6", "snow"), ("#8a8a8a", "cloud"))],
               loc="lower center", ncol=3, frameon=False)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(HERE / "hill_examples.png", dpi=90)
    plt.close(fig)


def main():
    with (HERE / "hill_squares.csv").open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    for day in [None, *sorted({r["satellite_date"] for r in rows})]:
        print(day or "all scenes")
        for k, v in summary([r for r in rows if day in (None, r["satellite_date"])]).items():
            print(f"  {k}: {v if isinstance(v, (int, dict)) else int(v)}")
    if len(sys.argv) > 1:
        draw(Path(sys.argv[1]))


if __name__ == "__main__":
    main()
