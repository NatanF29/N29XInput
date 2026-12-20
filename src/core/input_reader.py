"""Modular input readers for Nintendo Switch Pro/Joy-Con (HID), PS3/PS4, and DirectInput controllers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import logging
import os
import threading
import time
from typing import Any, Mapping

logger = logging.getLogger(__name__)

NINTENDO_VID = 0x057E
SWITCH_PRO_PID = 0x2009
JOYCON_L_PID = 0x2006
JOYCON_R_PID = 0x2007
SWITCH_SNES_PID = 0x2017
SWITCH_N64_PID = 0x2019

NINTENDO_HID_PIDS: dict[int, str] = {
    SWITCH_PRO_PID: "Nintendo Switch Pro Controller",
    JOYCON_L_PID: "Nintendo Joy-Con (L)",
    JOYCON_R_PID: "Nintendo Joy-Con (R)",
    SWITCH_SNES_PID: "Nintendo Switch SNES Controller",
    SWITCH_N64_PID: "Nintendo Switch N64 Controller",
}

SONY_VID = 0x054C
PS4_PIDS: frozenset[int] = frozenset({0x05C4, 0x09CC, 0x0BA0})
PS3_PIDS: frozenset[int] = frozenset({0x0268})

_XBOX_FILTER_TOKENS: tuple[str, ...] = (
    "xbox 360",
    "x-box 360",
    "xbox one",
    "xbox series",
    "xbox wireless",
    "xinput",
    "vigem",
)

_NINTENDO_FACE_SWAP: dict[str, str] = {
    "A": "B",
    "B": "A",
    "X": "Y",
    "Y": "X",
}

# Serialize all pygame / SDL calls safely across up to 4 concurrent reader threads.
_PYGAME_LOCK = threading.RLock()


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
    family: str = "generic"


def _clamp_float(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def is_xbox_device_name(name: str) -> bool:
    """Returns True if a controller name belongs to a native or virtual Xbox/XInput device."""
    lowered = name.strip().lower()
    return any(token in lowered for token in _XBOX_FILTER_TOKENS)


def infer_controller_family(
    name: str,
    vendor_id: int | None = None,
    product_id: int | None = None,
) -> str:
    """Infers controller family (``switch_pro``, ``joycon_l``, ``joycon_r``, ``ps4``, ``ps3``, ``generic``)."""
    if vendor_id == NINTENDO_VID:
        if product_id == JOYCON_L_PID:
            return "joycon_l"
        if product_id == JOYCON_R_PID:
            return "joycon_r"
        return "switch_pro"
    if vendor_id == SONY_VID:
        if product_id in PS3_PIDS:
            return "ps3"
        return "ps4"

    lowered = name.strip().lower()
    if "joy-con (l)" in lowered or "joycon (l)" in lowered:
        return "joycon_l"
    if "joy-con (r)" in lowered or "joycon (r)" in lowered:
        return "joycon_r"
    if any(tok in lowered for tok in ("pro controller", "switch", "nintendo", "joy-con")):
        return "switch_pro"
    if any(tok in lowered for tok in ("ps4", "dualshock 4", "dualsense", "wireless controller")):
        return "ps4"
    if any(tok in lowered for tok in ("ps3", "dualshock 3", "sixaxis", "playstation(r)3")):
        return "ps3"
    return "generic"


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
    """Parses a Nintendo Switch Pro / Joy-Con HID Report ``0x30`` packet.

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

    scaled = max(1, min(100, round((amp / 255.0) * 100)))
    hf_amp = min(0xFC, scaled * 2)
    lf_amp = min(0x7F, 0x40 + (scaled // 2))
    if low_band:
        return bytes((0x18, 0x01, 0x28, lf_amp))
    return bytes((0x74, hf_amp, 0x40, 0x40))


class InputReader(ABC):
    """Abstract base class for physical controller input readers."""

    @abstractmethod
    def start(self) -> None:
        """Opens the underlying input device."""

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
    """Reads physical controllers via native ``hidapi`` (Switch Pro/Joy-Con) or ``pygame`` (PS3/PS4/DirectInput).

    - ``backend="auto"`` prefers native ``hidapi`` for Nintendo Switch HID devices,
      falling back to ``pygame`` for PS3, PS4, and generic USB DirectInput controllers.
    - ``swap_nintendo_layout`` optionally normalizes Switch face buttons inside the reader;
      leave ``False`` when the JSON profile handles Nintendo layout swapping.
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
        self._lt_axis_active = False
        self._rt_axis_active = False
        self._lock = threading.RLock()

    @staticmethod
    def list_devices(
        *,
        hid_module: Any | None = None,
        pygame_module: Any | None = None,
        include_xbox: bool = False,
    ) -> list[GamepadDeviceDescriptor]:
        """Enumerates Nintendo Switch HID devices and non-Xbox pygame controllers."""
        found: list[GamepadDeviceDescriptor] = []
        seen_hid_paths: set[str] = set()

        try:
            hid_mod = hid_module or __import__("hid")
            for pid, default_name in NINTENDO_HID_PIDS.items():
                for info in hid_mod.enumerate(NINTENDO_VID, pid):
                    raw_path = info.get("path", b"")
                    path_str = (
                        raw_path.decode("utf-8", errors="replace")
                        if isinstance(raw_path, (bytes, bytearray))
                        else str(raw_path)
                    )
                    if path_str in seen_hid_paths:
                        continue
                    seen_hid_paths.add(path_str)
                    name = str(info.get("product_string") or default_name)
                    found.append(
                        GamepadDeviceDescriptor(
                            backend="hidapi",
                            name=name,
                            vendor_id=info.get("vendor_id", NINTENDO_VID),
                            product_id=info.get("product_id", pid),
                            path=path_str,
                            family=infer_controller_family(name, NINTENDO_VID, pid),
                        )
                    )
        except Exception:
            logger.debug("hidapi device enumeration unavailable.", exc_info=True)

        try:
            with _PYGAME_LOCK:
                pg = pygame_module or _import_pygame(refresh_joysticks=True)
                pg.joystick.init()
                count = pg.joystick.get_count()
                for idx in range(count):
                    joy = pg.joystick.Joystick(idx)
                    name = str(joy.get_name() or f"USB Gamepad #{idx}")
                    if not include_xbox and is_xbox_device_name(name):
                        continue
                    family = infer_controller_family(name)
                    # Avoid listing Switch Pro twice when hidapi already surfaced it cleanly.
                    if family == "switch_pro" and any(d.family == "switch_pro" for d in found):
                        continue
                    found.append(
                        GamepadDeviceDescriptor(
                            backend="pygame",
                            name=name,
                            index=idx,
                            family=family,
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
                    with _PYGAME_LOCK:
                        self._pg_joystick.quit()
                except Exception:
                    logger.debug("Failed quitting pygame joystick.", exc_info=True)
                self._pg_joystick = None

            self._active_backend = None
            self._calibrated = False
            self._lt_axis_active = False
            self._rt_axis_active = False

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
                    with _PYGAME_LOCK:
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
            logger.info(
                "GamepadReader started with hidapi (VID=0x%04X, PID=0x%04X).",
                self.vendor_id,
                self.product_id,
            )
        except Exception as exc:
            if self._hid_dev is not None:
                try:
                    self._hid_dev.close()
                except Exception:
                    pass
                self._hid_dev = None
            raise InputReaderError(f"Failed opening Switch HID device: {exc}") from exc

    def _initialize_switch_pro_hid(self, dev: Any) -> None:
        """Sends USB handshake and enables Standard Full Input Report mode (0x30) + rumble."""
        for usb_cmd in (bytes((0x80, 0x02)), bytes((0x80, 0x04))):
            try:
                dev.write(usb_cmd)
            except Exception:
                break

        self._send_switch_subcommand(dev, 0x03, bytes((0x30,)))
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
        with _PYGAME_LOCK:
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
                self._lt_axis_active = False
                self._rt_axis_active = False
                self._last_state = ControllerState(source="pygame")
                logger.info("GamepadReader started with pygame: %s", joy.get_name())
            except InputReaderError:
                raise
            except Exception as exc:
                raise InputReaderError(f"Failed initializing pygame joystick: {exc}") from exc

    def _read_pygame(self) -> ControllerState:
        assert self._pg_joystick is not None
        with _PYGAME_LOCK:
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

            lt = 0.0
            if num_axes > 4:
                raw_lt = float(joy.get_axis(4))
                if raw_lt < -0.25 or abs(raw_lt) > 0.25:
                    self._lt_axis_active = True
                if self._lt_axis_active:
                    lt = _clamp_float((raw_lt + 1.0) * 0.5, 0.0, 1.0)

            rt = 0.0
            if num_axes > 5:
                raw_rt = float(joy.get_axis(5))
                if raw_rt < -0.25 or abs(raw_rt) > 0.25:
                    self._rt_axis_active = True
                if self._rt_axis_active:
                    rt = _clamp_float((raw_rt + 1.0) * 0.5, 0.0, 1.0)

            buttons: dict[str, bool] = {
                f"BTN_{idx}": bool(joy.get_button(idx)) for idx in range(num_buttons)
            }

            if num_hats > 0:
                hx, hy = joy.get_hat(0)
                buttons["DPAD_LEFT"] = hx < 0
                buttons["DPAD_RIGHT"] = hx > 0
                buttons["DPAD_UP"] = hy > 0
                buttons["DPAD_DOWN"] = hy < 0

            if lt > 0.5:
                buttons["ANALOG_LT"] = True
            if rt > 0.5:
                buttons["ANALOG_RT"] = True

        self._last_state = ControllerState(
            buttons=buttons,
            left_stick=(lx, ly),
            right_stick=(rx, ry),
            left_trigger=lt,
            right_trigger=rt,
            source="pygame",
        )
        return self._last_state


def _import_pygame(*, refresh_joysticks: bool = False) -> Any:
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    try:
        import pygame
    except ImportError as exc:
        raise InputReaderError("pygame is not installed. Run 'pip install -r requirements.txt'.") from exc
    if not pygame.get_init():
        pygame.init()
    if refresh_joysticks:
        # Pump events so newly plugged/unplugged USB/BT controllers update SDL's count.
        pygame.joystick.init()
        pygame.event.pump()
    return pygame
