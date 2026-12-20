"""Unit tests for src.core.driver_manager."""

from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from src.core.driver_manager import (
    DriverCheckResult,
    check_drivers_status,
    ensure_drivers_on_startup,
    install_missing_drivers,
    resolve_bundled_installer,
    run_driver_installer,
)


class DriverManagerTests(unittest.TestCase):
    def test_driver_check_result_reports_missing(self) -> None:
        res = DriverCheckResult(vigembus_installed=False, hidhide_installed=True)
        self.assertFalse(res.all_installed)
        self.assertEqual(res.missing_drivers, ("ViGEmBus",))

    def test_resolve_bundled_installer_finds_embedded_exes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drv_dir = Path(tmp)
            vg = drv_dir / "ViGEmBus_1.22.0_x64_x86_arm64.exe"
            hh = drv_dir / "HidHide_1.5.230_x64.exe"
            vg.write_bytes(b"")
            hh.write_bytes(b"")

            self.assertEqual(resolve_bundled_installer("ViGEmBus", drivers_dir=drv_dir), vg)
            self.assertEqual(resolve_bundled_installer("HidHide", drivers_dir=drv_dir), hh)

    def test_install_missing_drivers_uses_bundled_and_detects_reboot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drv_dir = Path(tmp)
            (drv_dir / "ViGEmBus_1.22.0_x64_x86_arm64.exe").write_bytes(b"")
            (drv_dir / "HidHide_1.5.230_x64.exe").write_bytes(b"")

            calls: list[list[str]] = []

            def fake_run(cmd, **_kwargs):
                calls.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0)

            with patch("src.core.driver_manager.subprocess.run", side_effect=fake_run):
                report = install_missing_drivers(("ViGEmBus", "HidHide"), drivers_dir=drv_dir)

        self.assertEqual(report.installed, ("ViGEmBus", "HidHide"))
        self.assertEqual(report.failed, ())
        self.assertTrue(report.reboot_required)
        self.assertEqual(len(calls), 2)
        self.assertIn("/exenoui", calls[0])
        self.assertIn("/qn", calls[0])

    def test_run_driver_installer_falls_back_to_interactive_on_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "HidHide_1.5.230_x64.exe"
            exe.write_bytes(b"")

            responses = [
                subprocess.CompletedProcess([str(exe)], 1639),  # silent flag rejected
                subprocess.CompletedProcess([str(exe)], 3010),  # interactive succeeded with reboot
            ]
            with patch("src.core.driver_manager.subprocess.run", side_effect=responses):
                code, reboot = run_driver_installer(exe)

        self.assertEqual(code, 3010)
        self.assertTrue(reboot)

    def test_ensure_drivers_on_startup_skips_prompt_when_all_installed(self) -> None:
        with patch(
            "src.core.driver_manager.check_drivers_status",
            return_value=DriverCheckResult(vigembus_installed=True, hidhide_installed=True),
        ):
            self.assertTrue(ensure_drivers_on_startup())

    def test_check_drivers_status_runs_cleanly_on_host(self) -> None:
        res = check_drivers_status()
        self.assertIsInstance(res, DriverCheckResult)


if __name__ == "__main__":
    unittest.main()
