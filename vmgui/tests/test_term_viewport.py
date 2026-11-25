import unittest

from vmgui.term.viewport import Viewport, grid_size


class TestViewport(unittest.TestCase):
    def test_following_stays_at_bottom(self):
        v = Viewport(total=100)
        self.assertTrue(v.following)
        v2 = v.on_frame(120, 80)
        self.assertEqual(v2.offset, 0)
        self.assertTrue(v2.following)
        self.assertEqual(v2.top_absolute(), 120)

    def test_anchor_keeps_top_absolute_line(self):
        v = Viewport(total=100).scroll(10, 50)
        self.assertEqual(v.offset, 10)
        self.assertFalse(v.following)
        self.assertEqual(v.top_absolute(), 90)
        v2 = v.on_frame(110, 60)
        self.assertEqual(v2.top_absolute(), 90)
        self.assertEqual(v2.offset, 20)

    def test_evicted_rows_clamp_to_oldest(self):
        v = Viewport(total=100).scroll(40, 50)
        self.assertEqual(v.top_absolute(), 60)
        v2 = v.on_frame(110, 5)
        self.assertEqual(v2.offset, 5)
        self.assertEqual(v2.top_absolute(), 105)
        self.assertFalse(v2.following)

    def test_scroll_to_bottom_restores_following(self):
        v = Viewport(total=100).scroll(10, 50)
        self.assertFalse(v.following)
        v2 = v.scroll(-10, 50)
        self.assertEqual(v2.offset, 0)
        self.assertTrue(v2.following)
        self.assertTrue(v.to_bottom().following)

    def test_visible_abs(self):
        v = Viewport(total=100).scroll(3, 50)
        self.assertEqual(v.visible_abs(4), (97, 98, 99, 100))

    def test_grid_size_floor_and_minimum(self):
        self.assertEqual(grid_size(800, 480, 8.0, 16.0), (100, 30))
        self.assertEqual(grid_size(10, 10, 8.0, 16.0), (20, 5))
        self.assertEqual(grid_size(0, 0, 0, 0), (20, 5))


if __name__ == "__main__":
    unittest.main()
