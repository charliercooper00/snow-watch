#!/usr/bin/env python3
"""SnowWatch: map snow cover in UK mountains from Sentinel-2 L2A.

Data: Sentinel-2 Collection 1 L2A (ESA Copernicus) via the free Element 84
Earth Search STAC API on AWS. No account or API key needed.

Method
  NDSI = (green - swir16) / (green + swir16)
  snow  = clear & ((NDSI > 0.40 & green > 0.10 & nir > 0.11) | SCL == snow) & SCL != water
  cloud = SCL in {8, 9, 10} (medium/high cloud, thin cirrus), or blue > 0.20 with NDSI < 0.20 (cloud fringes)
  snow through haze = SCL cloud that is much brighter and snowier than the 300 m around it (see haze_patches)
Optional: Copernicus GLO-30 DEM for snow cover by elevation band and a snowline.

Usage
  python snowwatch.py --region cairngorms --days 30
  python snowwatch.py --region all --start 2026-11-01 --end 2027-04-30 --res 40
"""
import argparse, csv, datetime as dt, json, os, sys, warnings
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform as warp_xy, transform_bounds
from pystac_client import Client

os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "3")
os.environ.setdefault("AWS_NO_SIGN_REQUEST", "YES")

STAC = "https://earth-search.aws.element84.com/v1"
COLL = "sentinel-2-c1-l2a"
HERE = Path(__file__).parent
SCL_CLOUD = (8, 9, 10)
SCL_SNOW, SCL_WATER = 11, 6
CODES = {0: "no data", 1: "clear, no snow", 2: "snow", 3: "cloud", 4: "snow patch seen through haze"}


