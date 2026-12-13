"""Virtual Xbox 360 (XInput) controller wrapper powered by ViGEmBus / vgamepad."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import threading
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

AXIS_MIN = -32768
AXIS_MAX = 32767
TRIGGER_MIN = 0
TRIGGER_MAX = 255

CANONICAL_BUTTONS: tuple[str, ...] = (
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

_BUTTON_ENUM_NAMES: dict[str, str] = {
    "A": "XUSB_GAMEPAD_A",
    "B": "XUSB_GAMEPAD_B",
    "X": "XUSB_GAMEPAD_X",
    "Y": "XUSB_GAMEPAD_Y",
    "LB": "XUSB_GAMEPAD_LEFT_SHOULDER",
    "RB": "XUSB_GAMEPAD_RIGHT_SHOULDER",
    "BACK": "XUSB_GAMEPAD_BACK",
    "START": "XUSB_GAMEPAD_START",
    "GUIDE": "XUSB_GAMEPAD_GUIDE",
    "LS": "XUSB_GAMEPAD_LEFT_THUMB",
    "RS": "XUSB_GAMEPAD_RIGHT_THUMB",
    "DPAD_UP": "XUSB_GAMEPAD_DPAD_UP",
    "DPAD_DOWN": "XUSB_GAMEPAD_DPAD_DOWN",
    "DPAD_LEFT": "XUSB_GAMEPAD_DPAD_LEFT",
    "DPAD_RIGHT": "XUSB_GAMEPAD_DPAD_RIGHT",
}

RumbleCallback = Callable[[int, int, int], None]


class VirtualGamepadError(RuntimeError):
    """Raised when the virtual Xbox 360 controller cannot be initialized or updated."""


@dataclass(frozen=True)
class VirtualPadState:
    """Complete snapshot of a virtual Xbox 360 controller frame."""

    pressed_buttons: frozenset[str] = field(default_factory=frozenset)
    left_trigger: int = 0
    right_trigger: int = 0
    left_x: int = 0
    left_y: int = 0
    right_x: int = 0
    right_y: int = 0


def clamp_int(value: int, low: int, high: int) -> int:
    """Clamps an integer cleanly within ``[low, high]``."""
    iv = int(value)
    if iv < low:
        return low
    if iv > high:
        return high
    return iv


def _load_vgamepad() -> Any:
    """Imports ``vgamepad`` lazily with an actionable error message on failure."""
    try:
        import vgamepad as vg
    except ImportError as exc:
        raise VirtualGamepadError(
            "The 'vgamepad' package is not installed. Run 'pip install -r requirements.txt'."
        ) from exc
    return vg


class VirtualXboxController:
    """High-level thread-safe wrapper around ``vgamepad.VX360Gamepad``.

    Supports:
    - Differential button state updates using canonical Xbox button names.
    - Analog triggers clamped to ``0..255``.
    - Left/right thumbstick axes clamped to ``-32768..32767``.
    - Force-feedback (rumble) & LED notification callback forwarding.
    """

    def __init__(
        self,
        *,
        gamepad: Any | None = None,
        button_enum: Any | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._pressed_buttons: set[str] = set()
        self._rumble_callback: RumbleCallback | None = None
        self._notification_registered = False
        self._closed = False

        if gamepad is not None:
            self._gamepad = gamepad
            self._button_enum = button_enum or self._resolve_button_enum(None)
        else:
            vg = _load_vgamepad()
            try:
                self._gamepad = vg.VX360Gamepad()
            except Exception as exc:
                raise VirtualGamepadError(
                    "Failed creating VX360Gamepad. Ensure the ViGEmBus driver is installed "
                    "(run scripts/setup_drivers.ps1)."
                ) from exc
            self._button_enum = button_enum or vg.XUSB_BUTTON

        self._button_map = self._build_button_map(self._button_enum)

    @staticmethod
    def _resolve_button_enum(button_enum: Any | None) -> Any:
        if button_enum is not None:
            return button_enum
        try:
            vg = _load_vgamepad()
            return vg.XUSB_BUTTON
        except VirtualGamepadError:
            # Fallback enum-like mapping for pure unit tests with mocked gamepads.
            class _FallbackButton:
                XUSB_GAMEPAD_DPAD_UP = 0x0001
                XUSB_GAMEPAD_DPAD_DOWN = 0x0002
                XUSB_GAMEPAD_DPAD_LEFT = 0x0004
                XUSB_GAMEPAD_DPAD_RIGHT = 0x0008
                XUSB_GAMEPAD_START = 0x0010
                XUSB_GAMEPAD_BACK = 0x0020
                XUSB_GAMEPAD_LEFT_THUMB = 0x0040
                XUSB_GAMEPAD_RIGHT_THUMB = 0x0080
                XUSB_GAMEPAD_LEFT_SHOULDER = 0x0100
                XUSB_GAMEPAD_RIGHT_SHOULDER = 0x0200
                XUSB_GAMEPAD_GUIDE = 0x0400
                XUSB_GAMEPAD_A = 0x1000
                XUSB_GAMEPAD_B = 0x2000
                XUSB_GAMEPAD_X = 0x4000
                XUSB_GAMEPAD_Y = 0x8000

            return _FallbackButton

    @staticmethod
    def _build_button_map(button_enum: Any) -> dict[str, Any]:
        return {
            canonical: getattr(button_enum, enum_name)
            for canonical, enum_name in _BUTTON_ENUM_NAMES.items()
            if hasattr(button_enum, enum_name)
        }

    def _resolve_button_flag(self, button: str) -> tuple[str, Any]:
        key = button.strip().upper()
        if key not in self._button_map:
            raise ValueError(
                f"Unknown Xbox button '{button}'. Valid buttons: {', '.join(CANONICAL_BUTTONS)}"
            )
        return key, self._button_map[key]

    def set_button(self, button: str, pressed: bool, *, auto_update: bool = False) -> None:
        """Presses or releases a single canonical Xbox button."""
        key, flag = self._resolve_button_flag(button)
        with self._lock:
            self._ensure_open()
            currently_pressed = key in self._pressed_buttons
            if pressed and not currently_pressed:
                self._gamepad.press_button(button=flag)
                self._pressed_buttons.add(key)
            elif not pressed and currently_pressed:
                self._gamepad.release_button(button=flag)
                self._pressed_buttons.discard(key)
            if auto_update:
                self._gamepad.update()

    def set_buttons(self, pressed_buttons: Iterable[str], *, auto_update: bool = False) -> None:
        """Sets the exact set of currently pressed canonical Xbox buttons."""
        desired: set[str] = set()
        resolved: dict[str, Any] = {}
        for btn in pressed_buttons:
            key, flag = self._resolve_button_flag(btn)
            desired.add(key)
            resolved[key] = flag

        with self._lock:
            self._ensure_open()
            to_release = self._pressed_buttons - desired
            to_press = desired - self._pressed_buttons

            for key in to_release:
                self._gamepad.release_button(button=self._button_map[key])
            for key in to_press:
                self._gamepad.press_button(button=resolved[key])

            self._pressed_buttons = desired
            if auto_update:
                self._gamepad.update()

    def set_left_trigger(self, value: int, *, auto_update: bool = False) -> None:
        """Sets the left analog trigger (``0`` to ``255``)."""
        clamped = clamp_int(value, TRIGGER_MIN, TRIGGER_MAX)
        with self._lock:
            self._ensure_open()
            self._gamepad.left_trigger(value=clamped)
            if auto_update:
                self._gamepad.update()

    def set_right_trigger(self, value: int, *, auto_update: bool = False) -> None:
        """Sets the right analog trigger (``0`` to ``255``)."""
        clamped = clamp_int(value, TRIGGER_MIN, TRIGGER_MAX)
        with self._lock:
            self._ensure_open()
            self._gamepad.right_trigger(value=clamped)
            if auto_update:
                self._gamepad.update()

    def set_triggers(self, left: int, right: int, *, auto_update: bool = False) -> None:
        """Sets both analog triggers (``0`` to ``255``)."""
        with self._lock:
            self._ensure_open()
            self._gamepad.left_trigger(value=clamp_int(left, TRIGGER_MIN, TRIGGER_MAX))
            self._gamepad.right_trigger(value=clamp_int(right, TRIGGER_MIN, TRIGGER_MAX))
            if auto_update:
                self._gamepad.update()

    def set_left_stick(self, x: int, y: int, *, auto_update: bool = False) -> None:
        """Sets the left thumbstick axes (``-32768`` to ``32767``)."""
        cx = clamp_int(x, AXIS_MIN, AXIS_MAX)
        cy = clamp_int(y, AXIS_MIN, AXIS_MAX)
        with self._lock:
            self._ensure_open()
            self._gamepad.left_joystick(x_value=cx, y_value=cy)
            if auto_update:
                self._gamepad.update()

    def set_right_stick(self, x: int, y: int, *, auto_update: bool = False) -> None:
        """Sets the right thumbstick axes (``-32768`` to ``32767``)."""
        cx = clamp_int(x, AXIS_MIN, AXIS_MAX)
        cy = clamp_int(y, AXIS_MIN, AXIS_MAX)
        with self._lock:
            self._ensure_open()
            self._gamepad.right_joystick(x_value=cx, y_value=cy)
            if auto_update:
                self._gamepad.update()

    def apply_state(self, state: VirtualPadState, *, auto_update: bool = True) -> None:
        """Applies a complete ``VirtualPadState`` frame and submits it to ViGEmBus."""
        with self._lock:
            self._ensure_open()
            self.set_buttons(state.pressed_buttons, auto_update=False)
            self.set_triggers(state.left_trigger, state.right_trigger, auto_update=False)
            self.set_left_stick(state.left_x, state.left_y, auto_update=False)
            self.set_right_stick(state.right_x, state.right_y, auto_update=False)
            if auto_update:
                self._gamepad.update()

    def update(self) -> None:
        """Flushes the current virtual controller state to Windows."""
        with self._lock:
            self._ensure_open()
            self._gamepad.update()

    def reset(self, *, auto_update: bool = True) -> None:
        """Resets all buttons, triggers, and thumbsticks to neutral."""
        with self._lock:
            if self._closed:
                return
            self._gamepad.reset()
            self._pressed_buttons.clear()
            if auto_update:
                self._gamepad.update()

    def register_rumble_callback(self, callback: RumbleCallback | None) -> None:
        """Registers (or clears) a callback receiving ``(large_motor, small_motor, led)``."""
        with self._lock:
            self._ensure_open()
            if self._notification_registered and hasattr(self._gamepad, "unregister_notification"):
                try:
                    self._gamepad.unregister_notification()
                except Exception:
                    logger.debug("Failed unregistering previous ViGEm notification.", exc_info=True)
                self._notification_registered = False

            self._rumble_callback = callback
            if callback is None:
                return

            def _vigem_callback(
                _client: Any,
                _target: Any,
                large_motor: int,
                small_motor: int,
                led_number: int,
                _user_data: Any,
            ) -> None:
                cb = self._rumble_callback
                if cb is None:
                    return
                try:
                    cb(
                        clamp_int(large_motor, 0, 255),
                        clamp_int(small_motor, 0, 255),
                        clamp_int(led_number, 0, 255),
                    )
                except Exception:
                    logger.exception("Unhandled exception inside rumble callback.")

            self._vigem_bridge_fn = _vigem_callback
            self._gamepad.register_notification(callback_function=_vigem_callback)
            self._notification_registered = True

    def close(self) -> None:
        """Resets the virtual gamepad, unregisters rumble callbacks, and releases it."""
        with self._lock:
            if self._closed:
                return
            try:
                if self._notification_registered and hasattr(
                    self._gamepad, "unregister_notification"
                ):
                    self._gamepad.unregister_notification()
            except Exception:
                logger.debug("Ignoring unregister_notification failure on close.", exc_info=True)
            finally:
                self._notification_registered = False
                self._rumble_callback = None

            try:
                self._gamepad.reset()
                self._gamepad.update()
            except Exception:
                logger.debug("Ignoring reset/update failure on close.", exc_info=True)

            self._pressed_buttons.clear()
            self._closed = True
            self._gamepad = None

    def _ensure_open(self) -> None:
        if self._closed or self._gamepad is None:
            raise VirtualGamepadError("VirtualXboxController has been closed.")

    def __enter__(self) -> VirtualXboxController:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()
