"""Draw a true-colour image (1.2 km wide) for every pass where the map and the station disagree.

Writes disagreements_no_snow_measured.png and disagreements_snow_missed.png. Needs internet.
"""
import csv
import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pystac import Item
from rasterio.transform import from_origin

import collect_stations as collect
from score_stations import HERE, MAIN_BOX, mapped_snow

sw = collect.sw


def picture(row, station):
    items = []
    for key in row["items"].split():
        with urllib.request.urlopen(f"{sw.STAC}/collections/{sw.COLL}/items/{key}", timeout=60) as r:
            items.append(Item.from_dict(json.load(r)))
    crs, t, _, _ = collect.station_grid(float(station["lat"]), float(station["lon"]))
    return sw.rgb(items, (crs, from_origin(t.c - 500, t.f + 500, 10, 10), 122, 122))


def sheet(rows, stations, path, cols=7):
    with ThreadPoolExecutor(12) as pool:
        images = list(pool.map(lambda r: picture(r, stations[r["station"]]), rows))
    lines = -(-len(rows) // cols)
    fig, axes = plt.subplots(lines, cols, figsize=(15, 2.4 * lines), squeeze=False)
    for ax in axes.flat:
        ax.axis("off")
    for ax, r, img in zip(axes.flat, rows, images):
        ax.imshow(img)
        ax.plot(60.5, 60.5, "r+", ms=9)
        ax.set_title(f"{stations[r['station']]['name']}\n{r['date']}, {int(r['depth_mm']) / 10:g} cm", fontsize=7)
    fig.tight_layout()
    fig.savefig(path, dpi=70, pil_kwargs={"optimize": True})
    plt.close(fig)


def main():
    with (HERE / "stations.csv").open(newline="") as fh:
        stations = {r["station"]: r for r in csv.DictReader(fh)}
    with (HERE / "station_matchups.csv").open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    false_snow = [r for r in rows if r["depth_mm"] == "0" and mapped_snow(r, MAIN_BOX) is True]
    missed = [r for r in rows if int(r["depth_mm"]) >= 50 and mapped_snow(r, MAIN_BOX) is False]
    sheet(false_snow, stations, HERE / "disagreements_no_snow_measured.png")
    sheet(missed, stations, HERE / "disagreements_snow_missed.png")
    print(f"{len(false_snow)} with no snow measured, {len(missed)} with 5 cm or more missed")


if __name__ == "__main__":
    main()
