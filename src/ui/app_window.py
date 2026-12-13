"""CustomTkinter dark-mode desktop UI for xinput-bridge."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import threading
import tkinter as tk
from tkinter import messagebox
from typing import Callable, Literal

import customtkinter as ctk

from src.core.hid_cloaker import (
    HidDeviceInfo,
    HidHideCloaker,
    HidHideError,
    HidHideNotFoundError,
    HidHidePermissionError,
    is_admin,
    list_hid_instance_paths_windows,
)
from src.core.input_reader import GamepadDeviceDescriptor, GamepadReader, InputReader, KeyboardMouseReader
from src.core.mapper import (
    DEFAULT_PROFILES_DIR,
    BridgeEngine,
    InputProfile,
    load_default_switch_pro_profile,
)
from src.core.virtual_pad import AXIS_MAX, VirtualPadState, VirtualXboxController

logger = logging.getLogger(__name__)

_PROFILE_DISPLAY_OVERRIDES: dict[str, str] = {
    "default_switch_pro.json": "Switch Pro (Layout Xbox)",
    "switch_pro_nintendo_layout.json": "Switch Pro (Layout Nintendo)",
    "keyboard_wasd.json": "Teclado WASD",
}

_MONITOR_BUTTONS: tuple[str, ...] = (
    "A",
    "B",
    "X",
    "Y",
    "LB",
    "RB",
    "BACK",
    "START",
    "GUIDE",
    "LS",
    "RS",
    "DPAD_UP",
    "DPAD_DOWN",
    "DPAD_LEFT",
    "DPAD_RIGHT",
)


@dataclass(frozen=True)
class InputDeviceChoice:
    """Selectable entry in the input device dropdown."""

    label: str
    kind: Literal["gamepad", "keyboard_mouse"]
    backend: str = "auto"
    joystick_index: int = 0
    hid_path: str = ""
    vendor_id: int | None = None
    product_id: int | None = None
    device_instance_path: str = ""


def discover_profiles(profiles_dir: Path = DEFAULT_PROFILES_DIR) -> dict[str, Path]:
    """Discovers JSON profiles in ``src/profiles`` and returns ``{display_name: path}``."""
    discovered: dict[str, Path] = {}
    ordered_files: list[Path] = []

    for fname in (
        "default_switch_pro.json",
        "switch_pro_nintendo_layout.json",
        "keyboard_wasd.json",
    ):
        candidate = profiles_dir / fname
        if candidate.is_file():
            ordered_files.append(candidate)

    if profiles_dir.is_dir():
        for extra in sorted(profiles_dir.glob("*.json")):
            if extra not in ordered_files:
                ordered_files.append(extra)

    for path in ordered_files:
        override = _PROFILE_DISPLAY_OVERRIDES.get(path.name)
        if override:
            label = override
        else:
            try:
                label = InputProfile.from_json(path).name
            except Exception:
                label = path.stem
        discovered[label] = path

    return discovered


def discover_input_devices() -> list[InputDeviceChoice]:
    """Discovers connected physical controllers and appends Keyboard & Mouse."""
    choices: list[InputDeviceChoice] = []
    hid_devices: list[HidDeviceInfo] = []

    try:
        hid_devices = list_hid_instance_paths_windows(gaming_only=True)
    except Exception:
        logger.debug("SetupAPI device listing failed.", exc_info=True)

    try:
        elevated_cloaker = HidHideCloaker(auto_restore=False, install_handlers=False)
        if is_admin():
            hid_devices = elevated_cloaker.list_gaming_devices(fallback_to_setupapi=True)
    except Exception:
        pass

    def _match_instance_path(desc: GamepadDeviceDescriptor) -> str:
        if desc.vendor_id is not None and desc.product_id is not None:
            token = f"VID_{desc.vendor_id:04X}&PID_{desc.product_id:04X}"
            alt_token = f"VID&0002{desc.vendor_id:04X}_PID&{desc.product_id:04X}"
            for hdev in hid_devices:
                upper = hdev.device_instance_path.upper()
                if token in upper or alt_token in upper:
                    return hdev.device_instance_path
        lower_name = desc.name.lower()
        for hdev in hid_devices:
            if lower_name and lower_name in hdev.display_name.lower():
                return hdev.device_instance_path
        return hid_devices[0].device_instance_path if len(hid_devices) == 1 else ""

    seen_labels: set[str] = set()
    for dev in GamepadReader.list_devices():
        inst_path = _match_instance_path(dev)
        label = f"{dev.name} [{dev.backend}]"
        if label in seen_labels:
            label = f"{dev.name} [{dev.backend} #{dev.index}]"
        seen_labels.add(label)
        choices.append(
            InputDeviceChoice(
                label=label,
                kind="gamepad",
                backend=dev.backend,
                joystick_index=dev.index,
                hid_path=dev.path,
                vendor_id=dev.vendor_id,
                product_id=dev.product_id,
                device_instance_path=inst_path,
            )
        )

    # Also surface SetupAPI-discovered controllers if pygame/hidapi couldn't enumerate them yet.
    if not choices and hid_devices:
        for hdev in hid_devices:
            vid_pid = hdev.vid_pid
            choices.append(
                InputDeviceChoice(
                    label=f"{hdev.display_name} [HID]",
                    kind="gamepad",
                    backend="auto",
                    vendor_id=int(vid_pid[0], 16) if vid_pid else None,
                    product_id=int(vid_pid[1], 16) if vid_pid else None,
                    device_instance_path=hdev.device_instance_path,
                )
            )

    choices.append(InputDeviceChoice(label="Teclado & Mouse", kind="keyboard_mouse", backend="pynput"))
    return choices


class _StickVisualizer(ctk.CTkFrame):
    """Canvas widget rendering a single thumbstick's 2D position."""

    def __init__(self, master: ctk.CTkBaseClass, title: str, size: int = 128) -> None:
        super().__init__(master, fg_color="#181c24", corner_radius=10)
        self._size = size
        self._center = size / 2.0
        self._radius = (size / 2.0) - 14.0

        self.title_label = ctk.CTkLabel(
            self, text=title, font=ctk.CTkFont(size=12, weight="bold"), text_color="#cbd5e1"
        )
        self.title_label.pack(pady=(6, 2))

        self.canvas = tk.Canvas(
            self,
            width=size,
            height=size,
            bg="#11141a",
            highlightthickness=0,
        )
        self.canvas.pack(padx=8, pady=2)

        c = self._center
        r = self._radius
        self.canvas.create_oval(c - r, c - r, c + r, c + r, outline="#334155", width=2)
        self.canvas.create_line(c - r, c, c + r, c, fill="#1e293b", dash=(2, 2))
        self.canvas.create_line(c, c - r, c, c + r, fill="#1e293b", dash=(2, 2))
        self._dot = self.canvas.create_oval(
            c - 6, c - 6, c + 6, c + 6, fill="#3b82f6", outline="#93c5fd", width=1.5
        )

        self.coords_label = ctk.CTkLabel(
            self, text="0, 0", font=ctk.CTkFont(family="Consolas", size=11), text_color="#94a3b8"
        )
        self.coords_label.pack(pady=(2, 6))

    def set_axes(self, x: int, y: int) -> None:
        nx = max(-1.0, min(1.0, x / float(AXIS_MAX)))
        ny = max(-1.0, min(1.0, y / float(AXIS_MAX)))
        px = self._center + nx * self._radius
        py = self._center - ny * self._radius
        self.canvas.coords(self._dot, px - 6, py - 6, px + 6, py + 6)
        self.coords_label.configure(text=f"{x:6d}, {y:6d}")


