"""Windows HidHide integration for hiding physical controllers from games.

Wraps the official ``HidHideCLI.exe`` utility to:
1. Enumerate Device Instance Paths of connected gaming/HID controllers.
2. Whitelist the running executable (``sys.executable``) via ``--app-reg`` and
   ensure whitelist mode (``--inv-off``) so only N29XInput sees hidden devices.
3. Hide/unhide target physical controller instance paths and toggle global
   cloaking (``--cloak-on`` / ``--cloak-off``).
4. Guarantee fail-safe restoration (``--dev-unhide`` + ``--cloak-off``) on context
   exit, ``atexit``, unhandled exceptions, and termination signals.
"""

from __future__ import annotations

import atexit
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import sys
import threading
from typing import Any, Callable, Iterator, Sequence
import weakref

logger = logging.getLogger(__name__)

DEFAULT_HIDHIDE_CLI_PATHS: tuple[Path, ...] = (
    Path(r"C:\Program Files\Nefarius Software Solutions\HidHide\x64\HidHideCLI.exe"),
    Path(r"C:\Program Files\Nefarius Software Solutions\HidHide\HidHideCLI.exe"),
    Path(r"C:\Program Files (x86)\Nefarius Software Solutions\HidHide\x64\HidHideCLI.exe"),
)

_VID_PID_RE = re.compile(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})")
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_REGISTRY_LOCK = threading.RLock()
_CLI_EXEC_LOCK = threading.RLock()
_ACTIVE_CLOAKERS: weakref.WeakSet[HidHideCloaker] = weakref.WeakSet()
_ATEXIT_REGISTERED = False
_SIGNALS_INSTALLED = False
_EXCEPTHOOK_INSTALLED = False
_PREVIOUS_EXCEPTHOOK: Callable[[type[BaseException], BaseException, Any], Any] | None = None
_PREVIOUS_SIGNAL_HANDLERS: dict[int, Any] = {}


class HidHideError(RuntimeError):
    """Base exception for HidHide CLI errors."""


class HidHideNotFoundError(HidHideError, FileNotFoundError):
    """Raised when HidHideCLI.exe cannot be located on the system."""


class HidHidePermissionError(HidHideError, PermissionError):
    """Raised when HidHide denies access (e.g. non-elevated process, 0x0005)."""


class HidHideCommandError(HidHideError):
    """Raised when HidHideCLI.exe returns a non-zero exit code or fails."""

    def __init__(self, message: str, returncode: int | None = None, output: str = "") -> None:
        super().__init__(message)
        self.returncode = returncode
        self.output = output


@dataclass(frozen=True)
class HidDeviceInfo:
    """Represents a HID or gaming controller reported by HidHide or Windows SetupAPI."""

    device_instance_path: str
    friendly_name: str = ""
    description: str = ""
    base_container_path: str = ""
    present: bool = True
    is_hidden: bool = False

    @property
    def vid_pid(self) -> tuple[str, str] | None:
        """Extracts uppercase ``(VID, PID)`` hex strings if present in the instance path."""
        match = _VID_PID_RE.search(self.device_instance_path)
        if not match:
            return None
        return match.group(1).upper(), match.group(2).upper()

    @property
    def display_name(self) -> str:
        """Human-readable label falling back to Device Instance Path."""
        return self.friendly_name or self.description or self.device_instance_path


def is_admin() -> bool:
    """Returns True when running with Windows Administrator privileges."""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def find_hidhide_cli(explicit_path: str | Path | None = None) -> Path:
    """Locates ``HidHideCLI.exe`` via explicit path, standard directories, registry, or PATH."""
    if explicit_path is not None:
        candidate = Path(explicit_path)
        if candidate.is_file():
            return candidate
        raise HidHideNotFoundError(f"HidHideCLI.exe not found at explicit path: {candidate}")

    env_override = os.environ.get("HIDHIDE_CLI_PATH")
    if env_override:
        candidate = Path(env_override)
        if candidate.is_file():
            return candidate

    for candidate in DEFAULT_HIDHIDE_CLI_PATHS:
        if candidate.is_file():
            return candidate

    if sys.platform == "win32":
        registry_path = _find_hidhide_from_registry()
        if registry_path is not None:
            return registry_path

    which_path = shutil.which("HidHideCLI.exe") or shutil.which("HidHideCLI")
    if which_path:
        return Path(which_path)

    raise HidHideNotFoundError(
        "HidHideCLI.exe was not found. Run scripts/setup_drivers.ps1 to install HidHide."
    )


