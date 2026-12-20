"""Unit tests for virtual_pad, input_reader, mapper, and controller profiles."""

from __future__ import annotations

from pathlib import Path
import tempfile
import time
import types
import unittest

from src.core.input_reader import (
    NINTENDO_VID,
    SONY_VID,
    SWITCH_PRO_PID,
    ControllerState,
    GamepadReader,
    InputReader,
    infer_controller_family,
    is_xbox_device_name,
    parse_switch_pro_report_0x30,
)
from src.core.mapper import (
    BridgeEngine,
    InputMapper,
    InputProfile,
    StickConfig,
    apply_axial_deadzone,
    apply_radial_deadzone,
    float_to_xinput_axis,
    float_to_xinput_trigger,
    load_default_switch_pro_profile,
)
from src.core.virtual_pad import VirtualXboxController


class _FakeVX360Gamepad:
    def __init__(self) -> None:
        self.pressed: set[int] = set()
        self.lt = 0
        self.rt = 0
        self.lx = 0
        self.ly = 0
        self.rx = 0
        self.ry = 0
        self.updates = 0
        self.resets = 0
        self.callback = None
        self.unregistered = 0

    def press_button(self, button: int) -> None:
        self.pressed.add(button)

    def release_button(self, button: int) -> None:
        self.pressed.discard(button)

    def left_trigger(self, value: int) -> None:
        self.lt = value

    def right_trigger(self, value: int) -> None:
        self.rt = value

    def left_joystick(self, x_value: int, y_value: int) -> None:
        self.lx = x_value
        self.ly = y_value

    def right_joystick(self, x_value: int, y_value: int) -> None:
        self.rx = x_value
        self.ry = y_value

    def update(self) -> None:
        self.updates += 1

    def reset(self) -> None:
        self.resets += 1
        self.pressed.clear()
        self.lt = 0
        self.rt = 0
        self.lx = 0
        self.ly = 0
        self.rx = 0
        self.ry = 0

    def register_notification(self, callback_function) -> None:
        self.callback = callback_function

    def unregister_notification(self) -> None:
        self.unregistered += 1
        self.callback = None


def _pack_sticks(lx: int, ly: int, rx: int, ry: int) -> bytes:
    b6 = lx & 0xFF
    b7 = ((lx >> 8) & 0x0F) | ((ly & 0x0F) << 4)
    b8 = (ly >> 4) & 0xFF
    b9 = rx & 0xFF
    b10 = ((rx >> 8) & 0x0F) | ((ry & 0x0F) << 4)
    b11 = (ry >> 4) & 0xFF
    return bytes((b6, b7, b8, b9, b10, b11))


class VirtualXboxControllerTests(unittest.TestCase):
    def test_clamping_and_rumble_callback(self) -> None:
        fake = _FakeVX360Gamepad()
        rumble_events: list[tuple[int, int, int]] = []

        with VirtualXboxController(gamepad=fake) as vpad:
            vpad.register_rumble_callback(lambda l, s, led: rumble_events.append((l, s, led)))
            vpad.set_triggers(-10, 999)
            vpad.set_left_stick(-50000, 50000)
            vpad.set_right_stick(1234, -4321)
            vpad.set_button("A", True)
            vpad.update()

            self.assertEqual(fake.lt, 0)
            self.assertEqual(fake.rt, 255)
            self.assertEqual((fake.lx, fake.ly), (-32768, 32767))
            self.assertEqual((fake.rx, fake.ry), (1234, -4321))
            self.assertEqual(fake.updates, 1)

            assert fake.callback is not None
            fake.callback(None, None, 200, 120, 1, None)
            self.assertEqual(rumble_events, [(200, 120, 1)])

        self.assertEqual(fake.unregistered, 1)
        self.assertGreaterEqual(fake.resets, 1)


