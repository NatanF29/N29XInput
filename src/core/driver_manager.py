"""First-run driver verification and embedded ViGEmBus / HidHide installer for N29XInput."""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request
from typing import Callable

from src.core.hid_cloaker import HidHideNotFoundError, find_hidhide_cli, is_admin
from src.ui.icon_assets import resolve_assets_dir

logger = logging.getLogger(__name__)

VIGEMBUS_RELEASES_URL = "https://github.com/nefarius/ViGEmBus/releases"
HIDHIDE_RELEASES_URL = "https://github.com/nefarius/HidHide/releases"

_GITHUB_REPOS: dict[str, tuple[str, str]] = {
    "ViGEmBus": ("nefarius/ViGEmBus", "ViGEmBus_"),
    "HidHide": ("nefarius/HidHide", "HidHide_"),
}

_REBOOT_EXIT_CODES = frozenset({3010, 1641})
_SUCCESS_EXIT_CODES = frozenset({0, 3010, 1641})


@dataclass(frozen=True)
class DriverCheckResult:
    """Installation status of ViGEmBus and HidHide kernel drivers."""

    vigembus_installed: bool
    hidhide_installed: bool

    @property
    def missing_drivers(self) -> tuple[str, ...]:
        missing: list[str] = []
        if not self.vigembus_installed:
            missing.append("ViGEmBus")
        if not self.hidhide_installed:
            missing.append("HidHide")
        return tuple(missing)

    @property
    def all_installed(self) -> bool:
        return self.vigembus_installed and self.hidhide_installed


@dataclass(frozen=True)
class DriverInstallReport:
    """Outcome of installing one or more missing drivers."""

    installed: tuple[str, ...]
    failed: tuple[tuple[str, str], ...]
    reboot_required: bool


def _winreg_service_exists(service_name: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            rf"SYSTEM\CurrentControlSet\Services\{service_name}",
        ):
            return True
    except OSError:
        return False


def _winreg_uninstall_contains(*tokens: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
    except ImportError:
        return False

    uninstall_roots = (
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    )
    lowered_tokens = tuple(t.lower() for t in tokens)

    for root_path in uninstall_roots:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root_path) as root_key:
                subkey_count, _, _ = winreg.QueryInfoKey(root_key)
                for idx in range(subkey_count):
                    try:
                        sub_name = winreg.EnumKey(root_key, idx)
                        with winreg.OpenKey(root_key, sub_name) as sub_key:
                            display_name, _ = winreg.QueryValueEx(sub_key, "DisplayName")
                            text = str(display_name).lower()
                            if any(tok in text for tok in lowered_tokens):
                                return True
                    except OSError:
                        continue
        except OSError:
            continue
    return False


def is_vigembus_installed() -> bool:
    """Returns True when ViGEmBus driver service or uninstall entry is present."""
    if sys.platform != "win32":
        return False
    return _winreg_service_exists("ViGEmBus") or _winreg_uninstall_contains(
        "vigem bus",
        "vigembus",
        "virtual gamepad emulation",
    )


def is_hidhide_installed() -> bool:
    """Returns True when HidHide CLI or HidHide service/uninstall entry is present."""
    if sys.platform != "win32":
        return False
    try:
        _ = find_hidhide_cli()
        return True
    except HidHideNotFoundError:
        pass
    return _winreg_service_exists("HidHide") or _winreg_uninstall_contains("hidhide")


def check_drivers_status() -> DriverCheckResult:
    """Inspects Windows services, registry, and paths for ViGEmBus and HidHide."""
    return DriverCheckResult(
        vigembus_installed=is_vigembus_installed(),
        hidhide_installed=is_hidhide_installed(),
    )


