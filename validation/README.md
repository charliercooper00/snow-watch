# Checking SnowWatch against snow observations

Does a pixel that SnowWatch maps as snow really have snow on it? There are two checks:

1. **Weather stations:** daily snow depths from 17 UK and 34 Norwegian stations.
2. **Scottish hills in summer:** late-lying snow patches traced by hand from aerial photos.

Neither one measures winter accuracy on Scottish hills.

# 1. Weather stations

![Share of clear views mapped as snow, by measured depth](detection_by_depth.png)

| Measured depth | UK: mapped as snow | 95% interval | Norway: mapped as snow | 95% interval |
| --- | --- | --- | --- | --- |
| 0 cm | 1 of 257 (0.4%) | 0–1% | 42 of 335 (12.5%) | 8–18% |
| 1–4 cm | 30 of 62 (48%) | 31–74% | 80 of 125 (64%) | 53–76% |
| 5–14 cm | 17 of 20 (85%) | 71–96% | 40 of 44 (91%) | 83–98% |
| 15 cm or more | 1 of 1 | too few | 261 of 272 (96%) | 93–98% |

### What this shows

- **Snow 5 cm deep or more is usually found.** SnowWatch mapped 18 of 21 clear UK views and 301 of 316 in Norway.
- **Thin snow is often missed.** Under 5 cm, it found about half of the UK cases and two thirds of the Norwegian ones.
- **False snow is rare at the UK stations.** The single case, Stornoway on 15 January 2024, shows snow in the satellite image, and the station recorded 7 cm the next day.
- **Dark, shaded snow is a weak spot in the rules.** Of the 18 misses at 5 cm or more, 9 had NDSI above 0.40 in every pixel of the box. They were rejected because near-infrared reflectance was at or below 0.11, or because Sen2Cor had labelled the snow as water. Most were low-sun winter scenes ([contact sheet](disagreements_snow_missed.png)).

The 42 Norwegian "false alarms" are mostly not map errors. The true-colour image for each one was checked by eye ([contact sheet](disagreements_no_snow_measured.png)). In 40, snow is visible at or right beside the station. The gauge can read zero while the ground around it is still patchy, or before snow that falls later that day. The two exceptions are Bøverdal on 20 October 2023, where shaded water was mapped as snow, and Ljosland on 19 December 2023, where cloud hides the ground. That is a visual judgement, so the table keeps all 42 as disagreements.

### What it does not show

- **It is not an accuracy figure for the Scottish mountains.** The UK stations are all below 250 m, mostly at airfields. None is in the Cairngorms. The Norwegian stations (504–1,413 m) add deeper snow, colder winters and low sun, but they are not Scottish hills.
- **It says little about steep ground or forest.** Weather stations stand on open, fairly level sites. Corries, crags and conifers are likely to be harder.
- **It does not test the snow area or snowline figures**, only yes or no at a point.
- **It covers cloud-free views only.** It does not measure how often the cloud mask hides good views or lets cloud through.
- **There were few UK snow days with clear sky**, so the UK intervals are wide.

### Method

