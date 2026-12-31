import unittest
from concurrent.futures import Future
from dataclasses import fields, replace
from unittest.mock import Mock

import numpy as np

from dockveil.glass_capture import GlassLayout
from dockveil.icon_matte import extract_icons
from dockveil.taskbar_veil import TaskbarGlassVeil, _GlassSource, _box_blur
from dockveil.win32_api import Box


class IconTests(unittest.TestCase):
    @staticmethod
    def extract(raw, vertical=False, inset=None):
        return extract_icons(raw, vertical, inset or (0, 0, raw.shape[1], raw.shape[0]))

    def test_reject_blank_startup_frames_including_xaml_noise(self):
        for color in [0, 37, 218, 255]:
            raw = np.full((48, 160, 4), color, dtype=np.uint8)
            self.assertIsNone(self.extract(raw))
        raw = np.random.default_rng(4).integers(215, 221, size=(48, 160, 4), dtype=np.uint8)
        self.assertIsNone(self.extract(raw))

    def test_recover_coverage_of_dark_and_light_glyphs_without_blurring(self):
        ramp = np.linspace(0, 1, 33)
        for slab, ink in [(218, 0), (218, 23), (32, 255), (32, 235)]:
            raw = np.full((48, 160, 4), slab, np.uint8)
            raw[8:20, 10:43, :3] = np.rint(slab + (ink - slab) * ramp[:, None])
            m = self.extract(raw)
            self.assertLess(abs(m.alpha[10, 10:43] - ramp).mean(), .08)
            self.assertTrue(np.all(np.diff(m.alpha[10, 10:43]) >= 0))
            self.assertEqual(m.alpha[7, 42], 0)
            self.assertGreater(m.alpha[10, 42], .97)

    def test_opaque_logo_color_and_soft_color_edge(self):
        raw = np.full((48, 160, 4), 218, np.uint8)
        raw[10:30, 20:40, :3] = (240, 112, 4)
        raw[10:30, 19, :3] = (229, 165, 111)
        m = self.extract(raw)
        self.assertAlmostEqual(m.alpha[17, 19], .5, delta=.03)
        self.assertAlmostEqual(m.alpha[17, 20], 1., delta=.01)
        np.testing.assert_allclose(m.premul[:, 17, 20], [240, 112, 4], atol=1)
        np.testing.assert_allclose(m.premul[:, 17, 19], [120, 56, 2], atol=2)

    def test_ignore_end_cushions_and_black_clip_pixels(self):
        raw = np.full((300, 65, 4), 218, np.uint8)
        raw[:10] = raw[-10:] = raw[10:16, :2] = 0
        raw[100:120, 20:40, :3] = 0
        m = self.extract(raw, True, (0, 10, 65, 280))
        self.assertFalse(m.alpha[:16].any() or m.alpha[-10:].any())
        self.assertEqual(m.alpha[110, 30], 1)

    def test_logo_interior_and_dark_theme_hover_are_preserved(self):
        raw = np.full((48, 160, 4), 32, np.uint8)
        raw[4:44, 10:60, :3] = 52
        raw[12:32, 20:40, :3] = (240, 90, 45)
        raw[12:32, 40:50, :3] = (30, 140, 220)
        raw[12:32, 39:41, :3] = (215, 227, 220)
        matte = self.extract(raw)
        self.assertGreater(matte.alpha[10, 17], .70)
        self.assertGreater(matte.alpha[20, 40], .98)
        self.assertEqual(matte.alpha[10, 8], 0)