def _find_hidhide_from_registry() -> Path | None:
    """Checks the Windows registry for Nefarius HidHide installation directory."""
    try:
        import winreg
    except ImportError:
        return None

    key_paths = (
        r"SOFTWARE\Nefarius Software Solutions e.U.\HidHide",
        r"SOFTWARE\WOW6432Node\Nefarius Software Solutions e.U.\HidHide",
    )
    for key_path in key_paths:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
                install_dir, _ = winreg.QueryValueEx(key, "Path")
                for rel in (Path("x64") / "HidHideCLI.exe", Path("HidHideCLI.exe")):
                    candidate = Path(install_dir) / rel
                    if candidate.is_file():
                        return candidate
        except OSError:
            continue
    return None


def list_hid_instance_paths_windows(*, gaming_only: bool = True) -> list[HidDeviceInfo]:
    """Enumerates HID device instance paths via Windows SetupAPI (no admin required).

    Useful for UI previews or diagnostics when running without elevation, though
    HidHide device-hiding commands themselves still require Administrator rights.
    """
    if sys.platform != "win32":
        return []

    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)

    DIGCF_PRESENT = 0x00000002
    DIGCF_ALLCLASSES = 0x00000004
    SPDRP_DEVICEDESC = 0x00000000
    SPDRP_FRIENDLYNAME = 0x0000000C
    SPDRP_CLASS = 0x00000007
    ERROR_NO_MORE_ITEMS = 259

    class SP_DEVINFO_DATA(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("ClassGuid", ctypes.c_byte * 16),
            ("DevInst", wintypes.DWORD),
            ("Reserved", ctypes.c_void_p),
        ]

    setupapi.SetupDiGetClassDevsW.argtypes = [
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        wintypes.HWND,
        wintypes.DWORD,
    ]
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL
    setupapi.SetupDiEnumDeviceInfo.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(SP_DEVINFO_DATA),
    ]
    setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(SP_DEVINFO_DATA),
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(SP_DEVINFO_DATA),
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL

    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    dev_info = setupapi.SetupDiGetClassDevsW(None, "HID", None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
    if dev_info == INVALID_HANDLE_VALUE or not dev_info:
        return []

    def _get_reg_prop(info_data: SP_DEVINFO_DATA, prop: int) -> str:
        buf = ctypes.create_unicode_buffer(512)
        req = wintypes.DWORD()
        ok = setupapi.SetupDiGetDeviceRegistryPropertyW(
            dev_info,
            ctypes.byref(info_data),
            prop,
            None,
            buf,
            ctypes.sizeof(buf),
            ctypes.byref(req),
        )
        return buf.value.strip() if ok else ""

    devices: list[HidDeviceInfo] = []
    try:
        index = 0
        while True:
            info_data = SP_DEVINFO_DATA()
            info_data.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not setupapi.SetupDiEnumDeviceInfo(dev_info, index, ctypes.byref(info_data)):
                if ctypes.get_last_error() == ERROR_NO_MORE_ITEMS:
                    break
                break
            index += 1

            id_buf = ctypes.create_unicode_buffer(512)
            req = wintypes.DWORD()
            if not setupapi.SetupDiGetDeviceInstanceIdW(
                dev_info, ctypes.byref(info_data), id_buf, len(id_buf), ctypes.byref(req)
            ):
                continue

            instance_id = id_buf.value.strip()
            if not instance_id:
                continue

            dev_class = _get_reg_prop(info_data, SPDRP_CLASS)
            if dev_class and dev_class.lower() != "hidclass":
                continue

            desc = _get_reg_prop(info_data, SPDRP_DEVICEDESC)
            friendly = _get_reg_prop(info_data, SPDRP_FRIENDLYNAME)

            if gaming_only:
                combined = f"{friendly} {desc}".lower()
                if not any(
                    token in combined
                    for token in ("game controller", "gamepad", "joystick", "pro controller", "controller")
                ):
                    continue

            devices.append(
                HidDeviceInfo(
                    device_instance_path=instance_id,
                    friendly_name=friendly,
                    description=desc,
                    present=True,
                )
            )
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(dev_info)

    return devices


def _extract_device_entries(payload: Any) -> list[dict[str, Any]]:
    """Flattens HidHideCLI JSON payloads across HidHide 1.x output shapes."""
    entries: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        if "deviceInstancePath" in payload or "DeviceInstancePath" in payload:
            entries.append(payload)
        else:
            for value in payload.values():
                entries.extend(_extract_device_entries(value))
    elif isinstance(payload, list):
        for item in payload:
            if isinstance(item, str):
                entries.append({"deviceInstancePath": item})
            else:
                entries.extend(_extract_device_entries(item))
    return entries


def _extract_cli_prefixed_values(raw_output: str, prefix: str) -> list[str]:
    """Extracts values from JSON arrays or HidHideCLI lines like ``--app-reg \"...\"``."""
    text = raw_output.strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        values: list[str] = []
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.lower().startswith(prefix.lower()):
                line = line[len(prefix) :].strip()
            line = line.strip('"').strip("'").strip()
            if line:
                values.append(line)
        return values

    results: list[str] = []
    if isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, str) and item:
                results.append(item)
            elif isinstance(item, dict):
                path = item.get("deviceInstancePath") or item.get("DeviceInstancePath")
                if isinstance(path, str) and path:
                    results.append(path)
    return results