class InputReaderTests(unittest.TestCase):
    def test_controller_family_and_xbox_filtering(self) -> None:
        self.assertTrue(is_xbox_device_name("Controller (XBOX 360 For Windows)"))
        self.assertFalse(is_xbox_device_name("Wireless Controller"))
        self.assertEqual(infer_controller_family("Pro Controller", NINTENDO_VID, SWITCH_PRO_PID), "switch_pro")
        self.assertEqual(infer_controller_family("Wireless Controller", SONY_VID, 0x09CC), "ps4")
        self.assertEqual(infer_controller_family("PLAYSTATION(R)3 Controller"), "ps3")
        self.assertEqual(infer_controller_family("Twin USB Joystick"), "generic")

    def test_list_devices_excludes_xbox_by_default(self) -> None:
        class _FakeJoy:
            def __init__(self, idx: int) -> None:
                self._names = ["Controller (XBOX 360 For Windows)", "Wireless Controller"]
                self._idx = idx

            def get_name(self) -> str:
                return self._names[self._idx]

        fake_hid = types.SimpleNamespace(enumerate=lambda *_a: [])
        fake_pg = types.SimpleNamespace(
            joystick=types.SimpleNamespace(
                init=lambda: None,
                get_count=lambda: 2,
                Joystick=lambda idx: _FakeJoy(idx),
            )
        )
        devices = GamepadReader.list_devices(hid_module=fake_hid, pygame_module=fake_pg)
        self.assertEqual([d.name for d in devices], ["Wireless Controller"])
        self.assertEqual(devices[0].family, "ps4")

    def test_parse_switch_pro_report_0x30(self) -> None:
        sticks = _pack_sticks(2048 + 1450, 2048, 2048, 2048 - 1450)
        packet = bytes((0x30, 0x01, 0x90, 0x08, 0x02, 0x82)) + sticks

        state = parse_switch_pro_report_0x30(packet)
        self.assertIsNotNone(state)
        assert state is not None
        self.assertTrue(state.buttons["A"])
        self.assertTrue(state.buttons["PLUS"])
        self.assertTrue(state.buttons["DPAD_UP"])
        self.assertTrue(state.buttons["ZL"])
        self.assertFalse(state.buttons["B"])
        self.assertAlmostEqual(state.left_stick[0], 1.0, places=3)
        self.assertAlmostEqual(state.right_stick[1], -1.0, places=3)
        self.assertEqual(state.left_trigger, 1.0)

    def test_gamepad_reader_hidapi_backend_and_rumble(self) -> None:
        written: list[bytes] = []
        sticks = _pack_sticks(2048, 2048, 2048, 2048)
        reports = [
            list(bytes((0x30, 0x01, 0x90, 0x01, 0x00, 0x00)) + sticks),
            [],
        ]

        class _FakeHidDev:
            def open(self, vid, pid):
                self.vid = vid
                self.pid = pid

            def set_nonblocking(self, _flag):
                pass

            def write(self, data):
                written.append(bytes(data))

            def read(self, _size):
                return reports.pop(0) if reports else []

            def close(self):
                pass

        fake_hid = types.SimpleNamespace(device=_FakeHidDev)
        with GamepadReader(backend="hidapi", hid_module=fake_hid) as reader:
            state = reader.read_state()
            self.assertTrue(state.buttons["Y"])
            reader.set_rumble(255, 128)

        self.assertTrue(any(pkt[0] == 0x10 for pkt in written))

    def test_gamepad_reader_pygame_backend_avoids_phantom_triggers(self) -> None:
        class _FakeJoy:
            def init(self):
                pass

            def quit(self):
                pass

            def get_name(self):
                return "Generic USB Gamepad"

            def get_numaxes(self):
                return 6

            def get_numbuttons(self):
                return 12

            def get_numhats(self):
                return 1

            def get_axis(self, idx):
                # Axes 4 and 5 stuck at 0.0 (unpressed generic adapter) should not emit 50% trigger.
                return 0.0

            def get_button(self, idx):
                return idx == 2

            def get_hat(self, _idx):
                return (-1, 1)

        fake_pg = types.SimpleNamespace(
            event=types.SimpleNamespace(pump=lambda: None),
            joystick=types.SimpleNamespace(
                init=lambda: None,
                get_count=lambda: 1,
                Joystick=lambda _idx: _FakeJoy(),
            ),
        )
        with GamepadReader(backend="pygame", pygame_module=fake_pg) as reader:
            state = reader.read_state()

        self.assertTrue(state.buttons["BTN_2"])
        self.assertTrue(state.buttons["DPAD_LEFT"])
        self.assertTrue(state.buttons["DPAD_UP"])
        self.assertEqual(state.left_trigger, 0.0)
        self.assertEqual(state.right_trigger, 0.0)


