r"""Run with .venv\Scripts\python.exe -m unittest discover -s tests on Windows."""
import unittest
from unittest.mock import Mock, patch

from dockveil import engine
from dockveil.config import DockVeilConfig
from dockveil.engine import TaskbarEngine
from dockveil.taskbar_preview import TaskbarPreview, preview_offset
from dockveil.win32_api import Box, MonitorData


MON = Box(0, 0, 2560, 1600)
BAR = Box(2488, 0, 2560, 1600)
BRIDGE = Box(2487, 233, 2559, 1367)


class MotionTests(unittest.TestCase):
    def test_spring_does_not_finish_in_one_slow_frame(self):
        samples = [engine.apply_easing(i / 20, "spring") for i in range(21)]
        self.assertEqual((samples[0], samples[-1]), (0.0, 1.0))
        self.assertEqual(sorted(samples), samples)
        self.assertLess(samples[6], 0.95)
        self.assertGreater(samples[10], 0.80)

    def test_icon_dimming_uses_elapsed_time(self):
        from dockveil.engine import _smooth_opacity
        def animate(hz):
            level = 1.0
            for _ in range(hz // 10):
                level = _smooth_opacity(level, 0.58, 1 / hz)
            return level
        self.assertAlmostEqual(animate(60), animate(240), places=5)
        self.assertGreater(animate(60), 0.58)


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.engine = TaskbarEngine(DockVeilConfig())
        self.windows = {1: BAR, 2: BRIDGE}
        self.api = Mock()
        self.api.FindWindowW.return_value = 1
        self.api.FindWindowExW.return_value = 2
        self.api.GetWindowLongW.return_value = 0
        self.api.MonitorFromWindow.return_value = 11
        self.api.GetDpiForWindow.return_value = 144
        self.api.IsWindow.side_effect = lambda hwnd: hwnd in self.windows
        self.api.IsWindowVisible.return_value = 1
        self.api.IsChild.return_value = 1
        self.api.GetParent.return_value = 1
        mocks = patch.multiple(engine, user32=self.api, get_window_box=self.windows.get,
                               enum_monitors=lambda: [MonitorData(11, True, MON, MON)],
                               set_window_rect_region=Mock(), clear_window_region=Mock(),
                               apply_taskbar_material=Mock())
        mocks.start()
        self.addCleanup(mocks.stop)
        self.engine._scan_taskbars()
        self.tr = self.engine._tracks[1]
        self.tr.veil = Mock()

    def draw(self, now=10.0):
        self.engine._apply_taskbar_visuals(
            self.tr, anim_style="fade", tb_opacity=1.0, tb_thick_pct=1,
            tb_len_pct=.75, float_round=True, corner_r=18, len_inset=24,
            edge_gap=4, mat_mode="liquid_glass", mat_color=[0, 0, 0, 0],
            liq_refr=1.05, liq_frost=.10, accent_rgb=(200, 120, 40),
            sync_icons=False, rim_glow=True, mat_changed=False, is_animating=False,
            cursor_pos=(2521, 890), now=now)

    def test_bridge_recreated_without_shell_resize(self):
        self.draw()
        self.api.FindWindowExW.return_value = 0
        del self.windows[2]
        self.engine._scan_taskbars()
        self.assertEqual(self.tr.bridge_hwnd, 0)
        self.api.FindWindowExW.return_value = 3
        self.windows[3] = BAR
        self.engine._scan_taskbars()
        self.assertEqual(self.tr.bridge_hwnd, 3)
        self.assertIsNone(self.tr.last_bridge_rect)
        self.tr.veil.invalidate_capture.assert_called()

    def test_failed_resize_never_claims_requested_geometry(self):
        self.windows[2] = BAR
        self.api.SetWindowPos.return_value = 0
        self.draw()
        self.assertIsNone(self.tr.last_bridge_rect)
        self.tr.veil.update.assert_not_called()
        self.assertNotEqual(self.tr.last_alpha, 2)

    def test_hidden_bridge_is_kept_at_the_capsule_length(self):
        self.tr.progress = 0
        self.windows[2] = BAR
        self.draw()
        self.assertTrue(any(call.args[:6] == (2, None, -1, 233, 72, 1134)
                            for call in self.api.SetWindowPos.call_args_list))
        self.tr.veil.update.assert_not_called()

    def test_transient_startup_rect_does_not_replace_good_layout(self):
        self.windows[1] = Box(0, 0, 8, 8)
        self.engine._scan_taskbars()
        self.assertEqual(self.tr.tb_box, BAR)
        self.tr.veil.hide.assert_called()

    def test_dpi_change_with_same_hwnd_drops_previous_capture(self):
        self.draw()
        self.tr.veil.reset_mock()
        self.api.GetDpiForWindow.return_value = 192
        self.engine._scan_taskbars()
        self.assertEqual(self.tr.dpi, 192)
        self.assertIsNone(self.tr.last_bridge_rect)
        self.tr.veil.invalidate_capture.assert_called_once()

    def test_shell_snap_back_requires_another_confirmed_layout(self):
        def resize(hwnd, _, x, y, width, height, flags):
            self.windows[hwnd] = Box(BAR.left+x, y, BAR.left+x+width, y+height)
            return 1

        self.tr.veil.native_fallback = False
        self.api.SetWindowPos.side_effect = resize
        self.windows[2] = BAR
        self.draw(10.)
        self.assertEqual(self.windows[2], BRIDGE)
        self.windows[2] = BAR
        self.draw(10.025)
        self.draw(10.045)
        self.tr.veil.update.assert_not_called()
        self.draw(10.060)
        self.tr.veil.update.assert_called_once()
        self.assertEqual(self.tr.veil.update.call_args.kwargs["bridge_rect"], (-1, 233, 72, 1134))


class PreviewTests(unittest.TestCase):
    def test_real_right_dock_preview_and_other_edges(self):
        cases = [
            ("right", BAR, Box(2491, 224, 2556, 1376), (-1, 233, 72, 1134),
             Box(2181, 537, 2488, 777), (2521, 890), (3, 233)),
            ("left", Box(0, 0, 72, 1600), Box(4, 224, 69, 1376), (0, 233, 72, 1134),
             Box(72, 537, 379, 777), (35, 890), (-3, 233)),
            ("bottom", Box(0, 1528, 2560, 1600), Box(320, 1532, 2240, 1596),
             (330, 0, 1900, 72), Box(610, 1288, 910, 1528), (1090, 1550), (330, 4)),
            ("top", Box(0, 0, 2560, 72), Box(320, 4, 2240, 68),
             (330, 0, 1900, 72), Box(610, 72, 910, 312), (1090, 40), (330, -4)),
        ]
        for edge, tb, active, bridge, popup, cursor, offset in cases:
            with self.subTest(edge=edge):
                self.assertEqual(preview_offset(MON, tb, active, edge, bridge, popup, cursor), offset)

    def test_ignore_unrelated_and_already_aligned_flyouts(self):
        for popup in [Box(2181, 770, 2491, 1010), Box(1800, 100, 2107, 340),
                      Box(2181, 1200, 2488, 1440)]:
            self.assertEqual(preview_offset(MON, BAR, Box(2491, 224, 2556, 1376),
                             "right", (-1, 233, 72, 1134), popup, (2521, 890)), (0, 0))

    def test_negative_monitor_clamps_the_preview_inside_screen(self):
        self.assertEqual(preview_offset(Box(-1600, 0, 0, 900), Box(-1600, 852, 0, 900),
                         Box(-1480, 852, -120, 900), "bottom", (120, 0, 1360, 48),
                         Box(-540, 652, -40, 852), (-170, 875)), (40, 0))

    def test_opening_animation_includes_previous_icon_region(self):
        self.assertEqual(preview_offset(MON, BAR, Box(2491, 224, 2556, 1376),
                         "right", (-1, 233, 72, 1134), Box(2181, 201, 2488, 659),
                         (2521, 554)), (3, 233))

    def test_reused_xaml_host_keeps_one_offset_then_restores(self):
        from dockveil import taskbar_preview as module

        preview = TaskbarPreview()
        api = Mock()
        host = MON
        region = Box(2181, 537, 2488, 777)
        visible = True
        api.GetWindowThreadProcessId.return_value = 100
        api.IsWindowVisible.side_effect = lambda h: visible
        classes = {"XamlExplorerHostIslandWindow": 7}
        api.FindWindowExW.side_effect = lambda p, last, name, title: classes.get(name, 0) if not last else 0
        api.GetWindow.return_value = 1

        def bounds(hwnd, rc):
            rc._obj.left = region.left
            rc._obj.top = region.top
            rc._obj.right = region.right
            rc._obj.bottom = region.bottom
            return 2

        def move(hwnd, z, x, y, w, h, flags):
            nonlocal host
            host = Box(x, y, x + host.width, y + host.height)
            return 1

        api.GetWindowRgnBox.side_effect = bounds
        api.SetWindowPos.side_effect = move

        def sync(point):
            return preview.sync(1, MON, BAR, Box(2491, 224, 2556, 1376),
                                "right", (-1, 233, 72, 1134), point)

        with patch.multiple(module, user32=api, get_window_box=lambda h: host,
                            get_class_name=lambda h: "XamlExplorerHostIslandWindow",
                            is_window_cloaked=lambda h: False):
            self.assertTrue(sync((2521, 890)))
            self.assertEqual(host.top, 233)
            self.assertTrue(sync((2381, 890)))
            self.assertEqual(api.SetWindowPos.call_count, 1)
            # Explorer uses the current host origin to calculate the next
            # region. It must see the original host on an icon switch.
            classes["Xaml_WindowedPopupClass"] = 9
            self.assertTrue(sync((2521, 842)))
            self.assertEqual(host.top, 233)
            del classes["Xaml_WindowedPopupClass"]
            self.assertFalse(sync((2521, 842)))
            self.assertEqual(host, MON)
            self.assertFalse(sync((2521, 842)))
            region = Box(2191, 489, 2488, 729)
            self.assertTrue(sync((2521, 842)))
            self.assertEqual(host.top, 233)
            visible = False
            self.assertFalse(sync((2222, 300)))
            self.assertEqual(host, MON)
            self.assertEqual(api.SetWindowPos.call_count, 4)
