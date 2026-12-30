"""Compare SnowWatch with hand-labelled snow on 1 km squares of Scottish hills.

Labels are the "Manual" part of the SPUN dataset (Howe, doi:10.5281/zenodo.20055817, CC BY 4.0):
percent snow cover per 10 m pixel, traced from 25 cm aerial photos taken within a day of the
Sentinel-2 pass. Download dataset_metadata.csv and zarr_files.zip, unzip them into one folder, then:

    python -m pip install zarr
    python validation/collect_hills.py path/to/folder

Writes hill_squares.csv, one row per square.
"""
import csv
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from pystac_client import Client
from rasterio.transform import from_origin
from rasterio.warp import transform as warp_xy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import snowwatch as sw

CLOUD = 200                                    # label value for cloud
BINS = [(0, 0), (0, 25), (25, 50), (50, 75), (75, 100)]      # percent snow cover: above lo, up to hi
NAMES = ["0", "1_25", "25_50", "50_75", "75_100"]
LETTERS = "ABCDEFGHJKLMNOPQRSTUVWXYZ"          # British National Grid letters skip I


def square_corner(name):
    """South-west corner in EPSG:27700 of a 1 km square such as NN9796."""
    a, b = LETTERS.index(name[0]), LETTERS.index(name[1])
    east = ((a - 2) % 5) * 5 + b % 5
    north = 19 - (a // 5) * 5 - b // 5
    return east * 100_000 + int(name[2:4]) * 1000, north * 100_000 + int(name[4:6]) * 1000


def to_20m(label):
    """Mean cover of each 2 x 2 block of 10 m labels. NaN where any of the four is cloud."""
    a = np.where(label == CLOUD, np.nan, label.astype(float))
    return a.reshape(50, 2, 50, 2).mean((1, 3))


def near_snow(cover):
    """True where the pixel or one of its eight neighbours has any labelled snow."""
    p = np.pad(np.nan_to_num(cover) > 0, 1)
    return np.any([p[1 + i:51 + i, 1 + j:51 + j] for i in (-1, 0, 1) for j in (-1, 0, 1)], axis=0)


def compare(cover, cls):
    labelled = np.isfinite(cover)
    hidden = np.isin(cls, (3, 4))       # class 4 is scored separately in score_haze_rule.py
    both = labelled & np.isin(cls, (1, 2))
    snow = both & (cls == 2)
    row = {"labelled_px": int(labelled.sum()), "sw_masked_px": int((labelled & hidden).sum()),
           "compared_px": int(both.sum()), "label_cover_px": round(float(cover[both].sum()) / 100, 2),
           "snow_far_px": int((snow & ~near_snow(cover)).sum())}
    for (lo, hi), name in zip(BINS, NAMES):
        m = both & ((cover == 0) if hi == 0 else (cover > lo) & (cover <= hi))
        row |= {f"n_{name}": int(m.sum()), f"snow_{name}": int((m & snow).sum())}
    row["label_snow_masked_px"] = int((labelled & hidden & (np.nan_to_num(cover) > 50)).sum())
    return row


def one_square(path):
    import zarr
    chip = zarr.open(str(path), mode="r")
    info = dict(chip.attrs)
    name, day, tile = info["osgb_tile_name"], info["satellite_date"], info["source_s2_product_id"].split("_")[5]
    east, north = square_corner(name)
    (lon,), (lat,) = warp_xy("EPSG:27700", "EPSG:4326", [east + 500], [north + 500])
    items = [i for i in Client.open(sw.STAC).search(
        collections=[sw.COLL], intersects={"type": "Point", "coordinates": [lon, lat]}, datetime=day).items()
        if f"_{tile}_" in i.id]
    base = {"square": name, "satellite_date": day, "flight_date": info["flight_date"]}
    if not items:
        return base | {"items": ""}
    # Arrays are stored south row first; flipping them lines up with the satellite bands to within 10 m
    cover = to_20m(chip["label"][:][::-1])
    cls = sw.classify(items, ("EPSG:27700", from_origin(east, north + 1000, 20, 20), 50, 50))
    return base | {"items": " ".join(i.id for i in items)} | compare(cover, cls)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    root = Path(sys.argv[1])
    with (root / "dataset_metadata.csv").open(newline="") as fh:
        paths = [root / r["relative_path"] for r in csv.DictReader(fh) if r["label_type"] == "Manual"]
    next(Client.open(sw.STAC).search(collections=[sw.COLL], max_items=1).items())   # load pystac before threading
    with ThreadPoolExecutor(16) as pool:
        rows = list(pool.map(one_square, paths))
    used = sorted((r for r in rows if r["items"]), key=lambda r: (r["satellite_date"], r["square"]))
    with (HERE / "hill_squares.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, used[0].keys())
        w.writeheader()
        w.writerows(used)
    print(f"{len(used)} of {len(rows)} squares had a Collection 1 scene")


if __name__ == "__main__":
    main()
