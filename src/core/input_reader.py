"""Modular input readers for Nintendo Switch Pro (HID), DirectInput/pygame, and Keyboard+Mouse."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import logging
import math
import os
import threading
import time
from typing import Any, Callable, Mapping

logger = logging.getLogger(__name__)

NINTENDO_VID = 0x057E
SWITCH_PRO_PID = 0x2009

_NINTENDO_FACE_SWAP: dict[str, str] = {
    "A": "B",
    "B": "A",
    "X": "Y",
    "Y": "X",
}


class InputReaderError(RuntimeError):
    """Raised when an input reader fails to initialize or read from its device."""


@dataclass(frozen=True)
class ControllerState:
    """Normalized intermediate controller state emitted by all ``InputReader`` implementations."""

    buttons: dict[str, bool] = field(default_factory=dict)
    left_stick: tuple[float, float] = (0.0, 0.0)
    right_stick: tuple[float, float] = (0.0, 0.0)
    left_trigger: float = 0.0
    right_trigger: float = 0.0
    source: str = "unknown"
    timestamp: float = field(default_factory=time.perf_counter)


@dataclass(frozen=True)
class GamepadDeviceDescriptor:
    """Metadata describing a detected physical gamepad."""

    backend: str
    name: str
    index: int = 0
    vendor_id: int | None = None
    product_id: int | None = None
    path: str = ""


def _clamp_float(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def swap_nintendo_face_buttons(buttons: Mapping[str, bool]) -> dict[str, bool]:
    """Converts Nintendo physical face buttons (A/B, X/Y) to Xbox positional equivalents."""
    result: dict[str, bool] = {}
    for key, pressed in buttons.items():
        mapped = _NINTENDO_FACE_SWAP.get(key, key)
        result[mapped] = bool(pressed)
    return result


def parse_switch_pro_report_0x30(
    data: bytes | bytearray | list[int],
    *,
    left_center: tuple[int, int] = (2048, 2048),
    right_center: tuple[int, int] = (2048, 2048),
    stick_span: float = 1450.0,
    swap_nintendo_layout: bool = False,
) -> ControllerState | None:
    """Parses a Nintendo Switch Pro Controller HID Report ``0x30`` packet.

    Returns ``None`` if the packet is empty, too short, or not Report ID ``0x30``.
    """
    if not data or len(data) < 12 or data[0] != 0x30:
        return None

    b3, b4, b5 = data[3], data[4], data[5]
    buttons: dict[str, bool] = {
        "Y": bool(b3 & 0x01),
        "X": bool(b3 & 0x02),
        "B": bool(b3 & 0x04),
        "A": bool(b3 & 0x08),
        "R": bool(b3 & 0x40),
        "ZR": bool(b3 & 0x80),
        "MINUS": bool(b4 & 0x01),
        "PLUS": bool(b4 & 0x02),
        "RS": bool(b4 & 0x04),
        "LS": bool(b4 & 0x08),
        "HOME": bool(b4 & 0x10),
        "CAPTURE": bool(b4 & 0x20),
        "DPAD_DOWN": bool(b5 & 0x01),
        "DPAD_UP": bool(b5 & 0x02),
        "DPAD_RIGHT": bool(b5 & 0x04),
        "DPAD_LEFT": bool(b5 & 0x08),
        "L": bool(b5 & 0x40),
        "ZL": bool(b5 & 0x80),
    }

    if swap_nintendo_layout:
        buttons = swap_nintendo_face_buttons(buttons)

    # 12-bit packed stick coordinates: X uses low 8 bits + low nibble; Y uses high nibble + high 8 bits.
    lx_raw = data[6] | ((data[7] & 0x0F) << 8)
    ly_raw = ((data[7] & 0xF0) >> 4) | (data[8] << 4)
    rx_raw = data[9] | ((data[10] & 0x0F) << 8)
    ry_raw = ((data[10] & 0xF0) >> 4) | (data[11] << 4)

    span = max(float(stick_span), 1.0)
    lx = _clamp_float((lx_raw - left_center[0]) / span, -1.0, 1.0)
    ly = _clamp_float((ly_raw - left_center[1]) / span, -1.0, 1.0)
    rx = _clamp_float((rx_raw - right_center[0]) / span, -1.0, 1.0)
    ry = _clamp_float((ry_raw - right_center[1]) / span, -1.0, 1.0)

    return ControllerState(
        buttons=buttons,
        left_stick=(lx, ly),
        right_stick=(rx, ry),
        left_trigger=1.0 if buttons["ZL"] else 0.0,
        right_trigger=1.0 if buttons["ZR"] else 0.0,
        source="switch_pro_hid",
    )


def _encode_switch_pro_rumble_pair(amplitude_0_255: int, *, low_band: bool) -> bytes:
    """Encodes a 0..255 rumble amplitude into a 4-byte Switch Pro HD rumble block."""
    amp = max(0, min(255, int(amplitude_0_255)))
    if amp == 0:
        return bytes((0x00, 0x01, 0x40, 0x40))

    # Map amplitude onto Switch Pro HD rumble encoded range (0x00..0xC8 step table).
    scaled = max(1, min(100, round((amp / 255.0) * 100)))
    hf_amp = min(0xFC, scaled * 2)
    lf_amp = min(0x7F, 0x40 + (scaled // 2))
    if low_band:
        # Emphasize low-frequency motor (~80 Hz) for Xbox large_motor.
        return bytes((0x18, 0x01, 0x28, lf_amp))
    # Emphasize high-frequency motor (~160 Hz) for Xbox small_motor.
    return bytes((0x74, hf_amp, 0x40, 0x40))


class InputReader(ABC):
    """Abstract base class for hardware and keyboard/mouse input readers."""

    @abstractmethod
    def start(self) -> None:
        """Opens the underlying input device or listener."""

    @abstractmethod
    def stop(self) -> None:
        """Stops reading and releases device handles."""

    @abstractmethod
    def read_state(self) -> ControllerState:
        """Returns the latest normalized ``ControllerState`` snapshot."""

    def set_rumble(self, large_motor: int, small_motor: int) -> None:
        """Forwards rumble motor intensities (0..255) to physical hardware if supported."""
        _ = (large_motor, small_motor)

    def __enter__(self) -> InputReader:
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()


class GamepadReader(InputReader):
    """Reads physical controllers via native ``hidapi`` (Switch Pro) or ``pygame``.

    - ``backend="auto"`` prefers native ``hidapi`` when a Switch Pro Controller
      (``057E:2009``) is detected, falling back to ``pygame`` for DirectInput/XInput
      controllers.
    - ``swap_nintendo_layout`` optionally normalizes Switch Pro face buttons
      (``A↔B``, ``X↔Y``) inside the reader; leave ``False`` when the mapper profile
      handles the swap so buttons are never inverted twice.
    """

    def __init__(
        self,
        *,
        backend: str = "auto",
        joystick_index: int = 0,
        device_path: bytes | str | None = None,
        vendor_id: int = NINTENDO_VID,
        product_id: int = SWITCH_PRO_PID,
        swap_nintendo_layout: bool = False,
        stick_span: float = 1450.0,
        hid_module: Any | None = None,
        pygame_module: Any | None = None,
    ) -> None:
        self.backend = backend.lower()
        self.joystick_index = joystick_index
        self.device_path = device_path
        self.vendor_id = vendor_id
        self.product_id = product_id
        self.swap_nintendo_layout = swap_nintendo_layout
        self.stick_span = stick_span

        self._hid_module = hid_module
        self._pygame_module = pygame_module

        self._active_backend: str | None = None
        self._hid_dev: Any | None = None
        self._pg_joystick: Any | None = None
        self._last_state = ControllerState(source="gamepad")
        self._left_center: tuple[int, int] = (2048, 2048)
        self._right_center: tuple[int, int] = (2048, 2048)
        self._calibrated = False
        self._packet_counter = 0
        self._last_rumble_sent = 0.0
        self._lock = threading.RLock()

    @staticmethod
    def list_devices(
        *,
        hid_module: Any | None = None,
        pygame_module: Any | None = None,
    ) -> list[GamepadDeviceDescriptor]:
        """Enumerates detected Switch Pro HID devices and pygame joysticks."""
        found: list[GamepadDeviceDescriptor] = []

        try:
            hid_mod = hid_module or __import__("hid")
            for info in hid_mod.enumerate(NINTENDO_VID, SWITCH_PRO_PID):
                raw_path = info.get("path", b"")
                path_str = (
                    raw_path.decode("utf-8", errors="replace")
                    if isinstance(raw_path, (bytes, bytearray))
                    else str(raw_path)
                )
                found.append(
                    GamepadDeviceDescriptor(
                        backend="hidapi",
                        name=str(info.get("product_string") or "Nintendo Switch Pro Controller"),
                        vendor_id=info.get("vendor_id"),
                        product_id=info.get("product_id"),
                        path=path_str,
                    )
                )
        except Exception:
            logger.debug("hidapi device enumeration unavailable.", exc_info=True)

        try:
            pg = pygame_module or _import_pygame()
            pg.joystick.init()
            for idx in range(pg.joystick.get_count()):
                joy = pg.joystick.Joystick(idx)
                found.append(
                    GamepadDeviceDescriptor(
                        backend="pygame",
                        name=joy.get_name(),
                        index=idx,
                    )
                )
        except Exception:
            logger.debug("pygame joystick enumeration unavailable.", exc_info=True)

        return found

    def start(self) -> None:
        with self._lock:
            if self._active_backend is not None:
                return

            if self.backend == "hidapi":
                self._start_hidapi()
            elif self.backend == "pygame":
                self._start_pygame()
            elif self.backend == "auto":
                try:
                    self._start_hidapi()
                except InputReaderError:
                    self._start_pygame()
            else:
                raise ValueError(f"Unsupported GamepadReader backend: {self.backend}")

    def stop(self) -> None:
        with self._lock:
            if self._hid_dev is not None:
                try:
                    self.set_rumble(0, 0)
                except Exception:
                    pass
                try:
                    self._hid_dev.close()
                except Exception:
                    logger.debug("Failed closing HID device cleanly.", exc_info=True)
                self._hid_dev = None

            if self._pg_joystick is not None:
                try:
                    self._pg_joystick.quit()
                except Exception:
                    logger.debug("Failed quitting pygame joystick.", exc_info=True)
                self._pg_joystick = None

            self._active_backend = None
            self._calibrated = False

    def read_state(self) -> ControllerState:
        with self._lock:
            if self._active_backend == "hidapi":
                return self._read_hidapi()
            if self._active_backend == "pygame":
                return self._read_pygame()
            raise InputReaderError("GamepadReader is not started. Call start() first.")

    def set_rumble(self, large_motor: int, small_motor: int) -> None:
        with self._lock:
            if self._active_backend == "hidapi" and self._hid_dev is not None:
                now = time.perf_counter()
                if (large_motor or small_motor) and (now - self._last_rumble_sent) < 0.015:
                    return
                self._last_rumble_sent = now
                self._packet_counter = (self._packet_counter + 1) & 0x0F
                left_block = _encode_switch_pro_rumble_pair(large_motor, low_band=True)
                right_block = _encode_switch_pro_rumble_pair(small_motor, low_band=False)
                packet = bytes((0x10, self._packet_counter)) + left_block + right_block
                try:
                    self._hid_dev.write(packet)
                except Exception:
                    logger.debug("Failed writing Switch Pro rumble packet.", exc_info=True)

            elif self._active_backend == "pygame" and self._pg_joystick is not None:
                low = max(0.0, min(1.0, large_motor / 255.0))
                high = max(0.0, min(1.0, small_motor / 255.0))
                try:
                    if hasattr(self._pg_joystick, "rumble"):
                        self._pg_joystick.rumble(low, high, 250)
                except Exception:
                    logger.debug("pygame rumble not supported by controller.", exc_info=True)

    def _start_hidapi(self) -> None:
        try:
            hid_mod = self._hid_module or __import__("hid")
        except ImportError as exc:
            raise InputReaderError("hidapi ('hid') is not installed.") from exc

        try:
            dev = hid_mod.device()
            if self.device_path is not None:
                raw_path = (
                    self.device_path.encode("utf-8")
                    if isinstance(self.device_path, str)
                    else self.device_path
                )
                dev.open_path(raw_path)
            else:
                dev.open(self.vendor_id, self.product_id)

            if hasattr(dev, "set_nonblocking"):
                dev.set_nonblocking(True)

            self._hid_dev = dev
            self._initialize_switch_pro_hid(dev)
            self._active_backend = "hidapi"
            self._last_state = ControllerState(source="switch_pro_hid")
            logger.info("GamepadReader started with hidapi (VID=0x%04X, PID=0x%04X).", self.vendor_id, self.product_id)
        except Exception as exc:
            if self._hid_dev is not None:
                try:
                    self._hid_dev.close()
                except Exception:
                    pass
                self._hid_dev = None
            raise InputReaderError(f"Failed opening Switch Pro HID device: {exc}") from exc

    def _initialize_switch_pro_hid(self, dev: Any) -> None:
        """Sends USB handshake and enables Standard Full Input Report mode (0x30) + rumble."""
        # USB Pro Controller initialization commands (no-op/ignored over Bluetooth if unsupported).
        for usb_cmd in (bytes((0x80, 0x02)), bytes((0x80, 0x04))):
            try:
                dev.write(usb_cmd)
            except Exception:
                break

        # Subcommand 0x03 -> 0x30: Standard full input report mode.
        self._send_switch_subcommand(dev, 0x03, bytes((0x30,)))
        # Subcommand 0x48 -> 0x01: Enable vibration.
        self._send_switch_subcommand(dev, 0x48, bytes((0x01,)))

    def _send_switch_subcommand(self, dev: Any, subcommand: int, payload: bytes) -> None:
        self._packet_counter = (self._packet_counter + 1) & 0x0F
        neutral_rumble = bytes((0x00, 0x01, 0x40, 0x40, 0x00, 0x01, 0x40, 0x40))
        packet = bytes((0x01, self._packet_counter)) + neutral_rumble + bytes((subcommand,)) + payload
        try:
            dev.write(packet)
        except Exception:
            logger.debug("Switch Pro subcommand 0x%02X failed.", subcommand, exc_info=True)

    def _read_hidapi(self) -> ControllerState:
        assert self._hid_dev is not None
        latest_packet: list[int] | bytes | None = None

        # Drain queued HID reports to always act on the freshest controller frame (minimum latency).
        while True:
            try:
                report = self._hid_dev.read(64)
            except Exception as exc:
                raise InputReaderError(f"Error reading HID report: {exc}") from exc
            if not report:
                break
            if report[0] == 0x30 and len(report) >= 12:
                latest_packet = report

        if latest_packet is None:
            return self._last_state

        if not self._calibrated:
            lx_raw = latest_packet[6] | ((latest_packet[7] & 0x0F) << 8)
            ly_raw = ((latest_packet[7] & 0xF0) >> 4) | (latest_packet[8] << 4)
            rx_raw = latest_packet[9] | ((latest_packet[10] & 0x0F) << 8)
            ry_raw = ((latest_packet[10] & 0xF0) >> 4) | (latest_packet[11] << 4)
            # Auto-center only if sticks are resting near nominal center.
            if 1500 <= lx_raw <= 2600 and 1500 <= ly_raw <= 2600:
                self._left_center = (lx_raw, ly_raw)
            if 1500 <= rx_raw <= 2600 and 1500 <= ry_raw <= 2600:
                self._right_center = (rx_raw, ry_raw)
            self._calibrated = True

        parsed = parse_switch_pro_report_0x30(
            latest_packet,
            left_center=self._left_center,
            right_center=self._right_center,
            stick_span=self.stick_span,
            swap_nintendo_layout=self.swap_nintendo_layout,
        )
        if parsed is not None:
            self._last_state = parsed
        return self._last_state

    def _start_pygame(self) -> None:
        pg = self._pygame_module or _import_pygame()
        try:
            pg.joystick.init()
            count = pg.joystick.get_count()
            if count <= self.joystick_index:
                raise InputReaderError(
                    f"No pygame joystick available at index {self.joystick_index} (found {count})."
                )
            joy = pg.joystick.Joystick(self.joystick_index)
            joy.init()
            self._pg_joystick = joy
            self._active_backend = "pygame"
            self._last_state = ControllerState(source="pygame")
            logger.info("GamepadReader started with pygame: %s", joy.get_name())
        except InputReaderError:
            raise
        except Exception as exc:
            raise InputReaderError(f"Failed initializing pygame joystick: {exc}") from exc

    def _read_pygame(self) -> ControllerState:
        assert self._pg_joystick is not None
        pg = self._pygame_module or _import_pygame()
        pg.event.pump()

        joy = self._pg_joystick
        num_axes = joy.get_numaxes()
        num_buttons = joy.get_numbuttons()
        num_hats = joy.get_numhats()

        lx = _clamp_float(joy.get_axis(0), -1.0, 1.0) if num_axes > 0 else 0.0
        ly = _clamp_float(-joy.get_axis(1), -1.0, 1.0) if num_axes > 1 else 0.0
        rx = _clamp_float(joy.get_axis(2), -1.0, 1.0) if num_axes > 2 else 0.0
        ry = _clamp_float(-joy.get_axis(3), -1.0, 1.0) if num_axes > 3 else 0.0

        # Many SDL/DirectInput controllers expose LT/RT on axes 4 and 5 in [-1.0, 1.0].
        lt = _clamp_float((joy.get_axis(4) + 1.0) * 0.5, 0.0, 1.0) if num_axes > 4 else 0.0
        rt = _clamp_float((joy.get_axis(5) + 1.0) * 0.5, 0.0, 1.0) if num_axes > 5 else 0.0

        raw_buttons = [bool(joy.get_button(i)) for i in range(num_buttons)]
        button_names = ("A", "B", "X", "Y", "L", "R", "MINUS", "PLUS", "LS", "RS", "HOME", "CAPTURE")
        buttons: dict[str, bool] = {}
        for idx, name in enumerate(button_names):
            if idx < len(raw_buttons):
                buttons[name] = raw_buttons[idx]
        for idx in range(len(button_names), len(raw_buttons)):
            buttons[f"BTN_{idx}"] = raw_buttons[idx]

        if num_hats > 0:
            hx, hy = joy.get_hat(0)
            buttons["DPAD_LEFT"] = hx < 0
            buttons["DPAD_RIGHT"] = hx > 0
            buttons["DPAD_UP"] = hy > 0
            buttons["DPAD_DOWN"] = hy < 0

        if self.swap_nintendo_layout:
            buttons = swap_nintendo_face_buttons(buttons)

        self._last_state = ControllerState(
            buttons=buttons,
            left_stick=(lx, ly),
            right_stick=(rx, ry),
            left_trigger=lt,
            right_trigger=rt,
            source="pygame",
        )
        return self._last_state


def _import_pygame() -> Any:
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    try:
        import pygame
    except ImportError as exc:
        raise InputReaderError("pygame is not installed. Run 'pip install -r requirements.txt'.") from exc
    if not pygame.get_init():
        pygame.init()
    return pygame


@dataclass(frozen=True)
class KeyboardMouseConfig:
    """Key and mouse bindings for ``KeyboardMouseReader``."""

    button_bindings: Mapping[str, str] = field(
        default_factory=lambda: {
            "space": "A",
            "shift": "B",
            "shift_l": "B",
            "shift_r": "B",
            "e": "X",
            "r": "Y",
            "q": "L",
            "tab": "R",
            "c": "ZL",
            "v": "ZR",
            "f": "LS",
            "ctrl_l": "RS",
            "enter": "PLUS",
            "backspace": "MINUS",
            "esc": "HOME",
            "1": "DPAD_UP",
            "2": "DPAD_DOWN",
            "3": "DPAD_LEFT",
            "4": "DPAD_RIGHT",
        }
    )
    left_stick_up: str = "w"
    left_stick_down: str = "s"
    left_stick_left: str = "a"
    left_stick_right: str = "d"
    right_stick_up: str = "up"
    right_stick_down: str = "down"
    right_stick_left: str = "left"
    right_stick_right: str = "right"
    enable_mouse: bool = True
    mouse_sensitivity: float = 0.035
    mouse_decay: float = 0.65
    mouse_left_button: str = "ZR"
    mouse_right_button: str = "ZL"


class KeyboardMouseReader(InputReader):
    """Captures keyboard and optional mouse movement via ``pynput`` into ``ControllerState``."""

    def __init__(
        self,
        config: KeyboardMouseConfig | None = None,
        *,
        pynput_module: Any | None = None,
    ) -> None:
        self.config = config or KeyboardMouseConfig()
        self._pynput_module = pynput_module
        self._pressed_keys: set[str] = set()
        self._pressed_mouse: set[str] = set()
        self._mouse_dx = 0.0
        self._mouse_dy = 0.0
        self._last_mouse_pos: tuple[float, float] | None = None
        self._mouse_stick = [0.0, 0.0]
        self._lock = threading.RLock()
        self._kb_listener: Any | None = None
        self._mouse_listener: Any | None = None
        self._running = False

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            pynput_mod = self._pynput_module or self._import_pynput()
            self._kb_listener = pynput_mod.keyboard.Listener(
                on_press=self._on_key_press,
                on_release=self._on_key_release,
            )
            self._kb_listener.start()

            if self.config.enable_mouse:
                self._mouse_listener = pynput_mod.mouse.Listener(
                    on_move=self._on_mouse_move,
                    on_click=self._on_mouse_click,
                )
                self._mouse_listener.start()

            self._running = True
            logger.info("KeyboardMouseReader started (enable_mouse=%s).", self.config.enable_mouse)

    def stop(self) -> None:
        with self._lock:
            for listener in (self._kb_listener, self._mouse_listener):
                if listener is not None:
                    try:
                        listener.stop()
                    except Exception:
                        logger.debug("Failed stopping pynput listener.", exc_info=True)
            self._kb_listener = None
            self._mouse_listener = None
            self._pressed_keys.clear()
            self._pressed_mouse.clear()
            self._mouse_dx = 0.0
            self._mouse_dy = 0.0
            self._last_mouse_pos = None
            self._mouse_stick = [0.0, 0.0]
            self._running = False

    @staticmethod
    def _import_pynput() -> Any:
        try:
            import pynput
        except ImportError as exc:
            raise InputReaderError("pynput is not installed. Run 'pip install -r requirements.txt'.") from exc
        return pynput

    @staticmethod
    def _normalize_key(key: Any) -> str:
        char = getattr(key, "char", None)
        if isinstance(char, str) and char:
            return char.lower()
        name = getattr(key, "name", None)
        if isinstance(name, str) and name:
            return name.lower()
        return str(key).replace("Key.", "").strip("'").lower()

    def _on_key_press(self, key: Any) -> None:
        token = self._normalize_key(key)
        with self._lock:
            self._pressed_keys.add(token)

    def _on_key_release(self, key: Any) -> None:
        token = self._normalize_key(key)
        with self._lock:
            self._pressed_keys.discard(token)

    def _on_mouse_move(self, x: float, y: float) -> None:
        with self._lock:
            if self._last_mouse_pos is None:
                self._last_mouse_pos = (x, y)
                return
            px, py = self._last_mouse_pos
            self._mouse_dx += x - px
            # Screen Y grows downward; stick +Y points upward.
            self._mouse_dy += py - y
            self._last_mouse_pos = (x, y)

    def _on_mouse_click(self, _x: float, _y: float, button: Any, pressed: bool) -> None:
        btn_name = getattr(button, "name", str(button)).lower()
        with self._lock:
            if pressed:
                self._pressed_mouse.add(btn_name)
            else:
                self._pressed_mouse.discard(btn_name)

    def inject_key(self, key_name: str, pressed: bool) -> None:
        """Programmatic helper for testing or UI virtual key injection."""
        token = key_name.strip().lower()
        with self._lock:
            if pressed:
                self._pressed_keys.add(token)
            else:
                self._pressed_keys.discard(token)

    def inject_mouse_delta(self, dx: float, dy: float) -> None:
        """Programmatic helper for testing mouse-to-right-stick movement."""
        with self._lock:
            self._mouse_dx += dx
            self._mouse_dy += dy

    def read_state(self) -> ControllerState:
        with self._lock:
            keys = set(self._pressed_keys)
            mouse_btns = set(self._pressed_mouse)

            # Left stick from WASD (normalized diagonally).
            lx = float(self.config.left_stick_right in keys) - float(
                self.config.left_stick_left in keys
            )
            ly = float(self.config.left_stick_up in keys) - float(
                self.config.left_stick_down in keys
            )
            l_mag = math.hypot(lx, ly)
            if l_mag > 1.0:
                lx /= l_mag
                ly /= l_mag

            # Right stick from arrow keys + mouse delta.
            rx = float(self.config.right_stick_right in keys) - float(
                self.config.right_stick_left in keys
            )
            ry = float(self.config.right_stick_up in keys) - float(
                self.config.right_stick_down in keys
            )

            if self.config.enable_mouse:
                self._mouse_stick[0] = _clamp_float(
                    self._mouse_stick[0] * self.config.mouse_decay
                    + self._mouse_dx * self.config.mouse_sensitivity,
                    -1.0,
                    1.0,
                )
                self._mouse_stick[1] = _clamp_float(
                    self._mouse_stick[1] * self.config.mouse_decay
                    + self._mouse_dy * self.config.mouse_sensitivity,
                    -1.0,
                    1.0,
                )
                self._mouse_dx = 0.0
                self._mouse_dy = 0.0
                rx = _clamp_float(rx + self._mouse_stick[0], -1.0, 1.0)
                ry = _clamp_float(ry + self._mouse_stick[1], -1.0, 1.0)

            buttons: dict[str, bool] = {}
            for key_name, btn_name in self.config.button_bindings.items():
                if key_name in keys:
                    buttons[btn_name] = True
                else:
                    buttons.setdefault(btn_name, False)

            if self.config.enable_mouse:
                if "left" in mouse_btns and self.config.mouse_left_button:
                    buttons[self.config.mouse_left_button] = True
                if "right" in mouse_btns and self.config.mouse_right_button:
                    buttons[self.config.mouse_right_button] = True

            lt = 1.0 if buttons.get("ZL") else 0.0
            rt = 1.0 if buttons.get("ZR") else 0.0

            return ControllerState(
                buttons=buttons,
                left_stick=(lx, ly),
                right_stick=(rx, ry),
                left_trigger=lt,
                right_trigger=rt,
                source="keyboard_mouse",
            )


class CompositeInputReader(InputReader):
    """Combines a primary reader (e.g., Gamepad) with an optional secondary reader (e.g., KBM)."""

    def __init__(self, primary: InputReader, secondary: InputReader | None = None) -> None:
        self.primary = primary
        self.secondary = secondary

    def start(self) -> None:
        self.primary.start()
        if self.secondary is not None:
            self.secondary.start()

    def stop(self) -> None:
        try:
            self.primary.stop()
        finally:
            if self.secondary is not None:
                self.secondary.stop()

    def set_rumble(self, large_motor: int, small_motor: int) -> None:
        self.primary.set_rumble(large_motor, small_motor)

    def read_state(self) -> ControllerState:
        base = self.primary.read_state()
        if self.secondary is None:
            return base

        extra = self.secondary.read_state()
        merged_buttons = dict(base.buttons)
        for btn, pressed in extra.buttons.items():
            if pressed:
                merged_buttons[btn] = True

        lx = _clamp_float(base.left_stick[0] + extra.left_stick[0], -1.0, 1.0)
        ly = _clamp_float(base.left_stick[1] + extra.left_stick[1], -1.0, 1.0)
        rx = _clamp_float(base.right_stick[0] + extra.right_stick[0], -1.0, 1.0)
        ry = _clamp_float(base.right_stick[1] + extra.right_stick[1], -1.0, 1.0)
        lt = max(base.left_trigger, extra.left_trigger)
        rt = max(base.right_trigger, extra.right_trigger)

        return ControllerState(
            buttons=merged_buttons,
            left_stick=(lx, ly),
            right_stick=(rx, ry),
            left_trigger=lt,
            right_trigger=rt,
            source=f"{base.source}+{extra.source}",
        )