def utm_epsg(lon, lat):
    return (32600 if lat >= 0 else 32700) + min(60, int((lon + 180) // 6) + 1)


def make_grid(bbox, res):
    lon, lat = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    crs = f"EPSG:{utm_epsg(lon, lat)}"
    x0, y0, x1, y1 = transform_bounds("EPSG:4326", crs, *bbox)
    w, h = int(np.ceil((x1 - x0) / res)), int(np.ceil((y1 - y0) / res))
    return crs, from_origin(x0, y1, res, res), w, h


def read_onto_grid(href, grid, resampling, scale=None, offset=None):
    crs, transform, w, h = grid
    with rasterio.open(href) as src:
        with WarpedVRT(src, crs=crs, transform=transform, width=w, height=h,
                       resampling=resampling, src_nodata=0, nodata=0) as vrt:
            a = vrt.read(1).astype("float32")
    nod = a == 0
    if scale is not None:
        a = a * scale + (offset or 0)
    a[nod] = np.nan
    return a


def band(item, key, grid, resampling=Resampling.bilinear):
    asset = item.assets[key]
    rb = (asset.extra_fields.get("raster:bands") or [{}])[0]
    return read_onto_grid(asset.href, grid, resampling, rb.get("scale"), rb.get("offset"))


def mosaic(arrays):
    out = arrays[0].copy()
    for a in arrays[1:]:
        m = np.isnan(out)
        out[m] = a[m]
    return out


def load_dem(bbox, grid):
    """Copernicus GLO-30 DEM onto the grid; None if unavailable."""
    try:
        items = list(Client.open(STAC).search(collections=["cop-dem-glo-30"], bbox=bbox).items())
        arrs = []
        for it in items:
            href = it.assets["data"].href
            if href.startswith("s3://"):
                b, k = href[5:].split("/", 1)
                href = f"https://{b}.s3.amazonaws.com/{k}"
            arrs.append(read_onto_grid(href, grid, Resampling.bilinear))
        dem = mosaic(arrs)
        return dem if np.isfinite(dem).any() else None
    except Exception as e:
        print(f"  DEM unavailable ({type(e).__name__}); skipping elevation stats")
        return None


def local_mean(a, k):
    """Mean of the k x k box around each pixel (k odd), ignoring NaN and anything past the edge."""
    p, ok = k // 2, np.isfinite(a)

    def box_sum(x):
        c = np.pad(x, ((p + 1, p), (p + 1, p))).cumsum(0, dtype="float64").cumsum(1)
        return c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]
    n = box_sum(ok)
    return np.divide(box_sum(np.where(ok, a, 0)), n, out=np.full(a.shape, np.nan), where=n > 0)


def haze_patches(green, ndsi, scl, res):
    """Snow patches that show through thin cloud.

    A fixed NDSI limit fails here because ice cloud also has high NDSI. Cloud is smooth, though, and a
    snow patch is not, so each pixel is compared with the mean of the 300 m box around it.
    """
    k = max(3, int(round(300 / res)) // 2 * 2 + 1)
    with np.errstate(invalid="ignore"):
        return (np.isin(scl, SCL_CLOUD) & (ndsi > 0.20) & (green - local_mean(green, k) > 0.15)
                & (ndsi - local_mean(ndsi, k) > 0.30))


def classify(items, grid, *, rgb_bands=None):
    g = mosaic([band(i, "green", grid) for i in items])
    s = mosaic([band(i, "swir16", grid) for i in items])
    n = mosaic([band(i, "nir", grid) for i in items])
    b = mosaic([band(i, "blue", grid) for i in items])
    if rgb_bands is not None:
        rgb_bands.update(green=g, blue=b)
    scl = mosaic([read_onto_grid(i.assets["scl"].href, grid, Resampling.nearest) for i in items])
    with np.errstate(invalid="ignore", divide="ignore"):
        ndsi = (g - s) / (g + s)
    valid = np.isfinite(g) & np.isfinite(s) & np.isfinite(scl) & ~np.isin(scl, (1,))
    # Sen2Cor misses many cloud fringes; bright-in-blue but low-NDSI pixels are cloud, not ground or snow
    cloud = valid & (np.isin(scl, SCL_CLOUD) | ((b > 0.20) & (ndsi < 0.20)))
    clear = valid & ~cloud
    snow = clear & (((ndsi > 0.40) & (g > 0.10) & (n > 0.11)) | (scl == SCL_SNOW)) & (scl != SCL_WATER)
    cls = np.zeros(g.shape, "uint8")
    cls[clear] = 1
    cls[snow] = 2
    cls[cloud] = 3
    cls[cloud & haze_patches(g, ndsi, scl, abs(grid[1].a))] = 4
    return cls


def rgb(items, grid, rgb_bands=None):
    cached = rgb_bands or {}
    bands = [cached[k] if k in cached else mosaic([band(i, k, grid) for i in items])
             for k in ("red", "green", "blue")]
    img = np.dstack(bands)
    return np.clip(np.nan_to_num(img / 0.35), 0, 1)


def stats(cls, res, dem, min_elev):
    # Class 4 is left out: the bare ground beside those patches is still hidden, so counting them would
    # push the snow share of clear ground too high.
    valid = cls > 0
    clear = (cls == 1) | (cls == 2)
    snow = cls == 2
    row = {
        "valid_km2": round(valid.sum() * res * res / 1e6, 1),
        "clear_pct": round(100 * clear.sum() / max(valid.sum(), 1), 1),
        "snow_km2": round(snow.sum() * res * res / 1e6, 2),
        "snow_pct_of_clear": round(100 * snow.sum() / max(clear.sum(), 1), 1),
    }
    bands = {}
    if dem is not None:
        hi = clear & (dem >= min_elev)
        row[f"snow_pct_above_{min_elev}m"] = round(100 * (snow & hi).sum() / max(hi.sum(), 1), 1)
        for lo in range(0, 1400, 100):
            m = clear & (dem >= lo) & (dem < lo + 100)
            if m.sum() >= 200:
                bands[lo] = 100 * (snow & m).sum() / m.sum()
        line = next((lo for lo in sorted(bands) if bands[lo] >= 50), None)
        row["snowline_m"] = line if line is not None else ""
    return row, bands


def plot_map(img, cls, grid, region, date, row, out, peaks):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    crs, transform, w, h = grid
    ext = [transform.c, transform.c + w * transform.a, transform.f + h * transform.e, transform.f]
    fig, ax = plt.subplots(figsize=(10, 10 * h / w + 0.8))
    ax.imshow(img, extent=ext)
    cls = np.where(cls == 4, 2, cls)
    ov = np.ma.masked_where(~np.isin(cls, (2, 3)), cls)
    ax.imshow(ov, extent=ext, cmap=ListedColormap(["#00e5ff", "#bbbbbb"]), vmin=2, vmax=3,
              alpha=0.75, interpolation="nearest")
    if peaks:
        xs, ys = warp_xy("EPSG:4326", crs, [p[0] for p in peaks.values()], [p[1] for p in peaks.values()])
        for name, x, y in zip(peaks, xs, ys):
            ax.plot(x, y, "^", color="#d00000", ms=7, mec="white")
            ax.annotate(name, (x, y), xytext=(4, 4), textcoords="offset points", fontsize=9,
                        color="white", fontweight="bold")
    title = (f"{region['name']} · {date} · snow {row['snow_km2']} km² "
             f"({row['snow_pct_of_clear']}% of clear ground) · {row['clear_pct']}% cloud-free")
    if row.get("snowline_m") not in (None, ""):
        title += f" · snowline ≈ {row['snowline_m']} m"
    ax.set_title(title, fontsize=10)
    ax.set_xticks([]); ax.set_yticks([])
    ax.text(0.01, 0.01, "Cyan = snow · grey = cloud · Sentinel-2 L2A (Copernicus)", transform=ax.transAxes,
            fontsize=8, color="white", bbox=dict(fc="black", alpha=0.5, lw=0))
    fig.tight_layout()
    fig.savefig(out, dpi=110)
    plt.close(fig)


BASE_FIELDS = ["date", "tiles", "valid_km2", "clear_pct", "snow_km2", "snow_pct_of_clear"]


def series_fields(min_elev):
    return BASE_FIELDS + [f"snow_pct_above_{min_elev}m", "snowline_m"]


def read_series(path, min_elev):
    if not path.exists() or not path.stat().st_size:
        return {}
    rows = {}
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh, strict=True)
        if reader.fieldnames not in (BASE_FIELDS, series_fields(min_elev)):
            raise ValueError(f"{path}: incompatible columns. Check --min-elev or use a new --out.")
        for row in reader:
            if None in row or None in row.values() or not all(row[k] for k in BASE_FIELDS):
                raise ValueError(f"{path}:{reader.line_num}: incomplete or extra fields")
            date = dt.date.fromisoformat(row["date"]).isoformat()
            if date in rows or date != row["date"]:
                raise ValueError(f"{path}:{reader.line_num}: duplicate or invalid date")
            for key, value in row.items():
                if key != "date" and value and not np.isfinite(float(value)):
                    raise ValueError(f"{path}:{reader.line_num}: invalid {key}")
            rows[date] = row
    return rows


def save_series(path, rows, min_elev):
    # Replace only after the entire checkpoint has been written and closed.
    with TemporaryDirectory(dir=path.parent) as tmp:
        staging = Path(tmp) / path.name
        with staging.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=series_fields(min_elev))
            writer.writeheader()
            writer.writerows(rows[d] for d in sorted(rows))
        staging.replace(path)


