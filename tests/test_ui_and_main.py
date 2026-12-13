"""Tests for src.main and src.ui.app_window."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.core.hid_cloaker import HidHidePermissionError
from src.core.mapper import resolve_profiles_dir
from src.core.virtual_pad import VirtualPadState
from src.main import check_hidhide_requires_elevation, parse_args
from src.ui.app_window import XInputBridgeApp, discover_input_devices, discover_profiles


class MainAndUITests(unittest.TestCase):
    def test_discover_profiles_includes_all_three_defaults(self) -> None:
        profiles = discover_profiles()
        self.assertIn("Switch Pro (Layout Xbox)", profiles)
        self.assertIn("Switch Pro (Layout Nintendo)", profiles)
        self.assertIn("Teclado WASD", profiles)

    def test_discover_input_devices_always_includes_keyboard_mouse(self) -> None:
        devices = discover_input_devices()
        labels = [d.label for d in devices]
        self.assertIn("Teclado & Mouse", labels)

    def test_check_hidhide_requires_elevation_detects_permission_error(self) -> None:
        with patch("src.main.sys.platform", "win32"), patch("src.main.is_admin", return_value=False):
            with patch(
                "src.main.HidHideCloaker.get_cloak_state",
                side_effect=HidHidePermissionError("0x0005"),
            ):
                self.assertTrue(check_hidhide_requires_elevation())

    def test_parse_args_flags(self) -> None:
        args = parse_args(["--no-uac", "--check"])
        self.assertTrue(args.no_uac)
        self.assertTrue(args.check)

    def test_resolve_profiles_dir_supports_frozen_meipass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            meipass = Path(tmp) / "meipass"
            bundled = meipass / "src" / "profiles"
            bundled.mkdir(parents=True)
            exe_dir = Path(tmp) / "dist"
            exe_dir.mkdir(parents=True)
            with (
                patch("src.core.mapper.sys.frozen", True, create=True),
                patch("src.core.mapper.sys._MEIPASS", str(meipass), create=True),
                patch("src.core.mapper.sys.executable", str(exe_dir / "xinput-bridge.exe")),
            ):
                self.assertEqual(resolve_profiles_dir(), bundled)

    def test_app_window_smoke_lifecycle(self) -> None:
        app = XInputBridgeApp()
        try:
            app.update()
            app.monitor.update_state(
                VirtualPadState(
                    pressed_buttons=frozenset({"A", "RB", "DPAD_UP"}),
                    left_trigger=128,
                    right_trigger=255,
                    left_x=16384,
                    left_y=-16384,
                )
            )
            app.update()
        finally:
            app.on_close()


if __name__ == "__main__":
    unittest.main()