def _register_active_cloaker(cloaker: HidHideCloaker) -> None:
    """Tracks an active cloaker for global crash/exit cleanup."""
    global _ATEXIT_REGISTERED
    with _REGISTRY_LOCK:
        _ACTIVE_CLOAKERS.add(cloaker)
        if not _ATEXIT_REGISTERED:
            atexit.register(_restore_all_on_exit)
            _ATEXIT_REGISTERED = True


def _restore_all_on_exit() -> None:
    """Best-effort restoration of all active HidHideCloaker instances."""
    with _REGISTRY_LOCK:
        cloakers = list(_ACTIVE_CLOAKERS)
    for cloaker in cloakers:
        try:
            cloaker.restore(raise_on_error=False)
        except Exception:
            logger.exception("Failed restoring HidHide state during exit cleanup.")


def install_crash_handlers(*, handle_signals: bool = True, handle_exceptions: bool = True) -> None:
    """Installs process-wide signal and excepthook handlers to restore controllers on crash."""
    global _SIGNALS_INSTALLED, _EXCEPTHOOK_INSTALLED, _PREVIOUS_EXCEPTHOOK

    with _REGISTRY_LOCK:
        if handle_signals and not _SIGNALS_INSTALLED:
            target_signals = [signal.SIGINT, signal.SIGTERM]
            sigbreak = getattr(signal, "SIGBREAK", None)
            if sigbreak is not None:
                target_signals.append(sigbreak)

            for sig in target_signals:
                try:
                    previous = signal.getsignal(sig)
                    _PREVIOUS_SIGNAL_HANDLERS[sig] = previous

                    def _handler(signum: int, frame: Any, _prev: Any = previous) -> None:
                        _restore_all_on_exit()
                        if callable(_prev) and _prev not in (signal.SIG_IGN, signal.SIG_DFL):
                            _prev(signum, frame)
                        elif signum == signal.SIGINT:
                            raise KeyboardInterrupt
                        else:
                            raise SystemExit(128 + signum)

                    signal.signal(sig, _handler)
                except (ValueError, OSError):
                    # Signal registration only works from the main thread.
                    logger.debug("Could not install handler for signal %s.", sig)
            _SIGNALS_INSTALLED = True

        if handle_exceptions and not _EXCEPTHOOK_INSTALLED:
            _PREVIOUS_EXCEPTHOOK = sys.excepthook

            def _excepthook(
                exc_type: type[BaseException], exc_value: BaseException, exc_tb: Any
            ) -> None:
                _restore_all_on_exit()
                if _PREVIOUS_EXCEPTHOOK is not None:
                    _PREVIOUS_EXCEPTHOOK(exc_type, exc_value, exc_tb)

            sys.excepthook = _excepthook
            _EXCEPTHOOK_INSTALLED = True


