"""Application entrypoint for N29XInput with conditional HidHide UAC elevation."""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
from pathlib import Path
import subprocess
import sys
from typing import Sequence

# Ensure project root is importable when launched directly via `python src/main.py`.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.core.driver_manager import check_drivers_status, ensure_drivers_on_startup
from src.core.hid_cloaker import (
    HidHideCloaker,
    HidHideNotFoundError,
    HidHidePermissionError,
    is_admin,
)

logger = logging.getLogger("n29xinput")

_UAC_CHECKED_FLAG = "--uac-checked"


def set_windows_app_user_model_id() -> None:
    """Assigns a dedicated Windows AppUserModelID so the taskbar uses N29XInput's icon."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("N29.N29XInput.App.2")
    except Exception:
        pass


def check_hidhide_requires_elevation() -> bool:
    """Returns True only when HidHide is installed and blocks non-admin rule changes."""
    if sys.platform != "win32" or is_admin():
        return False

    try:
        cloaker = HidHideCloaker(auto_restore=False, install_handlers=False)
        _ = cloaker.cli_path
    except HidHideNotFoundError:
        return False

    try:
        cloaker.get_cloak_state()
        return False
    except HidHidePermissionError:
        return True
    except Exception:
        return not is_admin()


def request_uac_elevation(argv: Sequence[str] | None = None) -> bool:
    """Relaunches the current Python script/executable with Windows UAC elevation."""
    if sys.platform != "win32":
        return False

    extra_args = list(argv if argv is not None else sys.argv[1:])
    if _UAC_CHECKED_FLAG not in extra_args:
        extra_args.append(_UAC_CHECKED_FLAG)

    if getattr(sys, "frozen", False):
        executable = sys.executable
        params = subprocess.list2cmdline(extra_args)
    else:
        executable = sys.executable
        script_path = str(Path(__file__).resolve())
        params = subprocess.list2cmdline([script_path, *extra_args])

    result = ctypes.windll.shell32.ShellExecuteW(
        None,
        "runas",
        executable,
        params,
        str(_PROJECT_ROOT),
        1,
    )
    return int(result) > 32


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="N29XInput GUI launcher")
    parser.add_argument(
        "--no-uac",
        action="store_true",
        help="Skip automatic UAC elevation check for HidHide on startup.",
    )
    parser.add_argument(
        "--skip-driver-check",
        action="store_true",
        help="Skip first-run ViGEmBus/HidHide installation prompt.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify imports, profiles, drivers, and HidHide privilege state without opening the GUI.",
    )
    parser.add_argument(
        _UAC_CHECKED_FLAG,
        action="store_true",
        help=argparse.SUPPRESS,
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = parse_args(argv)

    if args.check:
        from src.ui.app_window import discover_input_devices, discover_profiles

        profiles = discover_profiles()
        devices = discover_input_devices()
        needs_uac = check_hidhide_requires_elevation()
        drivers = check_drivers_status()
        print(
            f"N29XInput OK | admin={is_admin()} | hidhide_needs_uac={needs_uac} "
            f"| vigembus={drivers.vigembus_installed} | hidhide={drivers.hidhide_installed} "
            f"| profiles={len(profiles)} | devices={len(devices)}"
        )
        return 0

    set_windows_app_user_model_id()

    if not args.skip_driver_check:
        should_continue = ensure_drivers_on_startup(
            on_request_elevation=lambda: request_uac_elevation(argv)
        )
        if not should_continue:
            return 0

    skip_uac = (
        args.no_uac
        or getattr(args, "uac_checked", False)
        or os.environ.get("N29XINPUT_NO_UAC") == "1"
        or os.environ.get("XINPUT_BRIDGE_NO_UAC") == "1"
    )
    if not skip_uac and check_hidhide_requires_elevation():
        logger.info("HidHide requires Administrator privileges; requesting UAC elevation...")
        if request_uac_elevation(argv):
            return 0
        logger.warning("UAC elevation declined or cancelled; starting in standard user mode.")

    from src.ui.app_window import N29XInputApp

    app = N29XInputApp(on_request_elevation=lambda: request_uac_elevation([_UAC_CHECKED_FLAG]))
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
