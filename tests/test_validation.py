import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))
import collect_hills as hills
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

    def test_grid_square_corners(self):
        self.assertEqual(hills.square_corner("NN1671"), (216000, 771000))      # Ben Nevis
        self.assertEqual(hills.square_corner("NJ0103"), (301000, 803000))
        self.assertEqual(hills.square_corner("SV0000"), (0, 0))

    def test_hill_comparison(self):
        label = np.zeros((100, 100), "uint8")
        label[0:2, 0:2] = 100       # one full snow pixel, top left
        label[10:12, 10:12] = 100   # another, which the map hides under cloud
        label[50, 50] = 200         # one cloudy 10 m pixel removes its whole 20 m pixel
        cls = np.ones((50, 50), "uint8")
        cls[0, 0:2] = 2             # finds the first and spills into its neighbour
        cls[40, 40] = 2             # false snow far from any label
        cls[5, 5] = 3
        got = hills.compare(hills.to_20m(label), cls)
        self.assertEqual(got["labelled_px"], 2499)
        self.assertEqual((got["n_75_100"], got["snow_75_100"]), (1, 1))
        self.assertEqual((got["snow_0"], got["snow_far_px"]), (2, 1))
        self.assertEqual(got["label_snow_masked_px"], 1)


if __name__ == "__main__":
    unittest.main()