class HidHideCloaker:
    """Manages HidHide application whitelisting and physical controller cloaking.

    Designed for safe resource lifetime management:
    - Use as a context manager (``with HidHideCloaker() as cloaker:``) or call
      ``restore()`` / ``close()`` explicitly.
    - When ``auto_restore=True`` (default), registers an ``atexit`` cleanup hook
      so that any devices hidden by this instance are unhidden and ``--cloak-off``
      is executed even if the program exits unexpectedly.
    """

    def __init__(
        self,
        cli_path: str | Path | None = None,
        *,
        app_path: str | Path | None = None,
        auto_restore: bool = True,
        install_handlers: bool = True,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._explicit_cli_path = Path(cli_path) if cli_path is not None else None
        self._resolved_cli_path: Path | None = None
        self.app_path = Path(app_path or sys.executable).resolve()
        self.auto_restore = auto_restore
        self.timeout_seconds = timeout_seconds

        self._lock = threading.RLock()
        self._hidden_devices: list[str] = []
        self._cloak_activated = False
        self._closed = False

        if auto_restore:
            _register_active_cloaker(self)
            if install_handlers:
                install_crash_handlers()

    @property
    def cli_path(self) -> Path:
        """Returns the resolved path to ``HidHideCLI.exe``."""
        if self._resolved_cli_path is None:
            self._resolved_cli_path = find_hidhide_cli(self._explicit_cli_path)
        return self._resolved_cli_path

    @property
    def hidden_devices(self) -> tuple[str, ...]:
        """Device Instance Paths currently hidden through this cloaker instance."""
        with self._lock:
            return tuple(self._hidden_devices)

    def _run_cli(self, *args: str) -> str:
        """Executes ``HidHideCLI.exe`` with sequenced arguments and returns stdout."""
        cmd = [str(self.cli_path), *args]
        logger.debug("Running HidHideCLI command: %s", cmd)
        with _CLI_EXEC_LOCK:
            try:
                proc = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                    check=False,
                    creationflags=_CREATE_NO_WINDOW,
                )
            except FileNotFoundError as exc:
                raise HidHideNotFoundError(f"HidHideCLI.exe not found: {self.cli_path}") from exc
            except subprocess.TimeoutExpired as exc:
                raise HidHideCommandError(
                    f"HidHideCLI timed out after {self.timeout_seconds}s: {' '.join(args)}"
                ) from exc
            except OSError as exc:
                raise HidHideCommandError(f"Failed launching HidHideCLI.exe: {exc}") from exc

        combined_output = "\n".join(
            part for part in (proc.stdout.strip(), proc.stderr.strip()) if part
        )

        if proc.returncode != 0:
            lowered = combined_output.lower()
            if (
                "0x0005" in lowered
                or "acesso negado" in lowered
                or "access is denied" in lowered
                or "access denied" in lowered
            ):
                raise HidHidePermissionError(
                    "HidHideCLI.exe access denied (0x0005). "
                    "Run N29XInput as Administrator and close the HidHide GUI client if open."
                )
            raise HidHideCommandError(
                f"HidHideCLI.exe failed (exit code {proc.returncode}): {combined_output or 'no output'}",
                returncode=proc.returncode,
                output=combined_output,
            )

        return proc.stdout

    def list_hidden_devices(self) -> list[str]:
        """Returns Device Instance Paths currently hidden in HidHide (``--dev-list``)."""
        raw = self._run_cli("--dev-list")
        return _extract_cli_prefixed_values(raw, "--dev-hide")

    def list_gaming_devices(
        self,
        *,
        include_all: bool = False,
        fallback_to_setupapi: bool = False,
    ) -> list[HidDeviceInfo]:
        """Lists connected gaming (or all HID) devices and their Device Instance Paths."""
        flag = "--dev-all" if include_all else "--dev-gaming"
        try:
            raw = self._run_cli(flag)
        except HidHidePermissionError:
            if fallback_to_setupapi:
                logger.warning(
                    "HidHideCLI requires elevation; falling back to Windows SetupAPI enumeration."
                )
                return list_hid_instance_paths_windows(gaming_only=not include_all)
            raise

        try:
            payload = json.loads(raw.strip()) if raw.strip() else []
        except json.JSONDecodeError:
            payload = _extract_cli_prefixed_values(raw, "--dev-hide")
        entries = _extract_device_entries(payload)

        try:
            hidden_set = {p.upper() for p in self.list_hidden_devices()}
        except HidHideError:
            hidden_set = set()

        devices: list[HidDeviceInfo] = []
        seen: set[str] = set()
        for entry in entries:
            instance_path = str(
                entry.get("deviceInstancePath") or entry.get("DeviceInstancePath") or ""
            ).strip()
            if not instance_path or instance_path.upper() in seen:
                continue
            seen.add(instance_path.upper())

            friendly = str(entry.get("friendlyName") or entry.get("FriendlyName") or "").strip()
            desc = str(
                entry.get("description")
                or entry.get("Description")
                or entry.get("deviceDescription")
                or ""
            ).strip()
            base_container = str(
                entry.get("baseContainerDeviceInstancePath")
                or entry.get("BaseContainerDeviceInstancePath")
                or ""
            ).strip()
            present = bool(entry.get("present", entry.get("Present", True)))

            devices.append(
                HidDeviceInfo(
                    device_instance_path=instance_path,
                    friendly_name=friendly,
                    description=desc,
                    base_container_path=base_container,
                    present=present,
                    is_hidden=instance_path.upper() in hidden_set,
                )
            )
        return devices

    def list_registered_apps(self) -> list[str]:
        """Returns application executable paths whitelisted in HidHide (``--app-list``)."""
        raw = self._run_cli("--app-list")
        return _extract_cli_prefixed_values(raw, "--app-reg")

    def get_cloak_state(self) -> bool:
        """Returns True if HidHide global cloaking is active (``--cloak-state``)."""
        raw = self._run_cli("--cloak-state").strip()
        lowered = raw.lower()
        if "--cloak-on" in lowered or lowered in {"true", "on", "1", "active", "enabled"}:
            return True
        if "--cloak-off" in lowered or lowered in {"false", "off", "0", "inactive", "disabled"}:
            return False
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, bool):
                return parsed
            if isinstance(parsed, dict) and "state" in parsed:
                return bool(parsed["state"])
        except json.JSONDecodeError:
            pass
        return "on" in lowered or "true" in lowered or "active" in lowered

    def register_app(
        self,
        app_path: str | Path | None = None,
        *,
        ensure_whitelist_mode: bool = True,
    ) -> Path:
        """Whitelists ``sys.executable`` (or ``app_path``) so only it can see hidden devices."""
        target = Path(app_path or self.app_path).resolve()
        args = ["--app-reg", str(target)]
        if ensure_whitelist_mode:
            args.append("--inv-off")
        self._run_cli(*args)
        logger.info("Registered application in HidHide whitelist: %s", target)
        return target

    def unregister_app(self, app_path: str | Path | None = None) -> Path:
        """Removes ``app_path`` (defaults to ``sys.executable``) from HidHide whitelist."""
        target = Path(app_path or self.app_path).resolve()
        self._run_cli("--app-unreg", str(target))
        logger.info("Unregistered application from HidHide whitelist: %s", target)
        return target

    def enable_cloak(self) -> None:
        """Activates HidHide global device cloaking (``--cloak-on``)."""
        with self._lock:
            self._run_cli("--cloak-on")
            self._cloak_activated = True
            self._closed = False
            logger.info("HidHide cloaking enabled (--cloak-on).")

    def disable_cloak(self) -> None:
        """Deactivates HidHide global device cloaking (``--cloak-off``)."""
        with self._lock:
            self._run_cli("--cloak-off")
            self._cloak_activated = False
            logger.info("HidHide cloaking disabled (--cloak-off).")

    def hide_device(
        self,
        device_instance_path: str,
        *,
        activate_cloak: bool = True,
        register_current_app: bool = True,
    ) -> None:
        """Hides a physical controller and optionally whitelists the app and turns cloaking on."""
        normalized = device_instance_path.strip()
        if not normalized:
            raise ValueError("device_instance_path must not be empty.")

        with self._lock:
            args: list[str] = []
            if register_current_app:
                args.extend(["--app-reg", str(self.app_path), "--inv-off"])
            args.extend(["--dev-hide", normalized])
            if activate_cloak:
                args.append("--cloak-on")

            self._run_cli(*args)

            if normalized not in self._hidden_devices:
                self._hidden_devices.append(normalized)
            if activate_cloak:
                self._cloak_activated = True
            self._closed = False
            logger.info("HidHide device hidden: %s (cloak_on=%s)", normalized, activate_cloak)

    def unhide_device(self, device_instance_path: str) -> None:
        """Unhides a physical controller via ``--dev-unhide``."""
        normalized = device_instance_path.strip()
        if not normalized:
            raise ValueError("device_instance_path must not be empty.")

        with self._lock:
            self._run_cli("--dev-unhide", normalized)
            self._hidden_devices = [d for d in self._hidden_devices if d.upper() != normalized.upper()]
            logger.info("HidHide device unhidden: %s", normalized)

    def restore(self, *, raise_on_error: bool = False) -> None:
        """Unhides all devices hidden by this instance and disables cloaking (``--cloak-off``)."""
        with self._lock:
            if self._closed and not self._hidden_devices and not self._cloak_activated:
                return

            devices_to_unhide = list(self._hidden_devices)
            should_disable_cloak = self._cloak_activated or bool(devices_to_unhide)
            if not devices_to_unhide and not should_disable_cloak:
                self._closed = True
                return

            errors: list[Exception] = []

            # Try atomic sequenced restore first to minimize driver handle churn.
            seq_args: list[str] = []
            for dev_path in devices_to_unhide:
                seq_args.extend(["--dev-unhide", dev_path])
            if should_disable_cloak:
                seq_args.append("--cloak-off")

            try:
                self._run_cli(*seq_args)
                self._hidden_devices.clear()
                self._cloak_activated = False
                self._closed = True
                logger.info("HidHide state restored (%d device(s) unhidden, cloak off).", len(devices_to_unhide))
                return
            except Exception as exc:
                logger.warning("Sequenced HidHide restore failed (%s); trying per-step fallback.", exc)
                errors.append(exc)

            # Fallback: unhide each device individually, then always attempt --cloak-off.
            remaining: list[str] = []
            for dev_path in devices_to_unhide:
                try:
                    self._run_cli("--dev-unhide", dev_path)
                except Exception as exc:
                    remaining.append(dev_path)
                    errors.append(exc)
                    logger.error("Failed unhiding %s during restore: %s", dev_path, exc)

            if should_disable_cloak:
                try:
                    self._run_cli("--cloak-off")
                    self._cloak_activated = False
                except Exception as exc:
                    errors.append(exc)
                    logger.error("Failed disabling HidHide cloak during restore: %s", exc)

            self._hidden_devices = remaining
            self._closed = not remaining and not self._cloak_activated

            if raise_on_error and errors:
                raise errors[0]

    def close(self) -> None:
        """Alias for ``restore()``."""
        self.restore(raise_on_error=False)

    @contextmanager
    def cloaked(
        self,
        device_instance_paths: str | Sequence[str],
        *,
        register_current_app: bool = True,
    ) -> Iterator[HidHideCloaker]:
        """Context manager that hides one or more controllers and restores them on exit."""
        paths = (
            [device_instance_paths]
            if isinstance(device_instance_paths, str)
            else list(device_instance_paths)
        )
        try:
            for idx, path in enumerate(paths):
                self.hide_device(
                    path,
                    activate_cloak=(idx == len(paths) - 1),
                    register_current_app=(register_current_app and idx == 0),
                )
            yield self
        finally:
            self.restore(raise_on_error=False)

    def __enter__(self) -> HidHideCloaker:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.restore(raise_on_error=False)

    def __del__(self) -> None:
        try:
            if (self._hidden_devices or self._cloak_activated) and not sys.is_finalizing():
                self.restore(raise_on_error=False)
        except Exception:
            pass


