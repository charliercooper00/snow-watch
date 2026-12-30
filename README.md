# SnowWatch

Snow cover maps and time series for UK mountains from Sentinel-2, starting with the Cairngorms.

It searches the free Element 84 Earth Search STAC catalogue for Sentinel-2 Collection 1 L2A scenes (surface reflectance, 10–20 m, a pass roughly every 2–3 days at 57°N), reads only the pixels inside your region straight from the cloud-optimised GeoTIFFs on AWS, and classifies each clear pixel as snow or not. No account, API key or bulk download is needed.

![Cairngorms snow cover and observation age on 2 November 2026](examples/latest_clear_view_2026-11-02.png)

## Setup

Tested on macOS with Python 3.14.4, Rasterio 1.5.2 and GDAL 3.12.2. The direct dependencies are pinned in `requirements.txt`.

```bash
python -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

> **Quick check**
>
> Run `python -c "import rasterio as r; print(r.__version__, r.__gdal_version__)"` to check Rasterio and GDAL. The tested wheel includes GDAL. Source builds need compatible GDAL development headers and `gdal-config` on PATH.
>
> For GDAL certificate errors, try `export GDAL_HTTP_CAINFO="$(python -m certifi)"`. On managed networks, use your organisation’s trusted CA bundle if required.

The command above runs offline. To exercise Earth Search, Sentinel-2 imagery on AWS and the Copernicus DEM, run the optional live test. It can take several minutes.

```bash
python tests/live_cairngorms.py
```

The test uses the full Cairngorms bounding box on 28 October 2026 at 100 m. It runs the CLI three times in a temporary directory. It checks that the second run leaves dated files and the CSV untouched, then deletes the test RGB and verifies that recovery reproduces the original file and composite checksums. It leaves existing outputs alone.

## Run

```bash
# last 30 days, Cairngorms, native 20 m
python snowwatch.py --region cairngorms