def resolve_bundled_installer(
    driver_name: str,
    *,
    drivers_dir: Path | None = None,
) -> Path | None:
    """Locates a bundled installer for ``ViGEmBus`` or ``HidHide`` inside assets/drivers."""
    search_dir = drivers_dir if drivers_dir is not None else (resolve_assets_dir() / "drivers")
    patterns: dict[str, tuple[str, ...]] = {
        "ViGEmBus": ("ViGEmBus_*.exe", "ViGEmBus*.msi"),
        "HidHide": ("HidHide_*_x64.exe", "HidHide_*.exe", "HidHide*.msi"),
    }
    if search_dir.is_dir():
        for pattern in patterns.get(driver_name, ()):
            matches = sorted(search_dir.glob(pattern))
            if matches:
                return matches[0]

    # Secondary bundled fallback: vgamepad ships ViGEmBusSetup_x64.msi inside its package.
    if driver_name == "ViGEmBus":
        try:
            import vgamepad

            vg_msi = Path(vgamepad.__file__).resolve().parent / "win" / "vigem" / "install" / "x64" / "ViGEmBusSetup_x64.msi"
            if vg_msi.is_file():
                return vg_msi
        except Exception:
            pass

    return None


def download_official_installer(driver_name: str, dest_dir: Path) -> Path:
    """Downloads the latest official installer from Nefarius GitHub Releases."""
    if driver_name not in _GITHUB_REPOS:
        raise ValueError(f"Unsupported driver: {driver_name}")

    repo, prefix = _GITHUB_REPOS[driver_name]
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "N29XInput", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        release = json.loads(resp.read().decode("utf-8"))

    assets = release.get("assets", [])
    chosen = None
    for asset in assets:
        name = str(asset.get("name", ""))
        if name.startswith(prefix) and name.lower().endswith((".exe", ".msi")):
            if driver_name == "HidHide" and "x64" not in name.lower():
                continue
            chosen = asset
            break

    if chosen is None:
        raise RuntimeError(f"Instalador oficial de {driver_name} não encontrado em {repo}.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / str(chosen["name"])
    dl_req = urllib.request.Request(
        str(chosen["browser_download_url"]),
        headers={"User-Agent": "N29XInput"},
    )
    with urllib.request.urlopen(dl_req, timeout=120) as resp:
        out_path.write_bytes(resp.read())
    return out_path


def run_driver_installer(installer_path: Path) -> tuple[int, bool]:
    """Executes an embedded or downloaded ViGEmBus/HidHide installer silently.

    Returns ``(exit_code, reboot_required)``. Falls back to interactive UI mode
    if silent bootstrapper flags are rejected.
    """
    if installer_path.suffix.lower() == ".msi":
        cmd = ["msiexec.exe", "/i", str(installer_path), "/qn", "/norestart"]
    else:
        cmd = [str(installer_path), "/exenoui", "/qn", "/norestart"]

    logger.info("Running driver installer: %s", cmd)
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, check=False)
    code = int(proc.returncode)

    if code not in _SUCCESS_EXIT_CODES and installer_path.suffix.lower() == ".exe":
        # Fallback to interactive installer wizard if silent flags failed.
        logger.warning("Silent install exited with %d; launching interactive installer.", code)
        proc = subprocess.run([str(installer_path)], stdin=subprocess.DEVNULL, check=False)
        code = int(proc.returncode)

    reboot_required = code in _REBOOT_EXIT_CODES
    return code, reboot_required