def list_controller_instance_paths(
    *,
    cli_path: str | Path | None = None,
    fallback_to_setupapi: bool = True,
) -> list[HidDeviceInfo]:
    """Convenience function to list connected controller Device Instance Paths."""
    try:
        cloaker = HidHideCloaker(cli_path=cli_path, auto_restore=False, install_handlers=False)
        return cloaker.list_gaming_devices(fallback_to_setupapi=fallback_to_setupapi)
    except HidHideNotFoundError:
        if fallback_to_setupapi:
            return list_hid_instance_paths_windows(gaming_only=True)
        raise


def register_current_executable(cli_path: str | Path | None = None) -> Path:
    """Convenience function to whitelist ``sys.executable`` in HidHide."""
    cloaker = HidHideCloaker(cli_path=cli_path, auto_restore=False, install_handlers=False)
    return cloaker.register_app(sys.executable)


def hide_controller(device_instance_path: str, *, cli_path: str | Path | None = None) -> HidHideCloaker:
    """Whitelists ``sys.executable``, hides ``device_instance_path``, and activates cloaking.

    Returns the active ``HidHideCloaker`` instance (with ``atexit``/crash safety enabled).
    """
    cloaker = HidHideCloaker(cli_path=cli_path, auto_restore=True)
    cloaker.hide_device(device_instance_path, activate_cloak=True, register_current_app=True)
    return cloaker