class MapperAndProfileTests(unittest.TestCase):
    def test_default_switch_pro_profile_loads_and_swaps_nintendo_buttons(self) -> None:
        profile = load_default_switch_pro_profile()
        self.assertEqual(profile.polling_hz, 250)
        self.assertTrue(profile.nintendo_layout.swap_ab)
        self.assertTrue(profile.nintendo_layout.swap_xy)

        mapper = InputMapper(profile)
        state = ControllerState(
            buttons={"A": True, "X": True, "L": True, "MINUS": True, "ZL": True},
            left_stick=(0.04, 0.03),
            right_stick=(1.0, 0.0),
            left_trigger=1.0,
            right_trigger=0.5,
            source="switch_pro_hid",
        )
        pad_state = mapper.translate(state)

        self.assertEqual(pad_state.pressed_buttons, frozenset({"B", "Y", "LB", "BACK"}))
        self.assertEqual((pad_state.left_x, pad_state.left_y), (0, 0))
        self.assertEqual(pad_state.right_x, 32767)
        self.assertEqual(pad_state.left_trigger, 255)
        self.assertEqual(pad_state.right_trigger, 128)

    def test_rebind_input_flattens_nintendo_swap_without_double_swap(self) -> None:
        profile = load_default_switch_pro_profile()
        rebound = profile.rebind_input("BTN_7", "RT").rebind_input("X", "A")
        self.assertFalse(rebound.nintendo_layout.swap_ab)
        self.assertFalse(rebound.nintendo_layout.swap_xy)
        self.assertEqual(rebound.trigger_mapping.right, "BTN_7")

        mapper = InputMapper(rebound)
        # Switch Pro X was rebound to Xbox A; Switch Pro A remains Xbox B (flattened).
        pad = mapper.translate(ControllerState(buttons={"X": True, "A": True, "BTN_7": True}))
        self.assertEqual(pad.pressed_buttons, frozenset({"A", "B"}))
        self.assertEqual(pad.right_trigger, 255)

    def test_profile_roundtrip_json(self) -> None:
        profile = load_default_switch_pro_profile()
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "custom.json"
            profile.to_json(out_path)
            loaded = InputProfile.from_json(out_path)
        self.assertEqual(loaded, profile)

    def test_deadzone_math_and_axis_conversions(self) -> None:
        radial_cfg = StickConfig(deadzone_mode="radial", deadzone=0.2, sensitivity=1.0)
        self.assertEqual(apply_radial_deadzone(0.1, 0.1, radial_cfg), (0.0, 0.0))
        rx, ry = apply_radial_deadzone(0.6, 0.0, radial_cfg)
        self.assertAlmostEqual(rx, 0.5, places=5)
        self.assertAlmostEqual(ry, 0.0, places=5)

        axial_cfg = StickConfig(deadzone_mode="axial", deadzone=0.2, invert_y=True)
        ax, ay = apply_axial_deadzone(0.1, 0.6, axial_cfg)
        self.assertEqual(ax, 0.0)
        self.assertAlmostEqual(ay, -0.5, places=5)

        self.assertEqual(float_to_xinput_axis(-1.0), -32768)
        self.assertEqual(float_to_xinput_axis(1.0), 32767)
        self.assertEqual(float_to_xinput_trigger(1.0), 255)

    def test_bridge_engine_runs_thread_and_forwards_rumble(self) -> None:
        class _DummyReader(InputReader):
            def __init__(self) -> None:
                self.started = False
                self.stopped = False
                self.rumble_calls: list[tuple[int, int]] = []

            def start(self) -> None:
                self.started = True

            def stop(self) -> None:
                self.stopped = True

            def read_state(self) -> ControllerState:
                return ControllerState(buttons={"A": True}, source="switch_pro_hid")

            def set_rumble(self, large_motor: int, small_motor: int) -> None:
                self.rumble_calls.append((large_motor, small_motor))

        fake_pad_hw = _FakeVX360Gamepad()
        vpad = VirtualXboxController(gamepad=fake_pad_hw)
        reader = _DummyReader()
        profile = load_default_switch_pro_profile()

        engine = BridgeEngine(reader, vpad, profile, slot_name="Slot-2")
        engine.start()
        try:
            time.sleep(0.05)
            self.assertTrue(engine.is_running)
            self.assertGreaterEqual(engine.tick_count, 3)
            assert fake_pad_hw.callback is not None
            fake_pad_hw.callback(None, None, 180, 90, 0, None)
            self.assertEqual(reader.rumble_calls, [(180, 90)])
        finally:
            engine.stop()

        self.assertFalse(engine.is_running)
        self.assertTrue(reader.started)
        self.assertTrue(reader.stopped)
        self.assertGreaterEqual(fake_pad_hw.resets, 1)
        vpad.close()


if __name__ == "__main__":
    unittest.main()
