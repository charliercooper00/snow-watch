"""Match SnowWatch classifications to daily snow depths measured at weather stations.

For each station-day with both a depth reading and a Sentinel-2 pass, run the same
classify() that makes the maps on a 220 m box around the station and save pixel counts.
Depths come from GHCN-Daily (NOAA, public bucket). Writes station_matchups.csv.
"""
import csv, random, sys, urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import numpy as np
from rasterio.transform import from_origin
from rasterio.enums import Resampling
from rasterio.warp import transform as warp_xy
from pystac_client import Client
import snowwatch as sw

GHCN = "https://noaa-ghcn-pds.s3.amazonaws.com/csv/by_station/{}.csv"
PERIOD = {"UK": ("2018-01-01", "2026-12-29"), "Norway": ("2023-10-01", "2026-06-30")}
MONTHS = (10, 11, 12, 1, 2, 3, 4, 5, 6)
# Passes tried per station in each depth class. UK snow is rare, so every UK snow day is tried.
SAMPLE = {"UK": {"none": 60, "thin": None, "deep": None}, "Norway": {"none": 30, "thin": None, "deep": 30}}
SIZE, RES = 11, 20          # 11 x 11 pixels of 20 m, centred on the station
FIELDS = ["station", "group", "date", "depth_mm", "items"] + [
    f"{k}_{n}" for n in (1, 3, 11) for k in ("clear", "snow", "cloud")]


def depth_class(mm):
    return "none" if mm == 0 else "thin" if mm < 50 else "deep"


def depths(station, start, end):
    with urllib.request.urlopen(GHCN.format(station), timeout=120) as r:
        rows = csv.reader(r.read().decode().splitlines())
        out = {}
        for row in rows:
            day = f"{row[1][:4]}-{row[1][4:6]}-{row[1][6:]}"
            if row[2] == "SNWD" and not row[5] and start <= day <= end and int(day[5:7]) in MONTHS:
                out[day] = int(row[3])      # row[5] is GHCN's quality flag; flagged readings are dropped
        return out


def station_grid(lat, lon):
    crs = f"EPSG:{sw.utm_epsg(lon, lat)}"
    (x,), (y,) = warp_xy("EPSG:4326", crs, [lon], [lat])
    return crs, from_origin(x - SIZE * RES / 2, y + SIZE * RES / 2, RES, RES), SIZE, SIZE


def counts(cls):
    out, mid = {}, SIZE // 2
    for n in (1, 3, 11):
        box = cls[mid - n // 2:mid + n // 2 + 1, mid - n // 2:mid + n // 2 + 1]
        out |= {f"clear_{n}": int(np.isin(box, (1, 2)).sum()), f"snow_{n}": int((box == 2).sum()),
                f"cloud_{n}": int((box >= 3).sum())}
    return out


def plan(st):
    start, end = PERIOD[st["group"]]
    obs = depths(st["station"], start, end)
    by_day = defaultdict(list)
    years = range(int(start[:4]), int(end[:4]) + 1)
    point = {"type": "Point", "coordinates": [float(st["lon"]), float(st["lat"])]}
    client = Client.open(sw.STAC)
    for y in years:
        for it in client.search(collections=[sw.COLL], intersects=point, limit=200,
                                datetime=f"{max(start, f'{y}-01-01')}/{min(end, f'{y}-12-31')}").items():
            day = it.datetime.date().isoformat()
            if day in obs:
                by_day[day].append(it)
    rng, chosen = random.Random(st["station"]), []
    for name, n in SAMPLE[st["group"]].items():
        days = sorted(d for d in by_day if depth_class(obs[d]) == name)
        chosen += days if n is None or len(days) <= n else rng.sample(days, n)
    return [(st, d, obs[d], by_day[d]) for d in chosen]


def match(case):
    st, day, mm, items = case
    grid = station_grid(float(st["lat"]), float(st["lon"]))
    try:
        # classify() always calls these scene classes cloud, so skip its other reads if nothing can be clear
        scl = sw.mosaic([sw.read_onto_grid(i.assets["scl"].href, grid, Resampling.nearest) for i in items])
        cls = (np.where(np.isnan(scl), 0, 3) if (np.isnan(scl) | np.isin(scl, sw.SCL_CLOUD)).all()
               else sw.classify(items, grid))
    except Exception as e:
        print(f"  {st['name']} {day}: {type(e).__name__}: {e}", file=sys.stderr)
        return None
    return {"station": st["station"], "group": st["group"], "date": day, "depth_mm": mm,
            "items": " ".join(i.id for i in items), **counts(cls)}


def main():
    with (HERE / "stations.csv").open(newline="") as fh:
        stations = list(csv.DictReader(fh))
    next(Client.open(sw.STAC).search(collections=[sw.COLL], max_items=1).items())   # load pystac before threading
    with ThreadPoolExecutor(16) as pool:
        cases = [c for cs in pool.map(plan, stations) for c in cs]
        print(f"{len(cases)} station-days to read", flush=True)
        rows = list(pool.map(match, cases))
    failed = rows.count(None)
    rows = sorted((r for r in rows if r), key=lambda r: (r["group"], r["station"], r["date"]))
    with (HERE / "station_matchups.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} saved, {failed} failed")


if __name__ == "__main__":
    main()
