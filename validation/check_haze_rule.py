"""Before-and-after check of the rule that finds snow patches through haze (class 4).

Needs the SPUN labels described in collect_hills.py:

    python validation/check_haze_rule.py path/to/folder

1. Hills: how much labelled snow hidden by the cloud mask does the rule bring back?
2. Snow-free passes: how much false snow does it add in 3 km boxes around UK stations that measured
   0 cm? The passes are listed in haze_snow_free_passes.csv.

Writes haze_rule_hills.csv and haze_rule_snow_free.csv.
"""
import csv
import json
import sys
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np
from pystac import Item
from rasterio.transform import from_origin
from rasterio.warp import transform as warp_xy

from collect_hills import HERE, square_corner, sw, to_20m

SETTING_DATE = "2021-06-21"      # the only hill scene used to choose the thresholds


@lru_cache(None)
def load(key):
    with urllib.request.urlopen(f"{sw.STAC}/collections/{sw.COLL}/items/{key}", timeout=60) as r:
        return Item.from_dict(json.load(r))


def read(name):
    with (HERE / name).open(newline="") as fh:
        return list(csv.DictReader(fh))


def write(name, rows):
    with (HERE / name).open("w", newline="") as fh:
        w = csv.DictWriter(fh, rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def hill(row, root):
    east, north = square_corner(row["square"])
    cls = sw.classify([load(k) for k in row["items"].split()], ("EPSG:27700", from_origin(east, north + 1000, 20, 20), 50, 50))
    import zarr
    path = root / f"zarr_files/original_training_set/{row['satellite_date'].replace('-', '')}_{row['square']}.zarr"
    cover = to_20m(zarr.open(str(path), mode="r")["label"][:][::-1])
    snow = np.nan_to_num(cover) > 50
    return {"square": row["square"], "satellite_date": row["satellite_date"],
            "used_for": "setting" if row["satellite_date"] == SETTING_DATE else "testing",
            "mostly_snow_px": int(snow.sum()), "hidden_before": int((snow & (cls >= 3)).sum()),
            "recovered": int((snow & (cls == 4)).sum()), "false_snow": int(((cover == 0) & (cls == 4)).sum()),
            "in_labelled_cloud": int((np.isnan(cover) & (cls == 4)).sum())}


def snow_free(row, stations):
    s = stations[row["station"]]
    lon, lat = float(s["lon"]), float(s["lat"])
    crs = f"EPSG:{sw.utm_epsg(lon, lat)}"
    (x,), (y,) = warp_xy("EPSG:4326", crs, [lon], [lat])
    cls = sw.classify([load(k) for k in row["items"].split()], (crs, from_origin(x - 1500, y + 1500, 20, 20), 150, 150))
    return {"station": row["station"], "date": row["date"], "used_for": row["used_for"],
            "cloud_px": int((cls >= 3).sum()), "snow_before": int((cls == 2).sum()), "added_by_rule": int((cls == 4).sum())}


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    root, stations = Path(sys.argv[1]), {r["station"]: r for r in read("stations.csv")}
    load(read("hill_squares.csv")[0]["items"].split()[0])      # load pystac before threading
    with ThreadPoolExecutor(16) as pool:
        hills = list(pool.map(lambda r: hill(r, root), read("hill_squares.csv")))
        free = list(pool.map(lambda r: snow_free(r, stations), read("haze_snow_free_passes.csv")))
    write("haze_rule_hills.csv", hills)
    write("haze_rule_snow_free.csv", free)
    for name, rows, by in (("hills", hills, "satellite_date"), ("snow-free passes", free, "used_for")):
        groups = defaultdict(list)
        for r in rows:
            groups[r["used_for"], r[by]].append(r)
        for key, rs in sorted(groups.items()):
            print(name, *key, len(rs), {k: sum(r[k] for r in rs) for k, v in rs[0].items() if isinstance(v, int)})


if __name__ == "__main__":
    main()
