"""Tests for src.main, 4-tab N29XInputApp UI, Xbox canvas, icons, and tray behavior."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.core.hid_cloaker import HidHidePermissionError
from src.core.mapper import resolve_profiles_dir
from src.core.virtual_pad import VirtualPadState
from src.main import check_hidhide_requires_elevation, parse_args
from src.ui.app_window import NO_DEVICE_LABEL, InputDeviceChoice, N29XInputApp, discover_input_devices, discover_profiles
from src.ui.icon_assets import get_app_icon_ico_path, get_app_icon_png_path, load_tray_icon_image


class MainAndUITests(unittest.TestCase):
    def test_icon_assets_exist_and_load(self) -> None:
        self.assertIsNotNone(get_app_icon_ico_path())
        self.assertIsNotNone(get_app_icon_png_path())
        img = load_tray_icon_image(64)
        self.assertEqual(img.size, (64, 64))

    def test_discover_profiles_includes_all_controller_profiles_and_no_keyboard(self) -> None:
        with tempfile.TemporaryDirectory() as empty_user_dir:
            profiles = discover_profiles(user_profiles_dir=Path(empty_user_dir))
        self.assertIn("Switch Pro (Layout Xbox)", profiles)
        self.assertIn("Switch Pro (Layout Nintendo)", profiles)
        self.assertIn("PS4 DualShock 4", profiles)
        self.assertIn("PS3 DualShock 3 / Sixaxis", profiles)
        self.assertIn("USB Genérico (DirectInput)", profiles)
        self.assertNotIn("Teclado WASD", profiles)

    def test_discover_input_devices_excludes_keyboard_and_mouse(self) -> None:
        devices = discover_input_devices()
        labels = [d.label for d in devices]
        self.assertNotIn("Teclado & Mouse", labels)
        self.assertGreaterEqual(len(devices), 1)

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
                patch("src.core.mapper.sys.executable", str(exe_dir / "N29XInput.exe")),
            ):
                self.assertEqual(resolve_profiles_dir(), bundled)

    def test_app_window_4_tabs_canvas_and_tray_lifecycle(self) -> None:
        app = N29XInputApp(enable_tray=False)
        try:
            app.update()
            self.assertEqual(len(app.slots), 4)
            self.assertIn("N29XInput", app.title())

            # Update Xbox canvas on slot 1 and verify mapping highlight toggle.
            slot1 = app.slots[0]
            slot1.xbox_canvas.set_mapping_target("A")
            slot1.xbox_canvas.update_state(
                VirtualPadState(
                    pressed_buttons=frozenset({"A", "RB", "DPAD_UP", "LS"}),
                    left_trigger=128,
                    right_trigger=255,
                    left_x=16384,
                    left_y=-16384,
                    right_x=-8000,
                    right_y=24000,
                )
            )
            slot1.xbox_canvas.set_mapping_target(None)
            app.update()

            # Tray summary and close-to-tray behavior check.
            self.assertEqual(app._tray_status_label(), "Status dos Controles: 0/4 ativos")
            app._enable_tray = True
            with patch.object(app, "_ensure_tray_icon") as mock_tray:
                app.on_window_close_button()
                mock_tray.assert_called_once()
                app.restore_from_tray()

            # Verify conflict detection across slots.
            dev = InputDeviceChoice(label="Pro Controller [hidapi]", kind="gamepad", hid_path="hid://1")
            slot1._devices = {dev.label: dev}
            slot1.device_var.set(dev.label)
            slot1._is_running = True
            self.assertTrue(app.is_device_in_use(dev.device_key, exclude_slot=2))
            self.assertFalse(app.is_device_in_use(dev.device_key, exclude_slot=1))
            slot1._is_running = False
            slot1.device_var.set(NO_DEVICE_LABEL)
        finally:
            app.quit_app()


if __name__ == "__main__":
    unittest.main()
