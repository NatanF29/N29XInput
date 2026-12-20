"""JSON profile system, deadzone/sensitivity math, and 250 Hz threaded mapper engine."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import math
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Literal, Mapping

from src.core.input_reader import ControllerState, InputReader
from src.core.virtual_pad import AXIS_MAX, AXIS_MIN, VirtualPadState, VirtualXboxController

logger = logging.getLogger(__name__)


def resolve_profiles_dir() -> Path:
    """Resolves the bundled profiles directory for source and PyInstaller frozen builds."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / "src" / "profiles"
            if bundled.is_dir():
                return bundled
        external_dir = Path(sys.executable).resolve().parent / "profiles"
        if external_dir.is_dir():
            return external_dir
    return Path(__file__).resolve().parent.parent / "profiles"


def resolve_user_profiles_dir() -> Path:
    """Resolves the writable persistent profiles directory (adjacent to .exe when frozen)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "profiles"
    return Path(__file__).resolve().parent.parent / "profiles"


DEFAULT_PROFILES_DIR = resolve_profiles_dir()
DEFAULT_SWITCH_PRO_PROFILE_PATH = DEFAULT_PROFILES_DIR / "default_switch_pro.json"

DeadzoneMode = Literal["radial", "axial"]


class ProfileError(ValueError):
    """Raised when a JSON mapping profile is missing or malformed."""


@dataclass(frozen=True)
class NintendoLayoutConfig:
    """Controls Nintendo <-> Xbox face button layout swapping."""

    swap_ab: bool = True
    swap_xy: bool = True


@dataclass(frozen=True)
class StickConfig:
    """Deadzone, sensitivity, response curve, and axis inversion for an analog stick."""

    deadzone_mode: DeadzoneMode = "radial"
    deadzone: float = 0.08
    anti_deadzone: float = 0.0
    sensitivity: float = 1.0
    response_curve: float = 1.0
    invert_x: bool = False
    invert_y: bool = False

    def __post_init__(self) -> None:
        if self.deadzone_mode not in ("radial", "axial"):
            raise ProfileError(f"Invalid deadzone_mode '{self.deadzone_mode}'. Use 'radial' or 'axial'.")
        if not 0.0 <= self.deadzone < 0.95:
            raise ProfileError(f"deadzone must be in [0.0, 0.95), got {self.deadzone}.")
        if not 0.0 <= self.anti_deadzone < 0.95:
            raise ProfileError(f"anti_deadzone must be in [0.0, 0.95), got {self.anti_deadzone}.")
        if self.sensitivity <= 0.0:
            raise ProfileError(f"sensitivity must be > 0, got {self.sensitivity}.")
        if self.response_curve <= 0.0:
            raise ProfileError(f"response_curve must be > 0, got {self.response_curve}.")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StickConfig:
        return cls(
            deadzone_mode=str(data.get("deadzone_mode", "radial")).lower(),  # type: ignore[arg-type]
            deadzone=float(data.get("deadzone", 0.08)),
            anti_deadzone=float(data.get("anti_deadzone", 0.0)),
            sensitivity=float(data.get("sensitivity", 1.0)),
            response_curve=float(data.get("response_curve", 1.0)),
            invert_x=bool(data.get("invert_x", False)),
            invert_y=bool(data.get("invert_y", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "deadzone_mode": self.deadzone_mode,
            "deadzone": self.deadzone,
            "anti_deadzone": self.anti_deadzone,
            "sensitivity": self.sensitivity,
            "response_curve": self.response_curve,
            "invert_x": self.invert_x,
            "invert_y": self.invert_y,
        }


@dataclass(frozen=True)
class TriggerMappingConfig:
    """Maps physical digital/analog trigger sources to Xbox LT/RT."""

    left: str = "ZL"
    right: str = "ZR"
    digital_threshold: float = 0.5


@dataclass(frozen=True)
class InputProfile:
    """Serializable controller mapping profile."""

    name: str
    description: str = ""
    version: int = 1
    polling_hz: int = 250
    nintendo_layout: NintendoLayoutConfig = field(default_factory=NintendoLayoutConfig)
    button_mapping: dict[str, str] = field(default_factory=dict)
    trigger_mapping: TriggerMappingConfig = field(default_factory=TriggerMappingConfig)
    left_stick: StickConfig = field(default_factory=StickConfig)
    right_stick: StickConfig = field(default_factory=StickConfig)

    def __post_init__(self) -> None:
        if not 10 <= self.polling_hz <= 1000:
            raise ProfileError(f"polling_hz must be between 10 and 1000, got {self.polling_hz}.")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> InputProfile:
        layout_raw = data.get("nintendo_layout", {})
        triggers_raw = data.get("trigger_mapping", {})
        sticks_raw = data.get("sticks", {})
        button_map_raw = data.get("button_mapping", {})

        return cls(
            version=int(data.get("version", 1)),
            name=str(data.get("name", "Custom Profile")),
            description=str(data.get("description", "")),
            polling_hz=int(data.get("polling_hz", 250)),
            nintendo_layout=NintendoLayoutConfig(
                swap_ab=bool(layout_raw.get("swap_ab", True)),
                swap_xy=bool(layout_raw.get("swap_xy", True)),
            ),
            button_mapping={str(k).upper(): str(v).upper() for k, v in button_map_raw.items()},
            trigger_mapping=TriggerMappingConfig(
                left=str(triggers_raw.get("left", "ZL")).upper(),
                right=str(triggers_raw.get("right", "ZR")).upper(),
                digital_threshold=float(triggers_raw.get("digital_threshold", 0.5)),
            ),
            left_stick=StickConfig.from_dict(sticks_raw.get("left", {})),
            right_stick=StickConfig.from_dict(sticks_raw.get("right", {})),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "name": self.name,
            "description": self.description,
            "polling_hz": self.polling_hz,
            "nintendo_layout": {
                "swap_ab": self.nintendo_layout.swap_ab,
                "swap_xy": self.nintendo_layout.swap_xy,
            },
            "button_mapping": dict(self.button_mapping),
            "trigger_mapping": {
                "left": self.trigger_mapping.left,
                "right": self.trigger_mapping.right,
                "digital_threshold": self.trigger_mapping.digital_threshold,
            },
            "sticks": {
                "left": self.left_stick.to_dict(),
                "right": self.right_stick.to_dict(),
            },
        }

    @classmethod
    def from_json(cls, path: str | Path) -> InputProfile:
        file_path = Path(path)
        try:
            raw = json.loads(file_path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise ProfileError(f"Failed reading profile '{file_path}': {exc}") from exc
        except json.JSONDecodeError as exc:
            raise ProfileError(f"Invalid JSON in profile '{file_path}': {exc}") from exc
        if not isinstance(raw, Mapping):
            raise ProfileError(f"Profile '{file_path}' must contain a JSON object.")
        return cls.from_dict(raw)

    def to_json(self, path: str | Path) -> Path:
        file_path = Path(path)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        return file_path

    def flattened_button_mapping(self) -> dict[str, str]:
        """Returns ``button_mapping`` with any Nintendo A/B or X/Y swaps expanded explicitly."""
        expanded: dict[str, str] = {}
        for src, dst in self.button_mapping.items():
            target = dst
            if self.nintendo_layout.swap_ab:
                if target == "A":
                    target = "B"
                elif target == "B":
                    target = "A"
            if self.nintendo_layout.swap_xy:
                if target == "X":
                    target = "Y"
                elif target == "Y":
                    target = "X"
            expanded[src] = target
        return expanded

    def rebind_input(self, physical_token: str, xbox_target: str) -> InputProfile:
        """Returns a new ``InputProfile`` mapping ``physical_token`` to ``xbox_target``."""
        phys = physical_token.strip().upper()
        target = xbox_target.strip().upper()
        if not phys or not target:
            raise ProfileError("physical_token and xbox_target must not be empty.")

        new_map = self.flattened_button_mapping()
        left_trig = self.trigger_mapping.left
        right_trig = self.trigger_mapping.right

        # Avoid stale duplicate bindings from the same physical button.
        if left_trig == phys and target != "LT":
            left_trig = ""
        if right_trig == phys and target != "RT":
            right_trig = ""

        if target == "LT":
            new_map.pop(phys, None)
            left_trig = phys
        elif target == "RT":
            new_map.pop(phys, None)
            right_trig = phys
        else:
            new_map[phys] = target

        return InputProfile(
            version=self.version,
            name=self.name,
            description=self.description,
            polling_hz=self.polling_hz,
            nintendo_layout=NintendoLayoutConfig(swap_ab=False, swap_xy=False),
            button_mapping=new_map,
            trigger_mapping=TriggerMappingConfig(
                left=left_trig,
                right=right_trig,
                digital_threshold=self.trigger_mapping.digital_threshold,
            ),
            left_stick=self.left_stick,
            right_stick=self.right_stick,
        )


def load_default_switch_pro_profile() -> InputProfile:
    """Loads ``src/profiles/default_switch_pro.json``."""
    return InputProfile.from_json(DEFAULT_SWITCH_PRO_PROFILE_PATH)


def _clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def _shape_magnitude(
    normalized_mag: float,
    *,
    anti_deadzone: float,
    sensitivity: float,
    response_curve: float,
) -> float:
    if normalized_mag <= 0.0:
        return 0.0
    curved = math.pow(_clamp(normalized_mag, 0.0, 1.0), response_curve) * sensitivity
    if anti_deadzone > 0.0 and curved > 0.0:
        curved = anti_deadzone + curved * (1.0 - anti_deadzone)
    return _clamp(curved, 0.0, 1.0)


def apply_radial_deadzone(x: float, y: float, cfg: StickConfig) -> tuple[float, float]:
    """Applies smooth rescaled radial deadzone, response curve, sensitivity, and inversion."""
    if cfg.invert_x:
        x = -x
    if cfg.invert_y:
        y = -y

    mag = math.hypot(x, y)
    if mag <= cfg.deadzone or mag == 0.0:
        return 0.0, 0.0

    # Rescale radial magnitude from [deadzone, 1.0] -> [0.0, 1.0].
    rescaled = (min(mag, 1.0) - cfg.deadzone) / (1.0 - cfg.deadzone)
    shaped = _shape_magnitude(
        rescaled,
        anti_deadzone=cfg.anti_deadzone,
        sensitivity=cfg.sensitivity,
        response_curve=cfg.response_curve,
    )
    scale = shaped / mag
    return _clamp(x * scale, -1.0, 1.0), _clamp(y * scale, -1.0, 1.0)


def apply_axial_deadzone(x: float, y: float, cfg: StickConfig) -> tuple[float, float]:
    """Applies independent per-axis deadzone, response curve, sensitivity, and inversion."""
    if cfg.invert_x:
        x = -x
    if cfg.invert_y:
        y = -y

    def _shape_axis(val: float) -> float:
        abs_v = abs(val)
        if abs_v <= cfg.deadzone:
            return 0.0
        rescaled = (min(abs_v, 1.0) - cfg.deadzone) / (1.0 - cfg.deadzone)
        shaped = _shape_magnitude(
            rescaled,
            anti_deadzone=cfg.anti_deadzone,
            sensitivity=cfg.sensitivity,
            response_curve=cfg.response_curve,
        )
        return math.copysign(shaped, val)

    return _shape_axis(x), _shape_axis(y)


def transform_stick(x: float, y: float, cfg: StickConfig) -> tuple[int, int]:
    """Transforms normalized ``[-1.0, 1.0]`` stick inputs into XInput ``[-32768, 32767]`` ints."""
    if cfg.deadzone_mode == "axial":
        sx, sy = apply_axial_deadzone(x, y, cfg)
    else:
        sx, sy = apply_radial_deadzone(x, y, cfg)
    return float_to_xinput_axis(sx), float_to_xinput_axis(sy)


def float_to_xinput_axis(value: float) -> int:
    """Converts normalized ``[-1.0, 1.0]`` float to XInput axis ``[-32768, 32767]``."""
    v = _clamp(value, -1.0, 1.0)
    if v >= 0.0:
        return int(round(v * AXIS_MAX))
    return int(round(v * abs(AXIS_MIN)))


def float_to_xinput_trigger(value: float) -> int:
    """Converts normalized ``[0.0, 1.0]`` float to XInput trigger ``[0, 255]``."""
    return int(round(_clamp(value, 0.0, 1.0) * 255))


class InputMapper:
    """Translates ``ControllerState`` into ``VirtualPadState`` according to an ``InputProfile``."""

    def __init__(self, profile: InputProfile) -> None:
        self.profile = profile

    def translate(self, state: ControllerState) -> VirtualPadState:
        """Maps buttons, Nintendo A/B/X/Y swap, triggers, and deadzoned sticks."""
        pressed: set[str] = set()
        swap_ab = self.profile.nintendo_layout.swap_ab
        swap_xy = self.profile.nintendo_layout.swap_xy

        for src_btn, is_pressed in state.buttons.items():
            if not is_pressed:
                continue
            target_btn = self.profile.button_mapping.get(src_btn.upper())
            if not target_btn:
                continue

            if swap_ab:
                if target_btn == "A":
                    target_btn = "B"
                elif target_btn == "B":
                    target_btn = "A"
            if swap_xy:
                if target_btn == "X":
                    target_btn = "Y"
                elif target_btn == "Y":
                    target_btn = "X"

            pressed.add(target_btn)

        lt_val = state.left_trigger
        if self.profile.trigger_mapping.left and state.buttons.get(self.profile.trigger_mapping.left):
            lt_val = max(lt_val, 1.0)

        rt_val = state.right_trigger
        if self.profile.trigger_mapping.right and state.buttons.get(self.profile.trigger_mapping.right):
            rt_val = max(rt_val, 1.0)

        lx, ly = transform_stick(state.left_stick[0], state.left_stick[1], self.profile.left_stick)
        rx, ry = transform_stick(state.right_stick[0], state.right_stick[1], self.profile.right_stick)

        return VirtualPadState(
            pressed_buttons=frozenset(pressed),
            left_trigger=float_to_xinput_trigger(lt_val),
            right_trigger=float_to_xinput_trigger(rt_val),
            left_x=lx,
            left_y=ly,
            right_x=rx,
            right_y=ry,
        )


class BridgeEngine:
    """Runs the capture -> map -> virtual XInput loop on a dedicated high-precision thread."""

    def __init__(
        self,
        reader: InputReader,
        virtual_pad: VirtualXboxController,
        profile: InputProfile | None = None,
        *,
        on_state: Callable[[VirtualPadState], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        spin_margin_seconds: float = 0.0008,
        slot_name: str = "Slot-1",
    ) -> None:
        self.reader = reader
        self.virtual_pad = virtual_pad
        self.profile = profile or load_default_switch_pro_profile()
        self.mapper = InputMapper(self.profile)
        self.on_state = on_state
        self.on_error = on_error
        self.spin_margin_seconds = max(0.0, spin_margin_seconds)
        self.slot_name = slot_name

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._tick_count = 0
        self._last_error: Exception | None = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    @property
    def tick_count(self) -> int:
        return self._tick_count

    @property
    def last_error(self) -> Exception | None:
        return self._last_error

    def update_profile(self, profile: InputProfile) -> None:
        """Hot-swaps the active mapping profile safely while running."""
        with self._lock:
            self.profile = profile
            self.mapper = InputMapper(profile)

    def start(self) -> None:
        """Starts the reader, wires rumble forwarding, and launches the polling thread."""
        with self._lock:
            if self.is_running:
                return
            self._stop_event.clear()
            self._last_error = None
            self._tick_count = 0

            self.reader.start()
            self.virtual_pad.register_rumble_callback(self._forward_rumble)

            self._thread = threading.Thread(
                target=self._run_loop,
                name=f"N29XInput-{self.slot_name}",
                daemon=True,
            )
            self._thread.start()
            logger.info(
                "BridgeEngine started at %d Hz (profile='%s').",
                self.profile.polling_hz,
                self.profile.name,
            )

    def stop(self, *, timeout: float = 2.0) -> None:
        """Stops the polling thread, resets the virtual controller, and closes the reader."""
        with self._lock:
            self._stop_event.set()
            thread = self._thread
            self._thread = None

        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

        try:
            self.virtual_pad.register_rumble_callback(None)
            self.virtual_pad.reset(auto_update=True)
        except Exception:
            logger.debug("Failed resetting virtual_pad on BridgeEngine.stop().", exc_info=True)

        try:
            self.reader.stop()
        except Exception:
            logger.debug("Failed stopping reader on BridgeEngine.stop().", exc_info=True)

        logger.info("BridgeEngine stopped after %d tick(s).", self._tick_count)

    def _forward_rumble(self, large_motor: int, small_motor: int, _led: int) -> None:
        self.reader.set_rumble(large_motor, small_motor)

    def _run_loop(self) -> None:
        next_deadline = time.perf_counter()

        while not self._stop_event.is_set():
            mapper = self.mapper
            period = 1.0 / float(mapper.profile.polling_hz)
            try:
                raw_state = self.reader.read_state()
                mapped_state = mapper.translate(raw_state)
                self.virtual_pad.apply_state(mapped_state, auto_update=True)
                self._tick_count += 1
                if self.on_state is not None:
                    self.on_state(mapped_state)
            except Exception as exc:
                self._last_error = exc
                logger.exception("Error inside BridgeEngine loop.")
                if self.on_error is not None:
                    try:
                        self.on_error(exc)
                    except Exception:
                        pass
                break

            next_deadline += period
            now = time.perf_counter()
            remaining = next_deadline - now
            if remaining <= 0.0:
                # Re-sync deadline if a tick overran so we don't burst-spin catching up.
                next_deadline = now
                continue

            sleep_for = remaining - self.spin_margin_seconds
            if sleep_for > 0.0:
                if self._stop_event.wait(sleep_for):
                    break

            while not self._stop_event.is_set() and time.perf_counter() < next_deadline:
                time.sleep(0)

    def __enter__(self) -> BridgeEngine:
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()