def plot_series(rows, out, region, min_clear):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = [r for r in rows if float(r["clear_pct"]) >= min_clear]
    if not rows:
        return
    d = [dt.date.fromisoformat(r["date"]) for r in rows]
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(d, [float(r["snow_km2"]) for r in rows], "o-", color="#0077b6", label="Snow area (km²)")
    ax.set_ylabel("Snow area (km²)")
    if any(r.get("snowline_m") not in ("", None) for r in rows):
        pts = [(x, float(r["snowline_m"])) for x, r in zip(d, rows) if r.get("snowline_m") not in ("", None)]
        if pts:
            ax2 = ax.twinx()
            ax2.plot(*zip(*pts), "s--", color="#d00000", label="Snowline (m)")
            ax2.set_ylabel("Snowline (m)")
    ax.set_title(f"{region['name']}: snow cover on scenes ≥{min_clear}% cloud-free")
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out, dpi=110)
    plt.close(fig)


def run_region(key, region, start, end, res, max_cloud, min_clear, min_elev, outdir, maps, use_dem, window):
    out = Path(outdir) / key
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "snow_timeseries.csv"
    history = read_series(csv_path, min_elev)
    done = {d for d in history if (out / f"{d}_snow.tif").is_file()
            and (out / f"{d}_rgb.tif").is_file()}
    grid = make_grid(region["bbox"], res)
    sample = next(out.glob("????-??-??_snow.tif"), None)
    if sample:
        with rasterio.open(sample) as src:
            check_grid(src, grid, 1)
    print(f"\n{region['name']}: grid {grid[2]}x{grid[3]} px at {res} m ({grid[0]})")

    items = Client.open(STAC).search(collections=[COLL], bbox=region["bbox"], datetime=f"{start}/{end}",
                                     query={"eo:cloud_cover": {"lt": max_cloud}}).items()
    by_date = defaultdict(list)
    for it in items:
        by_date[it.datetime.date().isoformat()].append(it)
    todo = sorted(d for d in by_date if d not in done)
    repairs = {d for d in todo if d in history and (out / f"{d}_snow.tif").exists()}
    new_count = len(todo) - len(repairs)
    print(f"  Acquisition dates: {len(by_date)} | to process: {new_count} | "
          f"RGB repairs: {len(repairs)} | skipped: {len(by_date) - len(todo)}")
    dem = load_dem(region["bbox"], grid) if use_dem and new_count else None

    for d in todo:
        its = by_date[d]
        if d in repairs:
            with rasterio.open(out / f"{d}_snow.tif") as src:
                check_grid(src, grid, 1)
                source_ids = src.tags(1).get("source_items")
            if source_ids:
                # The first valid pixel wins, so restore the original mosaic order.
                available = {item.id: item for item in its}
                try:
                    its = [available[key] for key in json.loads(source_ids)]
                except KeyError as exc:
                    raise ValueError(f"{d}: missing source {exc}. Check --max-cloud.") from exc
            elif len(its) != int(history[d]["tiles"]):
                raise ValueError(f"{d}: tile count changed. Check --max-cloud before repairing RGB.")
            with TemporaryDirectory(dir=out) as tmp:
                path = Path(tmp) / f"{d}_rgb.tif"
                write_tif(path, (rgb(its, grid) * 255).astype("uint8").transpose(2, 0, 1), grid)
                path.replace(out / path.name)
            print(f"  {d}: restored RGB")
            continue
        rgb_bands = {}
        cls = classify(its, grid, rgb_bands=rgb_bands)
        row, _ = stats(cls, res, dem, min_elev)
        row = {"date": d, "tiles": len(its), **row}
        flag = "" if row["clear_pct"] >= min_clear else "  (below daily map threshold, retained for composite)"
        print(f"  {d}: {row['clear_pct']:5.1f}% clear, snow {row['snow_km2']:7.2f} km²"
              f" ({row['snow_pct_of_clear']}% of clear){flag}")
        # every date is kept: even a cloudy pass adds clear views to the latest-clear-view map
        img = rgb(its, grid, rgb_bands)
        del rgb_bands
        with TemporaryDirectory(dir=out) as tmp:
            snow_path = Path(tmp) / f"{d}_snow.tif"
            rgb_path = Path(tmp) / f"{d}_rgb.tif"
            tags = {f"class_{k}": v for k, v in CODES.items()}
            tags["source_items"] = json.dumps([item.id for item in its])
            write_tif(snow_path, cls[None], grid, nodata=0, tags=tags)
            write_tif(rgb_path, (img * 255).astype("uint8").transpose(2, 0, 1), grid)
            if maps and row["clear_pct"] >= min_clear:
                plot_map(img, cls, grid, region, d, row, out / f"{d}_map.png", region.get("peaks"))
            rgb_path.replace(out / rgb_path.name)
            snow_path.replace(out / snow_path.name)
        history[d] = row
        save_series(csv_path, history, min_elev)

    rows = [history[d] for d in sorted(history)]
    if rows:
        plot_series(rows, out / "snow_timeseries.png", region, min_clear)
        good = [r for r in rows if float(r["clear_pct"]) >= min_clear]
        if good:
            last = good[-1]
            print(f"  Latest usable scene {last['date']}: snow {last['snow_km2']} km², "
                  f"{last['snow_pct_of_clear']}% of clear ground"
                  + (f", snowline ≈ {last['snowline_m']} m" if last.get("snowline_m") not in ("", None) else ""))
    latest_clear_view(out, region, end, window)
    return rows


