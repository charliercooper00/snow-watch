"""Opt-in live test. Run with python tests/live_cairngorms.py."""
import csv
import hashlib
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import rasterio

SCRIPT = Path(__file__).resolve().parents[1] / "snowwatch.py"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(folder):
    return {p: (digest(p), p.stat().st_mtime_ns) for p in folder.iterdir()
            if p.name.startswith("2026-") or p.name == "snow_timeseries.csv"}


class LiveCairngorms(unittest.TestCase):
    def test_skip_and_repair(self):
        with TemporaryDirectory() as root:
            folder = Path(root) / "cairngorms"
            date = "2026-10-28"
            cmd = [sys.executable, "-u", str(SCRIPT), "--region", "cairngorms",
                   "--start", date, "--end", date, "--window", "1",
                   "--res", "100", "--out", root]
            subprocess.run(cmd, check=True)
            with (folder / "snow_timeseries.csv").open(newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual([row["date"] for row in rows], [date])
            self.assertGreater(float(rows[0]["valid_km2"]), 0)
            self.assertTrue(rows[0]["snow_pct_above_800m"])
            with rasterio.open(folder / f"{date}_snow.tif") as src:
                self.assertTrue(src.tags(1)["source_items"])
                cls = src.read(1)
                self.assertTrue(np.isin(cls, [0, 1, 2, 3, 4]).all())
                self.assertTrue((cls == 2).any())
            self.verify_resume(folder, cmd, date)

    def verify_resume(self, folder, cmd, date):
        original = snapshot(folder)
        rgb = folder / f"{date}_rgb.tif"
        with rasterio.open(rgb) as src:
            self.assertEqual(src.count, 3)
            self.assertGreater(src.read().max(), 0)
        composites = {p: digest(p) for p in folder.glob("latest_clear_view_*")}
        self.assertGreaterEqual(len(composites), 4)
        subprocess.run(cmd, check=True)
        self.assertEqual(snapshot(folder), original)
        expected, _ = original.pop(rgb)
        rgb.unlink()  # Only called inside the test's temporary directory.
        subprocess.run(cmd, check=True)
        repaired = snapshot(folder)
        self.assertEqual(repaired.pop(rgb)[0], expected)
        self.assertEqual(repaired, original)
        for path, checksum in composites.items():
            self.assertEqual(digest(path), checksum, path.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
