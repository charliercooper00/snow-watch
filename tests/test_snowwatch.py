import datetime as dt
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import rasterio

import snowwatch as sw

GRID = (None, rasterio.Affine(20, 0, 0, 0, -20, 0), 8, 1)


class ScienceTests(unittest.TestCase):
    def test_utm(self):
        self.assertEqual(sw.utm_epsg(-3.6, 57), 32630)
        self.assertEqual(sw.utm_epsg(151, -34), 32756)
        self.assertEqual(sw.utm_epsg(180, 0), 32660)

    def test_mosaic_fills_only_gaps(self):
        first = np.array([1, np.nan, np.nan])
        result = sw.mosaic([first, np.array([2, 3, np.nan])])
        np.testing.assert_equal(result, [1, 3, np.nan])
        self.assertTrue(np.isnan(first[1]))

    def test_snowline_requires_200_clear_pixels_and_half_snow(self):
        dem = np.repeat([600, 700, 800], 200)
        cls = np.array([2] * 199 + [3] + [2] * 99 + [1] * 101 + [2] * 100 + [1] * 100)
        row, bands = sw.stats(cls, 20, dem, 800)
        self.assertEqual(bands, {700: 49.5, 800: 50})
        self.assertEqual(row["snowline_m"], 800)
        self.assertEqual(row["snow_pct_above_800m"], 50)
        cls[-101] = 1
        self.assertEqual(sw.stats(cls, 20, dem, 800)[0]["snowline_m"], "")

    def test_classify(self):
        # Spectral snow, water, cloud, SCL snow, fringe, ground, invalid, missing.
        scl = np.array([[4, 6, 9, 11, 4, 4, 1, np.nan]])
        bands = {
            "green": np.full_like(scl, .3),
            "swir16": np.array([[.05, .05, .05, .3, .3, .3, .05, .05]]),
            "nir": np.full_like(scl, .2),
            "blue": np.array([[.1, .1, .1, .1, .3, .1, .1, .1]]),
        }
        item = SimpleNamespace(assets={"scl": SimpleNamespace(href="local")})
        with patch.object(sw, "band", side_effect=lambda i, k, g: bands[k]), \
             patch.object(sw, "read_onto_grid", return_value=scl):
            np.testing.assert_equal(sw.classify([item], GRID), [[2, 1, 3, 2, 3, 1, 0, 0]])

    def test_local_mean_ignores_gaps_and_edges(self):
        a = np.arange(25.0).reshape(5, 5)
        a[0, 0] = np.nan
        got = sw.local_mean(a, 3)
        self.assertAlmostEqual(got[2, 2], 12)
        self.assertAlmostEqual(got[0, 0], np.mean([1, 5, 6]))
        self.assertTrue(np.isnan(sw.local_mean(np.full((3, 3), np.nan), 3)).all())

    def test_haze_patches_need_contrast_and_cloud(self):
        green, ndsi, scl = np.full((31, 31), .3), np.full((31, 31), -.1), np.full((31, 31), 9)
        green[15, 15], ndsi[15, 15] = .7, .5
        got = sw.haze_patches(green, ndsi, scl, 20)
        self.assertTrue(got[15, 15])
        self.assertEqual(got.sum(), 1)
        self.assertFalse(sw.haze_patches(green, ndsi, np.full((31, 31), 4), 20).any())
        # Smooth ice cloud has a high NDSI everywhere, so nothing stands out
        self.assertFalse(sw.haze_patches(np.full((31, 31), .7), np.full((31, 31), .6), scl, 20).any())

    def test_haze_patches_do_not_change_statistics(self):
        cls = np.array([1, 1, 2, 3, 3])
        other = np.array([1, 1, 2, 3, 4])
        self.assertEqual(sw.stats(cls, 20, None, 800), sw.stats(other, 20, None, 800))


    def test_rgb_reuses_classification_bands(self):
        bands = {key: np.full((1, 1), value) for key, value in
                 (("green", .15), ("blue", .10), ("nir", .2), ("swir16", .02), ("red", .05))}
        item = SimpleNamespace(assets={"scl": SimpleNamespace(href="local")})
        cached = {}
        with patch.object(sw, "band", side_effect=lambda i, k, g: bands[k]) as read, \
             patch.object(sw, "read_onto_grid", return_value=np.array([[4]])):
            sw.classify([item], GRID, rgb_bands=cached)
            result = sw.rgb([item], None, cached)
            self.assertCountEqual([call.args[1] for call in read.call_args_list], bands.keys())
            np.testing.assert_equal(result, sw.rgb([item], None))


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.grid = ("EPSG:32630", rasterio.Affine(-20, 0, 500000, 0, -40, 6300000), 3, 1)
        self.csv = self.out / "snow_timeseries.csv"

    def test_legacy_schema_and_atomic_save(self):
        self.csv.write_text(",".join(sw.BASE_FIELDS) + "\n2026-01-01,1,2,3,4,5\n")
        rows = sw.read_series(self.csv, 800)
        sw.save_series(self.csv, rows, 800)
        saved = self.csv.read_bytes()
        self.assertEqual(sw.read_series(self.csv, 800)["2026-01-01"]["snowline_m"], "")
        with self.assertRaises(ValueError):
            sw.read_series(self.csv, 900)
        rows["2026-01-01"]["unexpected"] = 0
        with self.assertRaises(ValueError):
            sw.save_series(self.csv, rows, 800)
        self.assertEqual(self.csv.read_bytes(), saved)

    @patch.object(sw, "plot_latest")
    def test_newer_clear_pixels_and_missing_rgb(self, plot):
        sw.write_tif(self.out / "2026-01-01_snow.tif", np.array([[[2, 2, 3]]], "uint8"), self.grid)
        sw.write_tif(self.out / "2026-01-01_rgb.tif", np.full((3, 1, 3), 42, "uint8"), self.grid)
        sw.write_tif(self.out / "2026-01-02_snow.tif", np.array([[[1, 3, 0]]], "uint8"), self.grid)
        with self.assertWarnsRegex(UserWarning, "Missing"):
            sw.latest_clear_view(self.out, {}, "2026-01-02", 2)
        self.assertAlmostEqual(plot.call_args.args[8], .0008)
        with rasterio.open(self.out / "latest_clear_view_2026-01-02.tif") as src:
            np.testing.assert_equal(src.read(), [[[1, 2, 0]], [[0, 1, 255]]])
        with rasterio.open(self.out / "latest_clear_view_2026-01-02_rgb.tif") as src:
            np.testing.assert_equal(src.read(1), [[128, 42, 0]])
        sw.write_tif(self.out / "2026-01-02_rgb.tif", np.zeros((3, 1, 2), "uint8"), (*self.grid[:2], 2, 1))
        with self.assertRaisesRegex(ValueError, "incompatible raster"):
            sw.latest_clear_view(self.out, {}, "2026-01-02", 2)

    @patch.object(sw, "plot_series")
    @patch.object(sw, "plot_latest")
    @patch.object(sw.Client, "open")
    def test_resume_after_failed_rgb_and_repair(self, client, *_):
        date = "2026-01-01"
        items = client.return_value.search.return_value.items
        scenes = [SimpleNamespace(id=key, datetime=dt.datetime.fromisoformat(date))
                  for key in ("scene-2", "scene-1")]
        items.return_value = scenes
        args = ("test", {"name": "test", "bbox": [-3, 57, -2.9999, 57.0001]},
                date, date, 20, 100, 30, 800, self.out, False, False, 14)
        folder = self.out / "test"
        csv = folder / self.csv.name
        with patch.object(sw, "classify", return_value=np.ones((1, 1), "uint8")) as classify, \
             patch.object(sw, "rgb", return_value=np.ones((1, 1, 3))) as rgb:
            classify.side_effect = IOError
            with self.assertRaises(IOError):
                sw.run_region(*args)
            self.assertFalse(csv.exists())
            classify.side_effect = None
            rgb.side_effect = IOError
            with self.assertRaises(IOError):
                sw.run_region(*args)
            self.assertFalse(csv.exists())
            rgb.side_effect = None
            sw.run_region(*args)
            saved = csv.read_bytes()
            (folder / f"{date}_rgb.tif").unlink()
            items.return_value = scenes[:1]
            with self.assertRaisesRegex(ValueError, "missing source"):
                sw.run_region(*args)
            items.return_value = scenes[::-1]
            sw.run_region(*args)
            self.assertEqual(rgb.call_args.args[0], scenes)
            sw.run_region(*args)
            self.assertEqual(classify.call_count, 3)
            self.assertEqual(rgb.call_count, 3)
            self.assertEqual(csv.read_bytes(), saved)
