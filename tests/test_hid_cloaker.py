"""Unit tests for src.core.hid_cloaker."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.core.hid_cloaker import (
    HidDeviceInfo,
    HidHideCloaker,
    HidHideCommandError,
    HidHideCoordinator,
    HidHideNotFoundError,
    HidHidePermissionError,
    _restore_all_on_exit,
)


class HidHideCloakerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.fake_cli = Path(self._tmp.name) / "HidHideCLI.exe"
        self.fake_cli.write_bytes(b"")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_cli_raises_not_found(self) -> None:
        cloaker = HidHideCloaker(
            cli_path=Path(self._tmp.name) / "missing.exe",
            auto_restore=False,
            install_handlers=False,
        )
        with self.assertRaises(HidHideNotFoundError):
            _ = cloaker.cli_path

    def test_access_denied_raises_permission_error(self) -> None:
        cloaker = HidHideCloaker(
            cli_path=self.fake_cli,
            auto_restore=False,
            install_handlers=False,
        )
        completed = subprocess.CompletedProcess(
            args=[str(self.fake_cli), "--dev-gaming"],
            returncode=1,
            stdout="",
            stderr="Error code 0x0005 at src\\FilterDriverProxy.cpp(33): Acesso negado.",
        )
        with patch("src.core.hid_cloaker.subprocess.run", return_value=completed):
            with self.assertRaises(HidHidePermissionError):
                cloaker.list_gaming_devices()

    def test_list_gaming_devices_parses_json_and_hidden_state(self) -> None:
        cloaker = HidHideCloaker(
            cli_path=self.fake_cli,
            auto_restore=False,
            install_handlers=False,
        )
        gaming_payload = json.dumps(
            [
                {
                    "friendlyName": "Pro Controller",
                    "deviceInstancePath": r"HID\{00001124-0000-1000-8000-00805F9B34FB}_VID&0002057E_PID&2009\8&1234&0&0000",
                    "baseContainerDeviceInstancePath": r"BTHENUM\DEV_98B6E9868858\7&2BBCA42&0&BLUETOOTHDEVICE_98B6E9868858",
                    "present": True,
                }
            ]
        )
        hidden_payload = json.dumps(
            [r"HID\{00001124-0000-1000-8000-00805F9B34FB}_VID&0002057E_PID&2009\8&1234&0&0000"]
        )

        def fake_run(cmd, **_kwargs):
            if "--dev-gaming" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=gaming_payload, stderr="")
            if "--dev-list" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=hidden_payload, stderr="")
            raise AssertionError(f"Unexpected command: {cmd}")

        with patch("src.core.hid_cloaker.subprocess.run", side_effect=fake_run):
            devices = cloaker.list_gaming_devices()

        self.assertEqual(len(devices), 1)
        self.assertIsInstance(devices[0], HidDeviceInfo)
        self.assertEqual(devices[0].friendly_name, "Pro Controller")
        self.assertTrue(devices[0].is_hidden)

    def test_register_hide_and_context_manager_restore(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd[1:])
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        dev_path = r"HID\VID_057E&PID_2009\7&1A2B3C&0&0000"
        with patch("src.core.hid_cloaker.subprocess.run", side_effect=fake_run):
            with HidHideCloaker(
                cli_path=self.fake_cli,
                auto_restore=False,
                install_handlers=False,
            ) as cloaker:
                cloaker.hide_device(dev_path)
                self.assertEqual(cloaker.hidden_devices, (dev_path,))

        self.assertEqual(
            calls[0],
            ["--app-reg", str(Path(sys.executable).resolve()), "--inv-off", "--dev-hide", dev_path, "--cloak-on"],
        )
        self.assertEqual(calls[1], ["--dev-unhide", dev_path, "--cloak-off"])

    def test_restore_falls_back_to_cloak_off_when_unhide_fails(self) -> None:
        calls: list[list[str]] = []
        dev_path = r"HID\VID_057E&PID_2009\7&1A2B3C&0&0000"

        def fake_run(cmd, **_kwargs):
            args = cmd[1:]
            calls.append(args)
            if "--dev-unhide" in args:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Device not found")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        cloaker = HidHideCloaker(
            cli_path=self.fake_cli,
            auto_restore=True,
            install_handlers=False,
        )
        with patch("src.core.hid_cloaker.subprocess.run", side_effect=fake_run):
            cloaker.hide_device(dev_path, register_current_app=False)
            _restore_all_on_exit()
            # Prevent interpreter-exit atexit from running against deleted temp directory.
            cloaker._hidden_devices.clear()
            cloaker._cloak_activated = False

        # Sequenced restore attempted first, then individual unhide, then always --cloak-off.
        self.assertIn(["--dev-unhide", dev_path, "--cloak-off"], calls)
        self.assertIn(["--cloak-off"], calls)

    def test_generic_command_error_raises(self) -> None:
        cloaker = HidHideCloaker(
            cli_path=self.fake_cli,
            auto_restore=False,
            install_handlers=False,
        )
        failed = subprocess.CompletedProcess(
            args=[str(self.fake_cli), "--cloak-state"],
            returncode=2,
            stdout="",
            stderr="Unexpected failure",
        )
        with patch("src.core.hid_cloaker.subprocess.run", return_value=failed):
            with self.assertRaises(HidHideCommandError):
                cloaker.get_cloak_state()

    def test_parses_real_hidhidecli_command_lines_and_cloak_state(self) -> None:
        cloaker = HidHideCloaker(
            cli_path=self.fake_cli,
            auto_restore=False,
            install_handlers=False,
        )

        def fake_run(cmd, **_kwargs):
            flag = cmd[1]
            if flag == "--app-list":
                out = '--app-reg "C:\\Program Files\\Steam\\steam.exe"\n'
            elif flag == "--dev-list":
                out = '--dev-hide "HID\\VID_057E&PID_2009\\8&1C31F10A&0&0000"\n'
            elif flag == "--cloak-state":
                out = "--cloak-off\n"
            else:
                out = ""
            return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

        with patch("src.core.hid_cloaker.subprocess.run", side_effect=fake_run):
            self.assertEqual(cloaker.list_registered_apps(), [r"C:\Program Files\Steam\steam.exe"])
            self.assertEqual(
                cloaker.list_hidden_devices(),
                [r"HID\VID_057E&PID_2009\8&1C31F10A&0&0000"],
            )
            self.assertFalse(cloaker.get_cloak_state())

    def test_coordinator_refcounts_multiple_slots(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd[1:])
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        dev1 = r"HID\VID_057E&PID_2009\7&1111&0&0000"
        dev2 = r"HID\VID_054C&PID_09CC\7&2222&0&0000"
        coord = HidHideCoordinator(
            cloaker_factory=lambda: HidHideCloaker(
                cli_path=self.fake_cli,
                auto_restore=False,
                install_handlers=False,
            )
        )

        with patch("src.core.hid_cloaker.subprocess.run", side_effect=fake_run):
            coord.acquire("slot-1", dev1)
            coord.acquire("slot-2", dev2)
            self.assertEqual(set(coord.active_slots), {"slot-1", "slot-2"})

            # Releasing slot-1 unhides dev1 WITHOUT disabling global cloak while slot-2 runs.
            coord.release("slot-1")
            self.assertEqual(coord.active_slots, ("slot-2",))
            self.assertIn(["--dev-unhide", dev1], calls)
            self.assertFalse(any("--cloak-off" in c for c in calls))

            # Releasing last slot restores dev2 and turns --cloak-off.
            coord.release("slot-2")
            self.assertEqual(coord.active_slots, ())
            self.assertTrue(any("--cloak-off" in c for c in calls))


if __name__ == "__main__":
    unittest.main()