def install_missing_drivers(
    missing: tuple[str, ...],
    *,
    progress_callback: Callable[[str], None] | None = None,
    drivers_dir: Path | None = None,
) -> DriverInstallReport:
    """Installs missing drivers using bundled installers (or GitHub download fallback)."""
    installed: list[str] = []
    failed: list[tuple[str, str]] = []
    reboot_required = False

    with tempfile.TemporaryDirectory(prefix="n29xinput_drivers_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        for driver in missing:
            try:
                if progress_callback:
                    progress_callback(f"Preparando instalador de {driver}...")
                installer = resolve_bundled_installer(driver, drivers_dir=drivers_dir)
                if installer is None:
                    if progress_callback:
                        progress_callback(f"Baixando instalador oficial de {driver} do GitHub...")
                    installer = download_official_installer(driver, tmp_path)

                if progress_callback:
                    progress_callback(f"Instalando {driver} ({installer.name})...")
                code, needs_reboot = run_driver_installer(installer)
                if code not in _SUCCESS_EXIT_CODES:
                    failed.append((driver, f"Código de saída {code}"))
                    continue

                installed.append(driver)
                if needs_reboot or driver == "HidHide":
                    reboot_required = True
            except Exception as exc:
                logger.exception("Failed installing driver %s.", driver)
                failed.append((driver, str(exc)))

    return DriverInstallReport(
        installed=tuple(installed),
        failed=tuple(failed),
        reboot_required=reboot_required,
    )


def ensure_drivers_on_startup(
    *,
    on_request_elevation: Callable[[], bool] | None = None,
) -> bool:
    """Checks drivers at startup and asks user confirmation before installing missing ones.

    Returns ``False`` only if the process relaunched with UAC and should exit now;
    returns ``True`` to proceed opening the main application window.
    """
    if sys.platform != "win32":
        return True

    status = check_drivers_status()
    if status.all_installed:
        return True

    import tkinter as tk
    from tkinter import messagebox, ttk

    missing_list = "\n".join(
        f"• {name} ({'controle Xbox 360 virtual' if name == 'ViGEmBus' else 'oculta o controle físico dos jogos'})"
        for name in status.missing_drivers
    )

    root = tk.Tk()
    root.withdraw()
    try:
        answer = messagebox.askyesno(
            "N29XInput — Instalação de Drivers Necessários",
            "Para funcionar corretamente neste computador, o N29XInput precisa dos seguintes drivers:\n\n"
            f"{missing_list}\n\n"
            "Os instaladores oficiais já vêm embutidos neste executável.\n"
            "Deseja instalá-los agora automaticamente?",
            parent=root,
        )
        if not answer:
            messagebox.showwarning(
                "N29XInput — Aviso",
                "Você optou por não instalar agora.\n"
                "Sem o ViGEmBus não será possível emular controles Xbox 360.\n\n"
                "Links oficiais caso prefira instalar manualmente depois:\n"
                f"• ViGEmBus: {VIGEMBUS_RELEASES_URL}\n"
                f"• HidHide: {HIDHIDE_RELEASES_URL}",
                parent=root,
            )
            return True

        if not is_admin() and on_request_elevation is not None:
            if on_request_elevation():
                return False

        progress_win = tk.Toplevel(root)
        progress_win.title("N29XInput — Instalando Drivers")
        progress_win.geometry("440x145")
        progress_win.resizable(False, False)
        progress_win.configure(bg="#0d1118")
        progress_win.attributes("-topmost", True)

        tk.Label(
            progress_win,
            text="Instalando drivers necessários...",
            font=("Segoe UI", 12, "bold"),
            fg="#f8fafc",
            bg="#0d1118",
        ).pack(pady=(20, 8))

        status_lbl = tk.Label(
            progress_win,
            text="Iniciando...",
            font=("Segoe UI", 9),
            fg="#94a3b8",
            bg="#0d1118",
        )
        status_lbl.pack(pady=(0, 12))

        bar = ttk.Progressbar(progress_win, mode="indeterminate", length=360)
        bar.pack(pady=(0, 16))
        bar.start(12)
        progress_win.update()

        def _update_msg(msg: str) -> None:
            status_lbl.configure(text=msg)
            progress_win.update()

        report = install_missing_drivers(status.missing_drivers, progress_callback=_update_msg)
        bar.stop()
        progress_win.destroy()

        if report.failed:
            err_lines = "\n".join(f"• {name}: {reason}" for name, reason in report.failed)
            messagebox.showerror(
                "N29XInput — Falha na Instalação",
                "Não foi possível concluir a instalação de todos os drivers:\n\n"
                f"{err_lines}\n\n"
                "Você pode instalá-los manualmente pelos links oficiais:\n"
                f"• {VIGEMBUS_RELEASES_URL}\n"
                f"• {HIDHIDE_RELEASES_URL}",
                parent=root,
            )
        elif report.reboot_required:
            messagebox.showinfo(
                "N29XInput — Drivers Instalados",
                f"Drivers instalados com sucesso: {', '.join(report.installed)}.\n\n"
                "IMPORTANTE: Recomenda-se reiniciar o Windows para que o HidHide/ViGEmBus "
                "fiquem 100% ativos nos jogos.",
                parent=root,
            )
        else:
            messagebox.showinfo(
                "N29XInput — Drivers Instalados",
                f"Drivers instalados com sucesso: {', '.join(report.installed)}.",
                parent=root,
            )
        return True
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