# a whole winter, every region, coarser pixels for speed
python snowwatch.py --region all --start 2026-11-01 --end 2027-04-30 --res 40
```

A date is complete once both dated rasters have been written and the CSV has been replaced successfully. A rerun skips complete dates and repairs missing RGB files for dates returned by the search. Each run still queries the catalogue and rebuilds summary products from local rasters. Keep the dated rasters locally so later windows can be rebuilt.

New snow rasters store the ordered STAC item IDs in the band tag `source_items`. Repairs use this order and stop if a source is missing. For older rasters only the tile count can be checked. Use the original cloud filter when resuming. A failed scene read exits with an error and leaves completed dates available for the next run.

Use a separate `--out` directory when changing resolution, region boundaries or `--min-elev`. The bundled example used 40 m pixels. To resume the original Cairngorms outputs, pass `--res 40`. The CSV accepts the older six-column header and adds two elevation columns on the next save. Missing elevation data leaves blank cells. Unexpected headers and duplicate dates stop the run before rewriting the CSV.

Example daily cron job

```
0 7 * * * cd ~/snowwatch && .venv/bin/python snowwatch.py --region all --days 10
```

Useful options: `--window` (days combined in the latest-clear-view map, default 14, range 1–255), `--res` (pixel size in metres), `--max-cloud` (include tiles with cloud cover below this percentage, default 100), `--min-clear` (share of the region that must be cloud-free to map a date, default 30%), `--min-elev` (report snow above this height, default 800 m), `--no-dem`, `--no-maps`.

## The latest-clear-view map (use this one)

Single passes are often mostly cloudy, but each sees a different part of the hills. After processing, SnowWatch combines every pass from the last `--window` days (default 14): each pixel keeps its most recent cloud-free observation, along with how many days old that view is. Cloudy passes are kept for this, because even 10% clear sky can catch a summit. The example above combines eight passes over the 14 days ending 2 November 2026. It saw 76% of the region, with a median observation age of three days.

It writes `latest_clear_view_<date>.png` (snow map plus a map of view age), a two-band GeoTIFF (state, age in days), and `latest_clear_view_<date>_peaks.csv`, which gives each listed summit as snow / patchy snow / no snow / not seen, and the age of the view. Orange means no clear view in the window (state 0, age 255). The composite background is saved as `latest_clear_view_<date>_rgb.tif`. If a dated RGB file is missing, SnowWatch warns and uses grey for affected pixels so older imagery cannot be mistaken for the latest observation. Include the missing date in the next search to restore it.

## Outputs (`outputs/<region>/`)

| File | What it is |
| --- | --- |
| `YYYY-MM-DD_map.png` | True-colour image with snow in cyan, cloud in grey, peaks labelled |
| `YYYY-MM-DD_snow.tif` | GeoTIFF classification: 0 no data, 1 clear/no snow, 2 snow, 3 cloud, 4 snow patch seen through haze (saved for every pass) |
| `YYYY-MM-DD_rgb.tif` | True-colour image used as the background of the latest-clear-view map |
| `snow_timeseries.csv` | Per date: % cloud-free, snow km², snow % of clear ground (+ snow % above `--min-elev` and snowline with the DEM) |
| `snow_timeseries.png` | Snow area (and snowline) through time, for usable dates only |

## Method

- NDSI = (green − SWIR1.6) / (green + SWIR1.6), using B03 and B11 with the L2A scale/offset from the STAC metadata.
- Snow = cloud-free and ((NDSI > 0.40, green > 0.10, NIR > 0.11) or Sen2Cor scene class "snow"), never "water".
- Cloud = Sen2Cor scene classes 8, 9, 10 (medium cloud, high cloud, thin cirrus), plus an extra test for the cloud fringes Sen2Cor misses (blue > 0.20 and NDSI < 0.20). Without it, those fringes would wrongly count as clear, snow-free ground.
- Snow through haze = a masked pixel with NDSI > 0.20 that beats the average of the 300 m around it by 0.15 in green reflectance and 0.30 in NDSI. It is drawn as snow on the maps but left out of the snow area, percentages and snowline.
- All tiles from the same day are mosaicked onto one UTM grid; the zone is chosen from the region's centre.
- Elevation (optional): Copernicus GLO-30 DEM from the public AWS bucket. The snowline is the lowest 100 m band with at least 200 clear pixels where at least 50% of cloud-free ground is snow.

## Accuracy check

The maps were compared with snow depths measured at 17 UK and 34 Norwegian weather stations on the same day as a clear Sentinel-2 view.

| Measured depth | UK: mapped as snow | Norway: mapped as snow |
| --- | --- | --- |
| 0 cm | 1 of 257 (0.4%) | 42 of 335 (12.5%) |
| 1–4 cm | 30 of 62 (48%) | 80 of 125 (64%) |
| 5 cm or more | 18 of 21 (86%) | 301 of 316 (95%) |

Snow at least 5 cm deep is usually found, and thin snow is often missed. Most of the Norwegian disagreements at 0 cm show snow around the station in the satellite image.

A second check used summer snow patches on Scottish hills, traced by hand from aerial photos by the [SPUN project](https://doi.org/10.5281/zenodo.20055817). False snow was very rare: 19 of 195,640 snow-free pixels, all at the edge of real patches. But the cloud mask hid 621 of the 656 mostly-snow pixels, many of them visible through thin cloud. A rule added since then recovers 28% of the hidden snow on two test dates, with 2 false pixels.

Neither check gives a winter accuracy figure for the Scottish mountains: the UK stations are all below 250 m, and the hill labels are from June to September. [validation/](validation/README.md) has the method, uncertainty and limits.

## Adding regions and scaling up

Add an entry to `regions.json` with a `name`, a `bbox` of `[west, south, east, north]` in degrees, and optional `peaks`. Lochaber, the Lake District and Eryri are already there.

For whole-UK coverage, run many mountain regions rather than one giant box. Snow outside the uplands is rare, and each region stays in its own UTM zone (the UK spans zones 29–31). Use `--res 60` to `100` for big areas; reads scale with pixel count.

## Known limitations

- **Cloud is the big one.** Scottish winters may give only a few usable scenes a month. For daily coverage, MODIS/VIIRS snow products (500 m) are the natural gap-filler; Sentinel-1 radar can see wet snow through cloud. Both are good next steps.
- **Forest hides snow.** Snow under conifers is under-detected. An NDVI-adjusted threshold or a forest mask would help.
- **Low winter sun.** At 57°N in December, north-facing slopes and corries sit in deep shadow, and Sen2Cor sometimes flags them as cloud shadow or misclassifies them. Treat those areas with caution. In the [accuracy check](validation/README.md), half of the misses at 5 cm or more were dark snow rejected by the near-infrared rule or labelled as water.
- **Thin or patchy snow** smaller than a pixel may be missed; Sen2Cor's cloud mask also occasionally confuses bright snow with cloud and the reverse. In summer it hides many snow patches under thin cloud, and the haze rule recovers only some of them.

## Repo structure

- `snowwatch.py` contains the CLI, raster processing and plotting code.
- `regions.json` defines bounding boxes and summit coordinates.
- `tests/` covers classification, statistics, compositing and interrupted runs.
- `validation/` compares the maps with measured snow depths and hand-labelled snow patches.
- `examples/` holds one sample PNG. Git ignores generated `outputs/`, GeoTIFFs and macOS metadata.

## Licence

No software licence has been specified for this repository.

The example contains modified Copernicus Sentinel data (2026), processed by ESA. Copernicus DEM © DLR/Airbus, provided under COPERNICUS by the European Union and ESA.
