"""CustomTkinter 4-slot dark UI, interactive remapping, and pystray tray for N29XInput."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import re
import sys
import threading
from tkinter import messagebox, simpledialog
from typing import Callable, Literal

import customtkinter as ctk
from PIL import ImageTk

from src.core.hid_cloaker import (
    HidDeviceInfo,
    HidHideCloaker,
    HidHideCoordinator,
    HidHideError,
    HidHideNotFoundError,
    HidHidePermissionError,
    is_admin,
    list_hid_instance_paths_windows,
)
from src.core.input_reader import (
    NINTENDO_VID,
    SWITCH_PRO_PID,
    GamepadDeviceDescriptor,
    GamepadReader,
    InputReader,
    is_xbox_device_name,
)
from src.core.mapper import (
    DEFAULT_PROFILES_DIR,
    BridgeEngine,
    InputProfile,
    load_default_switch_pro_profile,
    resolve_user_profiles_dir,
)
from src.core.virtual_pad import VirtualPadState, VirtualXboxController
from src.ui.icon_assets import get_app_icon_ico_path, load_tray_icon_image
from src.ui.xbox_canvas import XboxControllerCanvas

logger = logging.getLogger(__name__)

APP_NAME = "N29XInput"
NO_DEVICE_LABEL = "Nenhum controle físico detectado"

_PROFILE_DISPLAY_OVERRIDES: dict[str, str] = {
    "default_switch_pro.json": "Switch Pro (Layout Xbox)",
    "switch_pro_nintendo_layout.json": "Switch Pro (Layout Nintendo)",
    "ps4_dualshock4.json": "PS4 DualShock 4",
    "ps3_dualshock3.json": "PS3 DualShock 3 / Sixaxis",
    "generic_directinput.json": "USB Genérico (DirectInput)",
}

_FAMILY_DEFAULT_PROFILE: dict[str, str] = {
    "switch_pro": "Switch Pro (Layout Xbox)",
    "joycon_l": "Switch Pro (Layout Xbox)",
    "joycon_r": "Switch Pro (Layout Xbox)",
    "ps4": "PS4 DualShock 4",
    "ps3": "PS3 DualShock 3 / Sixaxis",
    "generic": "USB Genérico (DirectInput)",
}


@dataclass(frozen=True)
class InputDeviceChoice:
    """Selectable entry in the physical controller dropdown."""

    label: str
    kind: Literal["gamepad", "none"]
    backend: str = "auto"
    joystick_index: int = 0
    hid_path: str = ""
    vendor_id: int | None = None
    product_id: int | None = None
    device_instance_path: str = ""
    family: str = "generic"

    @property
    def device_key(self) -> str:
        """Stable identifier used to prevent two tabs from using the same controller."""
        if self.kind == "none":
            return ""
        if self.device_instance_path:
            return f"pnp:{self.device_instance_path.upper()}"
        if self.hid_path:
            return f"hid:{self.hid_path.upper()}"
        return f"pg:{self.backend}:{self.joystick_index}:{self.label}"


def discover_profiles(
    profiles_dir: Path = DEFAULT_PROFILES_DIR,
    user_profiles_dir: Path | None = None,
) -> dict[str, Path]:
    """Discovers bundled + user-saved JSON profiles and returns ``{display_name: path}``."""
    user_dir = user_profiles_dir if user_profiles_dir is not None else resolve_user_profiles_dir()
    by_filename: dict[str, Path] = {}

    for directory in (profiles_dir, user_dir):
        if not directory.is_dir():
            continue
        for json_path in sorted(directory.glob("*.json")):
            by_filename[json_path.name] = json_path

    priority_order = (
        "default_switch_pro.json",
        "switch_pro_nintendo_layout.json",
        "ps4_dualshock4.json",
        "ps3_dualshock3.json",
        "generic_directinput.json",
    )
    ordered_paths: list[Path] = []
    for fname in priority_order:
        if fname in by_filename:
            ordered_paths.append(by_filename.pop(fname))
    for fname in sorted(by_filename.keys()):
        ordered_paths.append(by_filename[fname])

    discovered: dict[str, Path] = {}
    for path in ordered_paths:
        override = _PROFILE_DISPLAY_OVERRIDES.get(path.name)
        if override:
            label = override
        else:
            try:
                label = InputProfile.from_json(path).name
            except Exception:
                label = path.stem
        if label in discovered:
            label = f"{label} ({path.stem})"
        discovered[label] = path

    return discovered


def discover_input_devices() -> list[InputDeviceChoice]:
    """Discovers connected non-Xbox physical controllers (Switch, PS3, PS4, DirectInput/HID)."""
    choices: list[InputDeviceChoice] = []
    hid_devices: list[HidDeviceInfo] = []

    try:
        hid_devices = list_hid_instance_paths_windows(gaming_only=True)
    except Exception:
        logger.debug("SetupAPI device listing failed.", exc_info=True)

    try:
        if is_admin():
            elevated_cloaker = HidHideCloaker(auto_restore=False, install_handlers=False)
            hid_devices = elevated_cloaker.list_gaming_devices(fallback_to_setupapi=True)
    except Exception:
        pass

    hid_devices = [d for d in hid_devices if not is_xbox_device_name(d.display_name)]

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
    for dev in GamepadReader.list_devices(include_xbox=False):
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
                family=dev.family,
            )
        )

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

    if not choices:
        choices.append(InputDeviceChoice(label=NO_DEVICE_LABEL, kind="none", backend="none"))

    return choices


class ControllerSlotPanel(ctk.CTkFrame):
    """Independent configuration, remapping, and emulation panel for one XInput slot (1..4)."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        slot_index: int,
        app: N29XInputApp,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self.slot_index = slot_index
        self.slot_id = f"slot-{slot_index}"
        self.app = app

        self._devices: dict[str, InputDeviceChoice] = {}
        self._profiles: dict[str, Path] = {}
        self._working_profile: InputProfile = load_default_switch_pro_profile()
        self._profile_dirty = False

        self._state_lock = threading.Lock()
        self._latest_pad_state = VirtualPadState()
        self._is_running = False

        self._virtual_pad: VirtualXboxController | None = None
        self._engine: BridgeEngine | None = None
        self._hid_acquired = False

        # Interactive remapping state (active only while PARADO)
        self._mapping_mode = False
        self._mapping_target: str | None = None
        self._remap_reader: GamepadReader | None = None
        self._remap_baseline: dict[str, bool] = {}
        self._remap_job: str | None = None

        self._build_ui()

    @property
    def is_running(self) -> bool:
        return self._is_running

    @property
    def active_device_key(self) -> str:
        if not self._is_running:
            return ""
        choice = self._devices.get(self.device_var.get())
        return choice.device_key if choice is not None else ""

    @property
    def selected_device_label(self) -> str:
        return self.device_var.get()

    def _build_ui(self) -> None:
        # Top configuration card
        config_card = ctk.CTkFrame(self, fg_color="#141820", corner_radius=12)
        config_card.pack(fill="x", pady=(0, 8))
        config_card.grid_columnconfigure(1, weight=1)

        # Row 0: Physical controller selector + Refresh + Status pill
        ctk.CTkLabel(
            config_card,
            text=f"Controle {self.slot_index} (Físico):",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).grid(row=0, column=0, padx=(12, 8), pady=(10, 6), sticky="w")

        self.device_var = ctk.StringVar(value=NO_DEVICE_LABEL)
        self.device_menu = ctk.CTkOptionMenu(
            config_card,
            variable=self.device_var,
            values=[NO_DEVICE_LABEL],
            command=self._on_device_changed,
        )
        self.device_menu.grid(row=0, column=1, padx=4, pady=(10, 6), sticky="ew")

        self.refresh_btn = ctk.CTkButton(
            config_card,
            text="Atualizar",
            width=88,
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=self.app.refresh_all_devices,
        )
        self.refresh_btn.grid(row=0, column=2, padx=(6, 8), pady=(10, 6))

        self.status_badge = ctk.CTkLabel(
            config_card,
            text="● PARADO",
            fg_color="#1e293b",
            text_color="#cbd5e1",
            corner_radius=14,
            padx=12,
            pady=4,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.status_badge.grid(row=0, column=3, padx=(4, 12), pady=(10, 6))

        # Row 1: JSON profile selector + Remap / Save / Reset
        ctk.CTkLabel(
            config_card,
            text="Perfil JSON:",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).grid(row=1, column=0, padx=(12, 8), pady=6, sticky="w")

        self.profile_var = ctk.StringVar(value="Switch Pro (Layout Xbox)")
        self.profile_menu = ctk.CTkOptionMenu(
            config_card,
            variable=self.profile_var,
            values=["Switch Pro (Layout Xbox)"],
            command=self._on_profile_changed,
        )
        self.profile_menu.grid(row=1, column=1, padx=4, pady=6, sticky="ew")

        self.remap_btn = ctk.CTkButton(
            config_card,
            text="Mapear Botões",
            width=112,
            fg_color="#334155",
            hover_color="#475569",
            command=self.toggle_mapping_mode,
        )
        self.remap_btn.grid(row=1, column=2, padx=(6, 6), pady=6)

        self.save_profile_btn = ctk.CTkButton(
            config_card,
            text="Salvar Perfil",
            width=96,
            fg_color="#0f766e",
            hover_color="#0d9488",
            command=self.save_custom_profile,
        )
        self.save_profile_btn.grid(row=1, column=3, padx=(2, 12), pady=6)

        # Row 2: HidHide toggle + Start/Stop button
        controls_row = ctk.CTkFrame(config_card, fg_color="#181d27", corner_radius=10)
        controls_row.grid(row=2, column=0, columnspan=4, padx=12, pady=(4, 10), sticky="ew")

        self.stealth_var = ctk.BooleanVar(value=self.app.hidhide_ready)
        self.stealth_switch = ctk.CTkSwitch(
            controls_row,
            text="Modo Invisível (HidHide)",
            variable=self.stealth_var,
            font=ctk.CTkFont(size=12, weight="bold"),
            progress_color="#16a34a",
        )
        self.stealth_switch.pack(side="left", padx=12, pady=8)

        self.reset_profile_btn = ctk.CTkButton(
            controls_row,
            text="Restaurar Padrão",
            width=120,
            height=30,
            fg_color="#1e293b",
            hover_color="#334155",
            command=self.reset_profile_to_selected,
        )
        self.reset_profile_btn.pack(side="left", padx=6, pady=8)

        self.toggle_button = ctk.CTkButton(
            controls_row,
            text="Iniciar Emulação",
            width=190,
            height=36,
            corner_radius=10,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=self.toggle_emulation,
        )
        self.toggle_button.pack(side="right", padx=10, pady=6)

        # Info / mapping guidance banner
        self.info_label = ctk.CTkLabel(
            self,
            text="Selecione o controle físico. Com emulação PARADA, clique em qualquer botão do Xbox abaixo para mapear.",
            font=ctk.CTkFont(size=12),
            text_color="#94a3b8",
        )
        self.info_label.pack(anchor="w", padx=4, pady=(0, 6))

        # Stylized Xbox Controller Monitor Canvas
        self.xbox_canvas = XboxControllerCanvas(
            self,
            on_target_clicked=self._on_canvas_target_clicked,
        )
        self.xbox_canvas.pack(fill="both", expand=True)

    def set_devices(self, choices: list[InputDeviceChoice], *, default_index: int | None = None) -> None:
        self._devices = {choice.label: choice for choice in choices}
        labels = list(self._devices.keys())
        self.device_menu.configure(values=labels)

        current = self.device_var.get()
        if current not in self._devices and labels:
            pick_idx = 0
            if default_index is not None and default_index < len(labels):
                pick_idx = default_index
            self.device_var.set(labels[pick_idx])
        self._on_device_changed(self.device_var.get())

    def set_profiles(self, profiles: dict[str, Path]) -> None:
        self._profiles = profiles
        labels = list(profiles.keys())
        if not labels:
            return
        self.profile_menu.configure(values=labels)
        if self.profile_var.get() not in profiles:
            self.profile_var.set(labels[0])
            self._load_selected_profile()

    def _on_device_changed(self, selected_label: str) -> None:
        if self._mapping_mode:
            self.stop_mapping_mode()
        choice = self._devices.get(selected_label)
        if choice is None or choice.kind == "none":
            self.stealth_switch.configure(state="disabled")
            return

        self.stealth_switch.configure(state="normal")
        if not self._profile_dirty:
            suggested = _FAMILY_DEFAULT_PROFILE.get(choice.family)
            if suggested and suggested in self._profiles:
                self.profile_var.set(suggested)
                self._load_selected_profile()

    def _on_profile_changed(self, selected_label: str) -> None:
        self._load_selected_profile()
        self._profile_dirty = False
        if self._engine is not None and self._engine.is_running:
            self._engine.update_profile(self._working_profile)
            self.info_label.configure(
                text=f"Perfil atualizado em tempo real: {selected_label}",
                text_color="#86efac",
            )

    def _load_selected_profile(self) -> InputProfile:
        path = self._profiles.get(self.profile_var.get())
        if path is not None and path.is_file():
            self._working_profile = InputProfile.from_json(path)
        else:
            self._working_profile = load_default_switch_pro_profile()
        return self._working_profile

    def reset_profile_to_selected(self) -> None:
        if self._is_running:
            return
        self.stop_mapping_mode()
        self._load_selected_profile()
        self._profile_dirty = False
        self.info_label.configure(
            text=f"Mapeamento restaurado para '{self.profile_var.get()}'.",
            text_color="#94a3b8",
        )

    # --- Interactive Button Mapping (while PARADO) ---

    def toggle_mapping_mode(self) -> None:
        if self._is_running:
            return
        if self._mapping_mode:
            self.stop_mapping_mode()
        else:
            self._mapping_mode = True
            self.remap_btn.configure(text="Cancelar Mapeamento", fg_color="#b45309", hover_color="#92400e")
            self.info_label.configure(
                text="Modo Mapear ativo: clique em qualquer botão/gatilho no desenho do Xbox abaixo.",
                text_color="#fbbf24",
            )

    def stop_mapping_mode(self) -> None:
        if self._remap_job is not None:
            try:
                self.after_cancel(self._remap_job)
            except Exception:
                pass
            self._remap_job = None

        if self._remap_reader is not None:
            try:
                self._remap_reader.stop()
            except Exception:
                pass
            self._remap_reader = None

        self._mapping_mode = False
        self._mapping_target = None
        self._remap_baseline = {}
        self.xbox_canvas.set_mapping_target(None)
        self.remap_btn.configure(text="Mapear Botões", fg_color="#334155", hover_color="#475569")

    def _on_canvas_target_clicked(self, xbox_target: str) -> None:
        if self._is_running:
            return

        choice = self._devices.get(self.device_var.get())
        if choice is None or choice.kind == "none":
            self.info_label.configure(
                text="Conecte e selecione um controle físico antes de mapear botões.",
                text_color="#f87171",
            )
            return

        if not self._mapping_mode:
            self._mapping_mode = True
            self.remap_btn.configure(text="Cancelar Mapeamento", fg_color="#b45309", hover_color="#92400e")

        self._mapping_target = xbox_target.upper()
        self.xbox_canvas.set_mapping_target(self._mapping_target)
        self.info_label.configure(
            text=f"Aguardando entrada física para Xbox [{self._mapping_target}] — aperte o botão no controle...",
            text_color="#fbbf24",
        )

        if self._remap_reader is None:
            try:
                reader = self._create_reader(choice)
                reader.start()
                initial = reader.read_state()
                self._remap_reader = reader
                self._remap_baseline = dict(initial.buttons)
            except Exception as exc:
                self.stop_mapping_mode()
                self.info_label.configure(
                    text=f"Não foi possível abrir o controle para mapeamento: {exc}",
                    text_color="#f87171",
                )
                return

        if self._remap_job is None:
            self._remap_job = self.after(25, self._poll_remap_input)

    def _poll_remap_input(self) -> None:
        if not self._mapping_mode or self._remap_reader is None or self._mapping_target is None:
            self._remap_job = None
            return

        try:
            state = self._remap_reader.read_state()
        except Exception as exc:
            self.stop_mapping_mode()
            self.info_label.configure(text=f"Erro ao ler entrada para mapeamento: {exc}", text_color="#f87171")
            return

        detected: str | None = None
        for btn, is_down in state.buttons.items():
            was_down = self._remap_baseline.get(btn, False)
            if is_down and not was_down:
                detected = btn
                break
            if not is_down and was_down:
                self._remap_baseline[btn] = False

        if detected is not None:
            target = self._mapping_target
            self._working_profile = self._working_profile.rebind_input(detected, target)
            self._profile_dirty = True
            self._remap_baseline[detected] = True
            self._mapping_target = None
            self.xbox_canvas.set_mapping_target(None)
            self.info_label.configure(
                text=f"Mapeado: [{detected}] → Xbox [{target}] (não salvo). Clique em outro botão ou 'Salvar Perfil'.",
                text_color="#4ade80",
            )
            self.stop_mapping_mode()
            return

        self._remap_job = self.after(25, self._poll_remap_input)

    def save_custom_profile(self) -> None:
        if self._is_running:
            return
        self.stop_mapping_mode()

        suggested_name = self._working_profile.name
        if not suggested_name.lower().endswith("(custom)"):
            suggested_name = f"{suggested_name} (Custom)"

        new_name = simpledialog.askstring(
            "Salvar Perfil JSON",
            "Nome do perfil personalizado:",
            initialvalue=suggested_name,
            parent=self.app,
        )
        if not new_name or not new_name.strip():
            return

        clean_name = new_name.strip()
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", clean_name.lower()).strip("_") or f"custom_slot_{self.slot_index}"
        out_dir = resolve_user_profiles_dir()
        out_path = out_dir / f"{slug}.json"

        updated_profile = InputProfile(
            version=self._working_profile.version,
            name=clean_name,
            description=self._working_profile.description,
            polling_hz=self._working_profile.polling_hz,
            nintendo_layout=self._working_profile.nintendo_layout,
            button_mapping=dict(self._working_profile.button_mapping),
            trigger_mapping=self._working_profile.trigger_mapping,
            left_stick=self._working_profile.left_stick,
            right_stick=self._working_profile.right_stick,
        )
        updated_profile.to_json(out_path)
        self._working_profile = updated_profile
        self._profile_dirty = False

        self.app.refresh_all_profiles(select_slot=self.slot_index, select_label=clean_name)
        self.info_label.configure(
            text=f"Perfil salvo em: {out_path}",
            text_color="#4ade80",
        )

    # --- Emulation Lifecycle ---

    def toggle_emulation(self) -> None:
        if self._is_running:
            self.stop_emulation()
        else:
            self.start_emulation()

    def start_emulation(self) -> None:
        if self._is_running:
            return

        self.stop_mapping_mode()
        choice = self._devices.get(self.device_var.get())
        if choice is None or choice.kind == "none":
            self.info_label.configure(
                text="Nenhum controle físico conectado/selecionado.",
                text_color="#f87171",
            )
            return

        if self.app.is_device_in_use(choice.device_key, exclude_slot=self.slot_index):
            self.info_label.configure(
                text="Conflito: este controle físico já está ativo em outra aba!",
                text_color="#f87171",
            )
            return

        profile = self._working_profile
        use_stealth = bool(self.stealth_var.get())
        hid_acquired = False

        if use_stealth:
            if not choice.device_instance_path:
                self.info_label.configure(
                    text="Aviso: Device Instance Path não detectado; iniciando sem ocultar via HidHide.",
                    text_color="#fbbf24",
                )
            else:
                try:
                    self.app.hid_coordinator.acquire(self.slot_id, choice.device_instance_path)
                    hid_acquired = True
                except HidHidePermissionError:
                    if self.app.request_elevation_prompt():
                        return
                    self.info_label.configure(
                        text="HidHide bloqueado sem Admin (0x0005). Desative o Modo Invisível ou execute como Admin.",
                        text_color="#f87171",
                    )
                    return
                except HidHideError as exc:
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
                slot_name=f"Slot-{self.slot_index}",
            )
            engine.start()
        except Exception as exc:
            if hid_acquired:
                self.app.hid_coordinator.release(self.slot_id, raise_on_error=False)
            self.info_label.configure(text=f"Falha ao iniciar emulação: {exc}", text_color="#f87171")
            logger.exception("Failed starting slot %d emulation.", self.slot_index)
            return

        self._hid_acquired = hid_acquired
        self._virtual_pad = virtual_pad
        self._engine = engine
        self._is_running = True

        self.device_menu.configure(state="disabled")
        self.refresh_btn.configure(state="disabled")
        self.stealth_switch.configure(state="disabled")
        self.remap_btn.configure(state="disabled")
        self.save_profile_btn.configure(state="disabled")
        self.reset_profile_btn.configure(state="disabled")
        self.xbox_canvas.set_interactive(False)

        self.toggle_button.configure(
            text="Parar Emulação",
            fg_color="#dc2626",
            hover_color="#b91c1c",
        )
        stealth_txt = " | HidHide ATIVO" if hid_acquired else ""
        self.status_badge.configure(
            text=f"● ATIVO ({profile.polling_hz} Hz)",
            fg_color="#14532d",
            text_color="#86efac",
        )
        self.info_label.configure(
            text=f"Emulando: {choice.label} → Xbox 360 Virtual #{self.slot_index}{stealth_txt}",
            text_color="#86efac",
        )

    def stop_emulation(self) -> None:
        self.stop_mapping_mode()

        if self._engine is not None:
            try:
                self._engine.stop()
            except Exception:
                logger.debug("Error stopping slot %d BridgeEngine.", self.slot_index, exc_info=True)
            self._engine = None

        if self._virtual_pad is not None:
            try:
                self._virtual_pad.close()
            except Exception:
                logger.debug("Error closing slot %d VirtualXboxController.", self.slot_index, exc_info=True)
            self._virtual_pad = None

        if self._hid_acquired:
            try:
                self.app.hid_coordinator.release(self.slot_id, raise_on_error=False)
            except Exception:
                logger.debug("Error releasing slot %d HidHide.", self.slot_index, exc_info=True)
            self._hid_acquired = False

        self._is_running = False
        with self._state_lock:
            self._latest_pad_state = VirtualPadState()
        self.xbox_canvas.update_state(VirtualPadState())
        self.xbox_canvas.set_interactive(True)

        self.device_menu.configure(state="normal")
        self.refresh_btn.configure(state="normal")
        self.remap_btn.configure(state="normal")
        self.save_profile_btn.configure(state="normal")
        self.reset_profile_btn.configure(state="normal")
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
            text="Emulação parada. Dispositivo liberado.",
            text_color="#94a3b8",
        )

    def render_monitor_frame(self) -> None:
        if not self._is_running:
            return
        with self._state_lock:
            snapshot = self._latest_pad_state
        self.xbox_canvas.update_state(snapshot)

    @staticmethod
    def _create_reader(choice: InputDeviceChoice) -> InputReader:
        return GamepadReader(
            backend=choice.backend,
            joystick_index=choice.joystick_index,
            device_path=choice.hid_path or None,
            vendor_id=choice.vendor_id or NINTENDO_VID,
            product_id=choice.product_id or SWITCH_PRO_PID,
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


class N29XInputApp(ctk.CTk):
    """Main dark-mode 4-controller window for N29XInput with System Tray integration."""

    def __init__(
        self,
        *,
        on_request_elevation: Callable[[], bool] | None = None,
        profiles_dir: Path = DEFAULT_PROFILES_DIR,
        enable_tray: bool = True,
    ) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title(f"{APP_NAME} — Multi-Controller XInput Bridge")
        self.geometry("760x680")
        self.minsize(710, 640)
        self.configure(fg_color="#0d1118")

        self._on_request_elevation = on_request_elevation
        self._profiles_dir = profiles_dir
        self._enable_tray = enable_tray
        self.hid_coordinator = HidHideCoordinator()
        self.hidhide_ready = False

        self._slots: list[ControllerSlotPanel] = []
        self._monitor_job: str | None = None
        self._tray_icon: object | None = None
        self._tray_notified = False
        self._tk_icon_photo: ImageTk.PhotoImage | None = None

        self._apply_window_icon()
        self._check_hidhide_status()
        self._build_ui()
        self.refresh_all_profiles()
        self.refresh_all_devices()
        self._schedule_monitor_loop()

        self.protocol("WM_DELETE_WINDOW", self.on_window_close_button)

    def _apply_window_icon(self) -> None:
        ico_path = get_app_icon_ico_path()
        if ico_path is not None and sys.platform == "win32":
            try:
                self.iconbitmap(str(ico_path))
            except Exception:
                logger.debug("Failed setting iconbitmap.", exc_info=True)
        try:
            tray_img = load_tray_icon_image(64)
            self._tk_icon_photo = ImageTk.PhotoImage(tray_img)
            self.wm_iconphoto(True, self._tk_icon_photo)
        except Exception:
            logger.debug("Failed setting wm_iconphoto.", exc_info=True)

    def _check_hidhide_status(self) -> None:
        try:
            cloaker = HidHideCloaker(auto_restore=False, install_handlers=False)
            _ = cloaker.cli_path
            cloaker.get_cloak_state()
            self.hidhide_ready = True
            self._hidhide_status_text = "HidHide: Pronto"
            self._hidhide_status_color = "#4ade80"
        except HidHideNotFoundError:
            self.hidhide_ready = False
            self._hidhide_status_text = "HidHide: Não instalado"
            self._hidhide_status_color = "#f59e0b"
        except HidHidePermissionError:
            self.hidhide_ready = False
            self._hidhide_status_text = "HidHide: Requer Admin (UAC)"
            self._hidhide_status_color = "#fbbf24"
        except HidHideError:
            self.hidhide_ready = False
            self._hidhide_status_text = "HidHide: Indisponível"
            self._hidhide_status_color = "#f59e0b"

    def _build_ui(self) -> None:
        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=16, pady=12)

        # Header
        header = ctk.CTkFrame(container, fg_color="#141820", corner_radius=12)
        header.pack(fill="x", pady=(0, 8))

        title_col = ctk.CTkFrame(header, fg_color="transparent")
        title_col.pack(side="left", padx=14, pady=10)
        ctk.CTkLabel(
            title_col,
            text=APP_NAME,
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color="#f8fafc",
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_col,
            text="Emulador Xbox 360 (até 4 controles) • Switch Pro / Joy-Con / PS3 / PS4 / DirectInput",
            font=ctk.CTkFont(size=12),
            text_color="#94a3b8",
        ).pack(anchor="w")

        right_col = ctk.CTkFrame(header, fg_color="transparent")
        right_col.pack(side="right", padx=14, pady=10)

        self.global_status_badge = ctk.CTkLabel(
            right_col,
            text="0/4 ATIVOS",
            fg_color="#1e293b",
            text_color="#cbd5e1",
            corner_radius=12,
            padx=12,
            pady=4,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.global_status_badge.pack(anchor="e")

        self.hidhide_header_label = ctk.CTkLabel(
            right_col,
            text=self._hidhide_status_text,
            font=ctk.CTkFont(size=11),
            text_color=self._hidhide_status_color,
        )
        self.hidhide_header_label.pack(anchor="e", pady=(3, 0))

        # 4-Controller Tabs
        self.tabview = ctk.CTkTabview(
            container,
            fg_color="#12161f",
            segmented_button_fg_color="#19202e",
            segmented_button_selected_color="#2563eb",
            segmented_button_selected_hover_color="#1d4ed8",
            corner_radius=12,
        )
        self.tabview.pack(fill="both", expand=True)

        for idx in range(1, 5):
            tab_name = f"Controle {idx}"
            tab_frame = self.tabview.add(tab_name)
            slot = ControllerSlotPanel(tab_frame, slot_index=idx, app=self)
            slot.pack(fill="both", expand=True, padx=4, pady=4)
            self._slots.append(slot)

    @property
    def slots(self) -> tuple[ControllerSlotPanel, ...]:
        return tuple(self._slots)

    def refresh_all_devices(self) -> None:
        choices = discover_input_devices()
        for idx, slot in enumerate(self._slots):
            slot.set_devices(choices, default_index=idx)

    def refresh_all_profiles(
        self,
        *,
        select_slot: int | None = None,
        select_label: str | None = None,
    ) -> None:
        profiles = discover_profiles(self._profiles_dir)
        for slot in self._slots:
            slot.set_profiles(profiles)
            if select_slot == slot.slot_index and select_label and select_label in profiles:
                slot.profile_var.set(select_label)
                slot._load_selected_profile()

    def is_device_in_use(self, device_key: str, *, exclude_slot: int) -> bool:
        if not device_key:
            return False
        for slot in self._slots:
            if slot.slot_index != exclude_slot and slot.is_running and slot.active_device_key == device_key:
                return True
        return False

    def request_elevation_prompt(self) -> bool:
        if self._on_request_elevation is None:
            return False
        should_elevate = messagebox.askyesno(
            "Permissão de Administrador Necessária",
            "O Modo Invisível (HidHide) exige privilégios de Administrador para ocultar "
            "o controle físico.\n\nDeseja reiniciar o N29XInput como Administrador agora?",
        )
        if should_elevate and self._on_request_elevation():
            self.quit_app()
            return True
        return False

    def _schedule_monitor_loop(self) -> None:
        active_tab = self.tabview.get()
        active_count = 0
        for slot in self._slots:
            if slot.is_running:
                active_count += 1
                if f"Controle {slot.slot_index}" == active_tab:
                    slot.render_monitor_frame()

        if active_count > 0:
            self.global_status_badge.configure(
                text=f"{active_count}/4 ATIVOS",
                fg_color="#14532d",
                text_color="#86efac",
            )
        else:
            self.global_status_badge.configure(
                text="0/4 ATIVOS",
                fg_color="#1e293b",
                text_color="#cbd5e1",
            )

        self._monitor_job = self.after(33, self._schedule_monitor_loop)

    # --- System Tray (pystray) ---

    def _tray_status_label(self) -> str:
        active = [s for s in self._slots if s.is_running]
        if not active:
            return "Status dos Controles: 0/4 ativos"
        return f"Status dos Controles: {len(active)}/4 ativos"

    def _build_tray_summary(self) -> str:
        lines = []
        for slot in self._slots:
            state = f"ATIVO ({slot.selected_device_label})" if slot.is_running else "PARADO"
            lines.append(f"Controle {slot.slot_index}: {state}")
        return "\n".join(lines)

    def _ensure_tray_icon(self) -> None:
        if not self._enable_tray or self._tray_icon is not None:
            return
        try:
            import pystray
        except ImportError:
            logger.warning("pystray not installed; system tray unavailable.")
            return

        icon_img = load_tray_icon_image(64)
        menu = pystray.Menu(
            pystray.MenuItem(f"Abrir {APP_NAME}", self._on_tray_open, default=True),
            pystray.MenuItem(lambda _item: self._tray_status_label(), self._on_tray_status),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sair", self._on_tray_exit),
        )
        icon = pystray.Icon(APP_NAME, icon_img, APP_NAME, menu)
        self._tray_icon = icon
        icon.run_detached()

    def _on_tray_open(self, _icon: object = None, _item: object = None) -> None:
        self.after(0, self.restore_from_tray)

    def _on_tray_status(self, _icon: object = None, _item: object = None) -> None:
        self.after(0, self._show_tray_status_dialog)

    def _on_tray_exit(self, _icon: object = None, _item: object = None) -> None:
        self.after(0, self.quit_app)

    def _show_tray_status_dialog(self) -> None:
        summary = self._build_tray_summary()
        messagebox.showinfo(f"{APP_NAME} — Status dos Controles", summary, parent=self)

    def restore_from_tray(self) -> None:
        self.deiconify()
        self.lift()
        self.focus_force()

    def minimize_to_tray(self) -> None:
        self._ensure_tray_icon()
        self.withdraw()
        if self._tray_icon is not None and not self._tray_notified:
            self._tray_notified = True
            try:
                self._tray_icon.notify(  # type: ignore[attr-defined]
                    "N29XInput continua rodando na bandeja do sistema.",
                    APP_NAME,
                )
            except Exception:
                pass

    def on_window_close_button(self) -> None:
        """Handles the titlebar 'X' button: minimizes to System Tray when tray is enabled."""
        if self._enable_tray:
            self.minimize_to_tray()
        else:
            self.quit_app()

    def quit_app(self) -> None:
        """Stops all 4 controllers, restores HidHide, closes tray icon, and exits."""
        if self._monitor_job is not None:
            try:
                self.after_cancel(self._monitor_job)
            except Exception:
                pass
            self._monitor_job = None

        for slot in self._slots:
            slot.stop_emulation()

        try:
            self.hid_coordinator.release_all(raise_on_error=False)
        except Exception:
            logger.debug("Error releasing HidHideCoordinator on quit.", exc_info=True)

        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()  # type: ignore[attr-defined]
            except Exception:
                pass
            self._tray_icon = None

        self.destroy()