def unhide_controller(device_instance_path: str, *, disable_cloak: bool = True, cli_path: str | Path | None = None) -> None:
    """Unhides ``device_instance_path`` and optionally disables global cloaking."""
    cloaker = HidHideCloaker(cli_path=cli_path, auto_restore=False, install_handlers=False)
    cloaker.unhide_device(device_instance_path)
    if disable_cloak:
        cloaker.disable_cloak()


class HidHideCoordinator:
    """Reference-counted HidHide manager for up to 4 simultaneous controller slots.

    Ensures that stopping Slot 1 does not call ``--cloak-off`` while Slot 2..4
    still have hidden physical controllers running.
    """

    def __init__(self, cloaker_factory: Callable[[], HidHideCloaker] | None = None) -> None:
        self._lock = threading.RLock()
        self._cloaker_factory = cloaker_factory or (
            lambda: HidHideCloaker(auto_restore=True, install_handlers=True)
        )
        self._cloaker: HidHideCloaker | None = None
        # Maps uppercased instance path -> (original_path, set of active slot_ids).
        self._path_holders: dict[str, tuple[str, set[str]]] = {}
        self._slot_paths: dict[str, str] = {}

    def _get_cloaker(self) -> HidHideCloaker:
        if self._cloaker is None:
            self._cloaker = self._cloaker_factory()
        return self._cloaker

    @property
    def active_slots(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._slot_paths.keys())

    def acquire(self, slot_id: str, device_instance_path: str) -> None:
        """Hides ``device_instance_path`` on behalf of ``slot_id`` and activates cloaking."""
        normalized = device_instance_path.strip()
        if not normalized:
            raise ValueError("device_instance_path must not be empty.")
        key = normalized.upper()

        with self._lock:
            cloaker = self._get_cloaker()
            cloaker.hide_device(
                normalized,
                activate_cloak=True,
                register_current_app=True,
            )
            if key not in self._path_holders:
                self._path_holders[key] = (normalized, set())
            self._path_holders[key][1].add(slot_id)
            self._slot_paths[slot_id] = normalized

    def release(self, slot_id: str, *, raise_on_error: bool = False) -> None:
        """Releases ``slot_id`` and disables global cloaking only when the last slot stops."""
        with self._lock:
            orig_path = self._slot_paths.pop(slot_id, None)
            if orig_path is None:
                return
            key = orig_path.upper()
            entry = self._path_holders.get(key)
            should_unhide = False
            if entry is not None:
                _, holders = entry
                holders.discard(slot_id)
                if not holders:
                    self._path_holders.pop(key, None)
                    should_unhide = True

            no_more_active = len(self._path_holders) == 0
            cloaker = self._cloaker

        if cloaker is None:
            return

        if no_more_active:
            cloaker.restore(raise_on_error=raise_on_error)
            return

        if should_unhide:
            try:
                cloaker.unhide_device(orig_path)
            except Exception:
                if raise_on_error:
                    raise
                logger.warning("Failed unhiding %s when releasing slot %s.", orig_path, slot_id)

    def release_all(self, *, raise_on_error: bool = False) -> None:
        """Releases all slots and restores HidHide state."""
        with self._lock:
            self._path_holders.clear()
            self._slot_paths.clear()
            cloaker = self._cloaker
        if cloaker is not None:
            cloaker.restore(raise_on_error=raise_on_error)