def write_tif(path, arr, grid, nodata=None, tags=None):
    with rasterio.open(path, "w", driver="GTiff", width=grid[2], height=grid[3], count=arr.shape[0],
                       dtype=arr.dtype, crs=grid[0], transform=grid[1], nodata=nodata, compress="deflate") as dst:
        dst.write(arr)
        if tags:
            dst.update_tags(1, **tags)


def check_grid(src, grid, count):
    if (src.crs, src.transform, src.width, src.height) != grid or src.count != count:
        raise ValueError(f"{src.name}: incompatible raster grid or band count. Use a separate --out.")


def latest_clear_view(out, region, end, window):
    """Per pixel, keep the most recent cloud-free observation within `window` days of `end`."""
    if not 1 <= window <= 255:
        raise ValueError("window must be 1–255 days")
    end_d = dt.date.fromisoformat(end)
    files = sorted(p for p in out.glob("????-??-??_snow.tif")
                   if 0 <= (end_d - dt.date.fromisoformat(p.name[:10])).days < window)
    if not files:
        print(f"  No scenes in the {window} days to {end}; no latest-clear-view map")
        return
    with rasterio.open(files[0]) as src:
        h, w = src.height, src.width
        grid = (src.crs, src.transform, w, h)
    state = np.zeros((h, w), "uint8")            # 0 not seen, 1 clear no snow, 2 snow
    age = np.full((h, w), 255, "uint8")          # days before `end`
    img = np.zeros((h, w, 3), "uint8")
    for f in files:                              # oldest first; newer clear views overwrite older ones
        d = dt.date.fromisoformat(f.name[:10])
        with rasterio.open(f) as src:
            check_grid(src, grid, 1)
            cls = src.read(1)
        cls[cls == 4] = 2
        seen = (cls == 1) | (cls == 2)
        state[seen] = cls[seen]
        age[seen] = (end_d - d).days
        rp = out / f"{d}_rgb.tif"
        if not seen.any():
            continue
        if rp.exists():
            with rasterio.open(rp) as src:
                check_grid(src, grid, 3)
                img[seen] = src.read().transpose(1, 2, 0)[seen]
        else:
            warnings.warn(f"Missing {rp}. Using grey for affected pixels. Rerun this date to repair RGB.")
            img[seen] = 128
    write_tif(out / f"latest_clear_view_{end}_rgb.tif", img.transpose(2, 0, 1), grid)
    write_tif(out / f"latest_clear_view_{end}.tif", np.stack([state, age]), grid, nodata=None,
              tags={"band1": "0 not seen, 1 clear no snow, 2 snow", "band2": f"age in days before {end} (255 = not seen)"})

    seen = state > 0
    res = abs(grid[1].a)
    snow_km2 = (state == 2).sum() * abs(grid[1].determinant) / 1e6
    print(f"  Latest clear view ({window}-day window to {end}, dates: {len(files)}): {100 * seen.mean():.0f}% of area seen, "
          f"snow {snow_km2:.1f} km², median view age {np.median(age[seen]) if seen.any() else '-'} days")

    peak_rows = []
    crs, transform = grid[0], grid[1]
    if region.get("peaks"):
        names = list(region["peaks"])
        xs, ys = warp_xy("EPSG:4326", crs, [region["peaks"][n][0] for n in names], [region["peaks"][n][1] for n in names])
        for n, x, y in zip(names, xs, ys):
            r, c = rasterio.transform.rowcol(transform, x, y)
            k = max(1, int(round(100 / res)))     # ~200 m box around the summit
            st = state[max(r - k, 0):r + k + 1, max(c - k, 0):c + k + 1]
            ag = age[max(r - k, 0):r + k + 1, max(c - k, 0):c + k + 1]
            m = st > 0
            if not m.any():
                peak_rows.append({"peak": n, "status": "not seen", "snow_pct": "", "view_age_days": ""})
                continue
            pct = 100 * (st[m] == 2).mean()
            status = "snow" if pct >= 50 else ("patchy snow" if pct >= 10 else "no snow")
            peak_rows.append({"peak": n, "status": status, "snow_pct": round(pct), "view_age_days": int(np.median(ag[m]))})
        with open(out / f"latest_clear_view_{end}_peaks.csv", "w", newline="") as fh:
            wri = csv.DictWriter(fh, fieldnames=["peak", "status", "snow_pct", "view_age_days"])
            wri.writeheader(); wri.writerows(peak_rows)
        for p in peak_rows:
            age_txt = f", view age {p['view_age_days']} d" if p["view_age_days"] != "" else ""
            print(f"    {p['peak']}: {p['status']}{age_txt}")
    plot_latest(img.astype("float32") / 255, state, age, grid, region, end, window, len(files), snow_km2, peak_rows,
                out / f"latest_clear_view_{end}.png")


