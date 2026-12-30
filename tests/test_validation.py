import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))
import collect_stations as collect
import score_stations as score


class ValidationTests(unittest.TestCase):
    def test_counts_are_centred_on_the_station(self):
        cls = np.ones((11, 11), "uint8")
        cls[5, 5], cls[0, 0], cls[4, 4] = 2, 3, 3
        got = collect.counts(cls)
        self.assertEqual((got["clear_1"], got["snow_1"]), (1, 1))
        self.assertEqual((got["clear_3"], got["snow_3"], got["cloud_3"]), (8, 1, 1))
        self.assertEqual((got["clear_11"], got["cloud_11"]), (119, 2))

    def test_grid_centre_pixel_holds_the_station(self):
        crs, transform, w, h = collect.station_grid(57.2, -2.2)
        (x,), (y,) = collect.warp_xy("EPSG:4326", crs, [-2.2], [57.2])
        col, row = ~transform * (x, y)
        self.assertEqual((int(row), int(col)), (5, 5))

    def test_answer_needs_most_of_the_box_clear(self):
        self.assertIsNone(score.mapped_snow({"clear_3": "4", "snow_3": "4"}, 3))
        self.assertTrue(score.mapped_snow({"clear_3": "6", "snow_3": "3"}, 3))
        self.assertFalse(score.mapped_snow({"clear_3": "9", "snow_3": "4"}, 3))

    def test_depths_fall_in_one_class(self):
        for mm in (0, 1, 10, 49, 50, 149, 150, 900):
            self.assertEqual(sum(lo <= mm <= hi for _, lo, hi in score.DEPTHS), 1)


if __name__ == "__main__":
    unittest.main()