class XInputMonitorFrame(ctk.CTkFrame):
    """Real-time visual monitor for the emulated Xbox 360 controller."""

    def __init__(self, master: ctk.CTkBaseClass) -> None:
        super().__init__(master, fg_color="#141820", corner_radius=12)

        header = ctk.CTkLabel(
            self,
            text="Monitor XInput Virtual (Tempo Real)",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color="#e2e8f0",
        )
        header.pack(anchor="w", padx=14, pady=(10, 8))

        sticks_row = ctk.CTkFrame(self, fg_color="transparent")
        sticks_row.pack(fill="x", padx=12, pady=(0, 8))
        sticks_row.grid_columnconfigure((0, 1, 2), weight=1)

        self.left_stick = _StickVisualizer(sticks_row, "Analógico Esq (LS)")
        self.left_stick.grid(row=0, column=0, padx=6, sticky="nsew")

        triggers_frame = ctk.CTkFrame(sticks_row, fg_color="#181c24", corner_radius=10)
        triggers_frame.grid(row=0, column=1, padx=6, sticky="nsew")
        ctk.CTkLabel(
            triggers_frame,
            text="Gatilhos (LT / RT)",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#cbd5e1",
        ).pack(pady=(10, 8))

        self.lt_label = ctk.CTkLabel(
            triggers_frame, text="LT: 0", font=ctk.CTkFont(family="Consolas", size=11)
        )
        self.lt_label.pack(anchor="w", padx=12)
        self.lt_bar = ctk.CTkProgressBar(triggers_frame, height=12)
        self.lt_bar.set(0.0)
        self.lt_bar.pack(fill="x", padx=12, pady=(2, 12))

        self.rt_label = ctk.CTkLabel(
            triggers_frame, text="RT: 0", font=ctk.CTkFont(family="Consolas", size=11)
        )
        self.rt_label.pack(anchor="w", padx=12)
        self.rt_bar = ctk.CTkProgressBar(triggers_frame, height=12)
        self.rt_bar.set(0.0)
        self.rt_bar.pack(fill="x", padx=12, pady=(2, 10))

        self.right_stick = _StickVisualizer(sticks_row, "Analógico Dir (RS)")
        self.right_stick.grid(row=0, column=2, padx=6, sticky="nsew")

        buttons_grid = ctk.CTkFrame(self, fg_color="#181c24", corner_radius=10)
        buttons_grid.pack(fill="x", padx=12, pady=(0, 12))

        self._button_pills: dict[str, ctk.CTkLabel] = {}
        cols = 5
        for idx, name in enumerate(_MONITOR_BUTTONS):
            buttons_grid.grid_columnconfigure(idx % cols, weight=1)
            short_name = name.replace("DPAD_", "D-")
            pill = ctk.CTkLabel(
                buttons_grid,
                text=short_name,
                fg_color="#232936",
                text_color="#94a3b8",
                corner_radius=6,
                height=28,
                font=ctk.CTkFont(size=11, weight="bold"),
            )
            pill.grid(row=idx // cols, column=idx % cols, padx=4, pady=4, sticky="ew")
            self._button_pills[name] = pill

    def update_state(self, state: VirtualPadState) -> None:
        self.left_stick.set_axes(state.left_x, state.left_y)
        self.right_stick.set_axes(state.right_x, state.right_y)
        self.lt_bar.set(state.left_trigger / 255.0)
        self.rt_bar.set(state.right_trigger / 255.0)
        self.lt_label.configure(text=f"LT: {state.left_trigger:3d}")
        self.rt_label.configure(text=f"RT: {state.right_trigger:3d}")

        for name, pill in self._button_pills.items():
            if name in state.pressed_buttons:
                pill.configure(fg_color="#22c55e", text_color="#052e16")
            else:
                pill.configure(fg_color="#232936", text_color="#94a3b8")


class XInputBridgeApp(ctk.CTk):
    """Main dark-mode application window for xinput-bridge."""

    def __init__(
        self,
        *,
        on_request_elevation: Callable[[], bool] | None = None,
        profiles_dir: Path = DEFAULT_PROFILES_DIR,
    ) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("xinput-bridge — Virtual Xbox 360 Controller")
        self.geometry("760x700")
        self.minsize(700, 650)
        self.configure(fg_color="#0f1218")

        self._on_request_elevation = on_request_elevation
        self._profiles_dir = profiles_dir
        self._devices: dict[str, InputDeviceChoice] = {}
        self._profiles: dict[str, Path] = {}

        self._state_lock = threading.Lock()
        self._latest_pad_state = VirtualPadState()
        self._monitor_job: str | None = None

        self._cloaker: HidHideCloaker | None = None
        self._virtual_pad: VirtualXboxController | None = None
        self._engine: BridgeEngine | None = None
        self._is_running = False

        self._build_ui()
        self.refresh_devices()
        self.refresh_profiles()
        self._update_hidhide_badge()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_ui(self) -> None:
        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=18, pady=16)

        # Header
        header = ctk.CTkFrame(container, fg_color="#141820", corner_radius=12)
        header.pack(fill="x", pady=(0, 12))

        title_col = ctk.CTkFrame(header, fg_color="transparent")
        title_col.pack(side="left", padx=16, pady=12)
        ctk.CTkLabel(
            title_col,
            text="xinput-bridge",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color="#f8fafc",
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_col,
            text="Emulador XInput (Xbox 360) com ocultação de controle físico via HidHide",
            font=ctk.CTkFont(size=12),
            text_color="#94a3b8",
        ).pack(anchor="w")

        self.status_badge = ctk.CTkLabel(
            header,
            text="● PARADO",
            fg_color="#1e293b",
            text_color="#cbd5e1",
            corner_radius=16,
            padx=14,
            pady=6,
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.status_badge.pack(side="right", padx=16)

        # Configuration card
        config_card = ctk.CTkFrame(container, fg_color="#141820", corner_radius=12)
        config_card.pack(fill="x", pady=(0, 12))
        config_card.grid_columnconfigure(1, weight=1)

        # 1. Input Device Selector
        ctk.CTkLabel(
            config_card,
            text="Dispositivo de Entrada:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, padx=(16, 10), pady=(14, 8), sticky="w")

        self.device_var = ctk.StringVar(value="Teclado & Mouse")
        self.device_menu = ctk.CTkOptionMenu(
            config_card,
            variable=self.device_var,
            values=["Teclado & Mouse"],
            command=self._on_device_changed,
        )
        self.device_menu.grid(row=0, column=1, padx=4, pady=(14, 8), sticky="ew")

        self.refresh_btn = ctk.CTkButton(
            config_card,
            text="Atualizar",
            width=96,
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=self.refresh_devices,
        )
        self.refresh_btn.grid(row=0, column=2, padx=(6, 16), pady=(14, 8))

        # 2. JSON Profile Selector
        ctk.CTkLabel(
            config_card,
            text="Perfil JSON:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=1, column=0, padx=(16, 10), pady=8, sticky="w")

        self.profile_var = ctk.StringVar(value="Switch Pro (Layout Xbox)")
        self.profile_menu = ctk.CTkOptionMenu(
            config_card,
            variable=self.profile_var,
            values=["Switch Pro (Layout Xbox)"],
            command=self._on_profile_changed,
        )
        self.profile_menu.grid(row=1, column=1, columnspan=2, padx=(4, 16), pady=8, sticky="ew")

        # 3. HidHide Stealth Switch
        stealth_row = ctk.CTkFrame(config_card, fg_color="#181c24", corner_radius=10)
        stealth_row.grid(row=2, column=0, columnspan=3, padx=16, pady=(6, 14), sticky="ew")

        self.stealth_var = ctk.BooleanVar(value=is_admin())
        self.stealth_switch = ctk.CTkSwitch(
            stealth_row,
            text="Modo Invisível (HidHide) — Ocultar controle físico dos jogos",
            variable=self.stealth_var,
            font=ctk.CTkFont(size=13, weight="bold"),
            progress_color="#16a34a",
        )
        self.stealth_switch.pack(side="left", padx=12, pady=10)

        self.hidhide_badge = ctk.CTkLabel(
            stealth_row,
            text="Verificando HidHide...",
            font=ctk.CTkFont(size=11),
            text_color="#94a3b8",
        )
        self.hidhide_badge.pack(side="right", padx=12)

        # Primary Start / Stop CTA
        self.toggle_button = ctk.CTkButton(
            container,
            text="Iniciar Emulação",
            height=52,
            corner_radius=12,
            font=ctk.CTkFont(size=16, weight="bold"),
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=self.toggle_emulation,
        )
        self.toggle_button.pack(fill="x", pady=(0, 10))

        self.info_label = ctk.CTkLabel(
            container,
            text="Selecione o dispositivo e o perfil para iniciar.",
            font=ctk.CTkFont(size=12),
            text_color="#94a3b8",
        )
        self.info_label.pack(anchor="w", padx=4, pady=(0, 10))

        # Real-Time XInput Monitor
        self.monitor = XInputMonitorFrame(container)
        self.monitor.pack(fill="both", expand=True)

    def _update_hidhide_badge(self) -> None:
        try:
            cloaker = HidHideCloaker(auto_restore=False, install_handlers=False)
            _ = cloaker.cli_path
            cloaker.get_cloak_state()
        except HidHideNotFoundError:
            self.hidhide_badge.configure(text="HidHide não instalado", text_color="#f59e0b")
            self.stealth_var.set(False)
            return
        except HidHidePermissionError:
            self.hidhide_badge.configure(text="Requer Admin (UAC)", text_color="#fbbf24")
            self.stealth_var.set(False)
            return
        except HidHideError:
            self.hidhide_badge.configure(text="HidHide indisponível", text_color="#f59e0b")
            return

        self.hidhide_badge.configure(text="HidHide Pronto", text_color="#4ade80")
        self.stealth_var.set(True)

    def refresh_devices(self) -> None:
        choices = discover_input_devices()
        self._devices = {choice.label: choice for choice in choices}
        labels = list(self._devices.keys())
        self.device_menu.configure(values=labels)
        if self.device_var.get() not in self._devices and labels:
            self.device_var.set(labels[0])
        self._on_device_changed(self.device_var.get())

    def refresh_profiles(self) -> None:
        self._profiles = discover_profiles(self._profiles_dir)
        labels = list(self._profiles.keys())
        if labels:
            self.profile_menu.configure(values=labels)
            if self.profile_var.get() not in self._profiles:
                self.profile_var.set(labels[0])

    def _on_device_changed(self, selected_label: str) -> None:
        choice = self._devices.get(selected_label)
        if choice is None:
            return
        if choice.kind == "keyboard_mouse":
            self.stealth_switch.configure(state="disabled")
            if "Teclado WASD" in self._profiles:
                self.profile_var.set("Teclado WASD")
        else:
            self.stealth_switch.configure(state="normal")
            if self.profile_var.get() == "Teclado WASD" and "Switch Pro (Layout Xbox)" in self._profiles:
                self.profile_var.set("Switch Pro (Layout Xbox)")

    def _on_profile_changed(self, selected_label: str) -> None:
        if self._engine is not None and self._engine.is_running:
            profile = self._load_selected_profile()
            self._engine.update_profile(profile)
            self.info_label.configure(text=f"Perfil atualizado em tempo real: {selected_label}")

    def _load_selected_profile(self) -> InputProfile:
        path = self._profiles.get(self.profile_var.get())
        if path is not None and path.is_file():
            return InputProfile.from_json(path)
        return load_default_switch_pro_profile()

    def toggle_emulation(self) -> None:
        if self._is_running:
            self.stop_emulation()
        else:
            self.start_emulation()

    def start_emulation(self) -> None:
        if self._is_running:
            return

        choice = self._devices.get(self.device_var.get())
        if choice is None:
            self.info_label.configure(text="Nenhum dispositivo selecionado.", text_color="#f87171")
            return

        profile = self._load_selected_profile()
        use_stealth = bool(self.stealth_var.get()) and choice.kind == "gamepad"

        cloaker: HidHideCloaker | None = None
        if use_stealth:
            if not choice.device_instance_path:
                self.info_label.configure(
                    text="Aviso: Device Instance Path não detectado; iniciando sem ocultar via HidHide.",
                    text_color="#fbbf24",
                )
            else:
                try:
                    cloaker = HidHideCloaker(auto_restore=True, install_handlers=True)
                    cloaker.hide_device(
                        choice.device_instance_path,
                        activate_cloak=True,
                        register_current_app=True,
                    )
                except HidHidePermissionError:
                    cloaker = None
                    if self._on_request_elevation is not None:
                        should_elevate = messagebox.askyesno(
                            "Permissão de Administrador Necessária",
                            "O Modo Invisível (HidHide) exige privilégios de Administrador para ocultar "
                            "o controle físico.\n\nDeseja reiniciar o xinput-bridge como Administrador agora?",
                        )
                        if should_elevate and self._on_request_elevation():
                            self.on_close()
                            return
                    self.info_label.configure(
                        text="HidHide bloqueado sem Admin (0x0005). Desative o Modo Invisível ou execute como Admin.",
                        text_color="#f87171",
                    )
                    return
                except HidHideError as exc:
                    if cloaker is not None:
                        cloaker.restore(raise_on_error=False)
                    self.info_label.configure(text=f"Erro no HidHide: {exc}", text_color="#f87171")
                    return

        try:
            reader = self._create_reader(choice)
            virtual_pad = VirtualXboxController()
            engine = BridgeEngine(
                reader,
                virtual_pad,
                profile,
                on_state=self._on_engine_state,
                on_error=self._on_engine_error,
            )
            engine.start()
        except Exception as exc:
            if cloaker is not None:
                cloaker.restore(raise_on_error=False)
            self.info_label.configure(text=f"Falha ao iniciar emulação: {exc}", text_color="#f87171")
            logger.exception("Failed starting emulation.")
            return

        self._cloaker = cloaker
        self._virtual_pad = virtual_pad
        self._engine = engine
        self._is_running = True

        self.device_menu.configure(state="disabled")
        self.refresh_btn.configure(state="disabled")
        self.stealth_switch.configure(state="disabled")
        self.toggle_button.configure(
            text="Parar Emulação",
            fg_color="#dc2626",
            hover_color="#b91c1c",
        )
        stealth_txt = " | HidHide ATIVO" if cloaker is not None else ""
        self.status_badge.configure(
            text=f"● EMULANDO ({profile.polling_hz} Hz)",
            fg_color="#14532d",
            text_color="#86efac",
        )
        self.info_label.configure(
            text=f"Ativo: {choice.label} → Xbox 360 Virtual{stealth_txt}",
            text_color="#86efac",
        )
        self._schedule_monitor_tick()

    def stop_emulation(self) -> None:
        if self._monitor_job is not None:
            try:
                self.after_cancel(self._monitor_job)
            except Exception:
                pass
            self._monitor_job = None

        if self._engine is not None:
            try:
                self._engine.stop()
            except Exception:
                logger.debug("Error stopping BridgeEngine.", exc_info=True)
            self._engine = None

        if self._virtual_pad is not None:
            try:
                self._virtual_pad.close()
            except Exception:
                logger.debug("Error closing VirtualXboxController.", exc_info=True)
            self._virtual_pad = None

        if self._cloaker is not None:
            try:
                self._cloaker.restore(raise_on_error=False)
            except Exception:
                logger.debug("Error restoring HidHideCloaker.", exc_info=True)
            self._cloaker = None

        self._is_running = False
        with self._state_lock:
            self._latest_pad_state = VirtualPadState()
        self.monitor.update_state(VirtualPadState())

        self.device_menu.configure(state="normal")
        self.refresh_btn.configure(state="normal")
        self._on_device_changed(self.device_var.get())
        self.toggle_button.configure(
            text="Iniciar Emulação",
            fg_color="#2563eb",
            hover_color="#1d4ed8",
        )
        self.status_badge.configure(
            text="● PARADO",
            fg_color="#1e293b",
            text_color="#cbd5e1",
        )
        self.info_label.configure(
            text="Emulação parada. Controle físico restaurado.",
            text_color="#94a3b8",
        )

    @staticmethod
    def _create_reader(choice: InputDeviceChoice) -> InputReader:
        if choice.kind == "keyboard_mouse":
            return KeyboardMouseReader()
        return GamepadReader(
            backend=choice.backend,
            joystick_index=choice.joystick_index,
            device_path=choice.hid_path or None,
            vendor_id=choice.vendor_id or 0x057E,
            product_id=choice.product_id or 0x2009,
            swap_nintendo_layout=False,
        )

    def _on_engine_state(self, state: VirtualPadState) -> None:
        with self._state_lock:
            self._latest_pad_state = state

    def _on_engine_error(self, exc: Exception) -> None:
        self.after(0, lambda: self._handle_runtime_error(exc))

    def _handle_runtime_error(self, exc: Exception) -> None:
        self.stop_emulation()
        self.status_badge.configure(text="● ERRO", fg_color="#7f1d1d", text_color="#fecaca")
        self.info_label.configure(text=f"Erro durante a emulação: {exc}", text_color="#f87171")

    def _schedule_monitor_tick(self) -> None:
        if not self._is_running:
            return
        with self._state_lock:
            snapshot = self._latest_pad_state
        self.monitor.update_state(snapshot)
        self._monitor_job = self.after(33, self._schedule_monitor_tick)

    def on_close(self) -> None:
        self.stop_emulation()
        self.destroy()