def plot_latest(img, state, age, grid, region, end, window, npass, snow_km2, peak_rows, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    crs, transform, w, h = grid
    ext = [transform.c, transform.c + w * transform.a, transform.f + h * transform.e, transform.f]
    seen = state > 0
    fig, axes = plt.subplots(1, 2, figsize=(16, 8 * h / w + 1.6))
    base = img.copy(); base[~seen] = 1.0
    axes[0].imshow(base, extent=ext)
    ov = np.ma.masked_where(state != 2, state)
    axes[0].imshow(ov, extent=ext, cmap=ListedColormap(["#00e5ff"]), alpha=0.8, interpolation="nearest")
    unseen = np.ma.masked_where(seen, np.ones_like(state))
    axes[0].imshow(unseen, extent=ext, cmap=ListedColormap(["#ff9f1c"]), alpha=0.55, interpolation="nearest")
    axes[0].set_title(f"Snow (cyan) on each pixel's latest cloud-free view · orange = not seen in {window} days", fontsize=10)
    ag = np.ma.masked_where(~seen, age.astype(float))
    im = axes[1].imshow(ag, extent=ext, cmap="viridis_r", vmin=0, vmax=window - 1, interpolation="nearest")
    axes[1].set_title("Age of that view (days before " + end + ")", fontsize=10)
    fig.colorbar(im, ax=axes[1], fraction=0.035, pad=0.02, label="days old")
    if region.get("peaks"):
        names = list(region["peaks"])
        xs, ys = warp_xy("EPSG:4326", crs, [region["peaks"][n][0] for n in names], [region["peaks"][n][1] for n in names])
        lab = {p["peak"]: p for p in peak_rows}
        for ax in axes:
            for n, x, y in zip(names, xs, ys):
                ax.plot(x, y, "^", color="#d00000", ms=7, mec="white")
                p = lab.get(n, {})
                txt = n if ax is axes[1] else f"{n}: {p.get('status', '')}" + (
                    f" ({p['view_age_days']}d)" if p.get("view_age_days", "") != "" else "")
                ax.annotate(txt, (x, y), xytext=(4, 4), textcoords="offset points", fontsize=8.5,
                            color="white", fontweight="bold", bbox=dict(fc="black", alpha=0.45, lw=0, pad=1))
    for ax in axes:
        ax.set_xticks([]); ax.set_yticks([])
    fig.suptitle(f"{region['name']} · latest clear view to {end} · acquisition dates: {npass} · "
                 f"{100 * seen.mean():.0f}% of area seen · snow {snow_km2:.1f} km²", fontsize=12)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--region", default="cairngorms", help="key in regions.json, comma list, or 'all'")
    p.add_argument("--start", help="YYYY-MM-DD (default: --days ago)")
    p.add_argument("--end", default=dt.date.today().isoformat())
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--res", type=float, default=20, help="pixel size in metres (20 native; 40-100 for big areas)")
    p.add_argument("--max-cloud", type=float, default=100,
                   help="include tiles with scene cloud below this percentage (default 100)")
    p.add_argument("--min-clear", type=float, default=30, help="AOI %% cloud-free needed to map a date")
    p.add_argument("--min-elev", type=int, default=800, help="report snow %% above this height (needs DEM)")
    p.add_argument("--no-dem", action="store_true")
    p.add_argument("--no-maps", action="store_true")
    p.add_argument("--window", type=int, default=14, help="days of passes combined in the latest-clear-view map")
    p.add_argument("--out", default=str(HERE / "outputs"))
    a = p.parse_args()
    start = a.start or (dt.date.fromisoformat(a.end) - dt.timedelta(days=a.days)).isoformat()
    if not 1 <= a.window <= 255:
        p.error("--window must be 1–255 days")
    if not np.isfinite(a.res) or a.res <= 0:
        p.error("--res must be positive and finite")
    with (HERE / "regions.json").open(encoding="utf-8") as fh:
        regions = json.load(fh)
    keys = list(regions) if a.region == "all" else a.region.split(",")
    for k in keys:
        if k not in regions:
            sys.exit(f"Unknown region '{k}'. Options: {', '.join(regions)}")
        run_region(k, regions[k], start, a.end, a.res, a.max_cloud, a.min_clear, a.min_elev, a.out,
                   not a.no_maps, not a.no_dem, a.window)


if __name__ == "__main__":
    main()