1. Take daily snow depth from [GHCN-Daily](https://www.ncei.noaa.gov/products/land-based-station/global-historical-climatology-network-daily) and drop readings that failed its quality checks. The UK stations are those with recent snow depths in the archive, with duplicates of the same site removed. The Norwegian ones are all those at 500 m or higher with depths up to 2025 or later.
2. Find Sentinel-2 passes on the same date, October to June. The UK period is January 2018 to December 2026, though the Collection 1 archive is thin before 2019 and in 2022. Norway covers October 2023 to June 2026.
3. Read every pass with 1–4 cm of snow, and every UK pass with more. Sample up to 60 snow-free passes per UK station, and up to 30 snow-free and 30 deeper-snow passes per Norwegian station. The random seed is fixed. That gave 3,532 station-days.
4. Run `classify()` from `snowwatch.py`, unchanged, on 20 m pixels around the station.
5. Look at the 3 × 3 pixel box (60 m) on the station. Use the pass if at least 5 of the 9 pixels are cloud-free, and call it snow if at least half of those are snow.

**Why report each depth separately?** One overall accuracy figure would depend on how many snow-free days were sampled. Most UK days have no snow, so a map that never showed snow would still score well.

**Why these intervals?** Days at one station resemble each other, so treating them as independent would make the result look too certain. The bootstrap resamples whole stations instead.

**Does the box size matter?** Not much. `results.csv` repeats the scores for a single 20 m pixel and a 220 m box, and the pattern is the same.

The thresholds were not changed after seeing these results. Tuning them on this data would mean it could no longer be used as an independent check.

Two sources of mismatch remain. Depths are normally read in the morning and Sentinel-2 passes around 11:00 to 11:30 UTC, so snow can fall or melt in between. Some archive coordinates are rounded. UK ones were replaced with more precise positions where available, but a few boxes sit partly on cleared runways.

# 2. Scottish hills in summer

The [SPUN dataset](https://doi.org/10.5281/zenodo.20055817) (Leam Howe, CC BY 4.0) has snow cover labels for 1 km squares of the Highlands. The hand-labelled squares were traced from 25 cm aerial photos taken within a day of a Sentinel-2 pass. SnowWatch could be run on 470 of the 849 hand-labelled squares, from five dates between June and September. The rest had no matching Collection 1 scene.

![Four example squares: image, label and SnowWatch map](hill_examples.png)

| 20 m pixels the labels call cloud-free | Count |
| --- | --- |
| All | 833,798 |
| Hidden by SnowWatch's cloud mask | 638,014 (77%) |
| Mostly snow (over 50% cover) | 656 |
| Mostly snow, but hidden by SnowWatch's cloud mask | 621 (95%) |
| Mostly snow and compared | 35, of which 27 mapped as snow |
| Snow-free and compared | 195,640, of which 19 mapped as snow |

### What this shows

- **The cloud mask is the main limit for summer snow patches.** It hid 621 of the 656 mostly-snow pixels. Many of these scenes have haze or thin cloud, and the patches can still be seen through it. In the 14 squares with the most hidden snow, Sen2Cor's scene classes masked 556 of the 559 hidden pixels, and SnowWatch's extra cloud-fringe test masked the other 3.
- **False snow was very rare on bare summer hills.** All 19 false pixels touched a labelled patch, so they are edge effects. No rock, water or cloud edge was mapped as snow away from a patch.
- **Where SnowWatch did have a clear view, it found 27 of 35 mostly-snow pixels.** That is too few to give a reliable percentage. They come from 6 squares, and all but 3 are from 21 June 2021.

### What it does not show

- Nothing about winter, when snow is widespread, the sun is low and shadows are long.
- Hidden does not mean wrong. Some of the masked pixels really are hazy, and a cautious mask avoids false snow. The dates were also chosen to match flights, not for clear skies.
- The dataset also has 1,606 squares labelled by a model, including spring scenes. They were left out because they are not observations.

### Method

1. Take each hand-labelled square and find the Sentinel-2 scene with the same date and tile.
2. Run `classify()`, unchanged, on the square's own 20 m grid. A comparison of near-infrared images on 12 squares showed that labels and scenes line up to about 10 m.
3. Average each 2 × 2 block of 10 m labels. Leave out blocks with any labelled cloud.
4. Compare pixel by pixel wherever SnowWatch also had a clear view.

# Files

| File | What it is |
| --- | --- |
| `stations.csv` | Stations and the coordinates used |
| `collect_stations.py` | Finds the matching passes and classifies them (about 8 minutes, needs internet) |
| `station_matchups.csv` | One row per station-day: depth, scene IDs and pixel counts |
| `score_stations.py` | Turns the matches into `results.csv` and the chart (offline, seconds) |
| `collect_hills.py` | Compares the hill labels with SnowWatch (about 1 minute, needs internet and the downloaded labels) |
| `hill_squares.csv` | One row per 1 km square: dates, scene IDs and pixel counts |
| `score_hills.py` | Totals from `hill_squares.csv`, and the example figure |
| `plot_disagreements.py` | Draws the contact sheets of images behind the disagreements (needs internet) |

```bash
python validation/collect_stations.py   # optional: rebuilds station_matchups.csv
python validation/score_stations.py
python validation/score_hills.py
```

The notes at the top of `collect_hills.py` say how to download the labels.

# Next steps

- Test a gentler cloud mask and a fix for shaded snow, then check both on dates that were not used here.
- Find winter observations from the Scottish hills. Dated photos from known viewpoints would be a start.

Station data: NOAA GHCN-Daily. Hill labels: Howe, SPUN dataset, CC BY 4.0, summarised to pixel counts and redrawn at 20 m. Satellite data: modified Copernicus Sentinel data (2018–2026), processed by ESA.