class FrameTests(unittest.TestCase):
    def setUp(self):
        self.layout = GlassLayout(
            1, 2, Box(0, 672, 1280, 720), Box(0, 0, 1280, 720),
            Box(240, 675, 1040, 716), (249, -1, 782, 48), "bottom", 18, True, 1.05, .1)
        self.source = _GlassSource()
        self.source.surfaces.read = Mock(return_value=True)
        self.raw = self.source.surfaces.taskbar.pixels = np.full((48, 1280, 4), 218, np.uint8)
        self.raw[13:30, 322:364, :3] = (230, 130, 0)
        bg = self.layout.background
        self.source.surfaces.desktop.pixels = np.random.default_rng(8).integers(
            0, 255, (bg.height, bg.width, 4), dtype=np.uint8)
        self.veil = TaskbarGlassVeil()
        self.plane = self.veil._overlay = Mock()
        self.plane.visible = False
        self.plane.hide.side_effect = lambda: setattr(self.plane, "visible", False)
        self.plane.present.side_effect = lambda *args: setattr(self.plane, "visible", True)
        self.veil._source = self.source
        self.veil._worker = Mock()
        self.job = Future()
        self.veil._worker.submit.side_effect = self.submit

    def submit(self, *args):
        self.job = Future()
        return self.job

    def tick(self, now, x=441, layout=None):
        self.veil._update_liquid_glass_live(layout or self.layout, 255, None, False, (x, 704), now)

    def test_full_resolution_glass_and_live_cursor_without_waiting_for_capture(self):
        self.tick(1.)
        self.job.set_result(self.source.read(self.layout, True, True))
        self.tick(1.011)
        self.assertTrue(self.veil.has_live_liquid_icons)
        before = self.plane.upload_dib.call_args.args[2].copy()
        self.assertEqual(before.shape, (61, 820, 4))
        # The worker is still busy. A single move must be presented on this tick.
        self.tick(1.016, x=768)
        after = self.plane.upload_dib.call_args.args[2]
        self.assertEqual(self.plane.upload_dib.call_count, 2)
        self.assertFalse(np.array_equal(before, after))
        np.testing.assert_array_equal(before[..., 3], after[..., 3])
        self.tick(1.12, x=768)
        self.assertEqual(self.plane.upload_dib.call_count, 2)
        self.assertEqual(self.veil._worker.submit.call_count, 2)
        self.tick(1.13, x=180)
        self.assertEqual(self.plane.upload_dib.call_count, 3)

    def test_failed_resize_and_late_frame_never_reuse_old_icons(self):
        self.tick(1.)
        self.job.set_result(self.source.read(self.layout, True, True))
        self.tick(1.011)
        self.assertTrue(self.veil.has_live_liquid_icons)
        late = self.job
        resized = replace(self.layout, capsule=Box(280, 675, 1000, 716))
        self.tick(1.022, layout=resized)
        self.assertFalse(self.veil.has_live_liquid_icons)
        late.set_result(self.source.read(self.layout, True, True))
        self.tick(1.033, layout=resized)
        self.assertIsNone(self.veil._frame)
        self.assertFalse(self.plane.visible)
        for t in (1.045, 1.16):
            self.job.set_result(None)
            self.tick(t, layout=resized)
        self.assertTrue(self.veil.native_fallback)

    def test_reveal_demands_new_capture_and_foreground_refresh(self):
        self.tick(1.)
        self.job.set_result(self.source.read(self.layout, True, True))
        self.tick(1.010)
        self.veil.hide()
        self.job.set_result(self.source.read(self.layout, True, True))
        self.tick(1.012)
        self.assertFalse(self.veil.has_live_liquid_icons)
        self.job.set_result(self.source.read(self.layout, True, True))
        self.tick(1.023, x=820)
        self.assertTrue(self.veil.has_live_liquid_icons)
        self.assertTrue(self.veil._worker.submit.call_args.args[2])

    def test_changed_strip_is_identical_to_full_matting_in_both_orientations(self):
        for vertical in (True, False):
            raw = self.raw.copy()
            if vertical:
                raw = raw.transpose(1, 0, 2).copy()
            h, w = raw.shape[:2]
            bounds = (0, 0, w, h)
            m = extract_icons(raw, vertical, bounds)
            for start in (0, 221, 345, 1250):
                before = raw.copy()
                line = raw if vertical else raw.transpose(1, 0, 2)
                line[start:start+48, 3:45, :3] = 237
                line[start+8:start+21, 10:29, :3] = (5, 105, 200)
                full = extract_icons(raw, vertical, bounds)
                partial = extract_icons(raw, vertical, bounds, m, before)
                for f in fields(full):
                    np.testing.assert_array_equal(getattr(full, f.name), getattr(partial, f.name))
                m = partial

    def test_frost_matches_two_pass_reference_including_edges(self):
        a = np.random.default_rng(1).uniform(0, 255, (3, 36, 151)).astype(np.float32)
        for radius in (1, 2, 5, 6, 12):
            expected = a.astype(np.float64)
            for _ in range(2):
                for axis in (-1, -2):
                    pad = [(0, 0)] * 3
                    pad[axis] = (radius, radius)
                    expected = np.lib.stride_tricks.sliding_window_view(
                        np.pad(expected, pad, mode="edge"), radius*2+1, axis=axis
                    ).mean(axis=-1)
            np.testing.assert_allclose(_box_blur(a, radius, 2), expected, atol=.002)
