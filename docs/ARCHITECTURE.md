# xinput-bridge Architecture

`xinput-bridge` bridges physical gaming peripherals (Nintendo Switch Pro Controller, generic DirectInput/HID controllers) and Keyboard & Mouse into a clean virtual **Xbox 360 (XInput)** device on Windows while preventing double-input conflicts via **HidHide**.

## High-Level Data Flow

```mermaid
flowchart LR
    HW["Physical Controller (Switch Pro / DirectInput)"] -->|USB / Bluetooth HID| HH["HidHide Kernel Filter Driver"]
    HH -->|"Blocked (Cloaked)"| Games["Games & Other Apps"]
    HH -->|"Allowed via --app-reg Whitelist"| Reader["InputReader (hidapi / pygame)"]
    KBM["Keyboard & Mouse"] -->|"pynput Hooks"| Reader
    Reader -->|"Normalized ControllerState"| Mapper["InputMapper + JSON Profile"]
    Mapper -->|"250 Hz BridgeEngine Loop"| VPad["VirtualXboxController (vgamepad)"]
    VPad -->|"IOCTL"| ViGEm["ViGEmBus Kernel Driver"]
    ViGEm -->|"Standard XInput"| Games
    Games -->|"Rumble / Vibration"| ViGEm
    ViGEm -->|"Notification Callback"| VPad
    VPad -->|"set_rumble()"| Reader
    Reader -->|"HID 0x10 / SDL Rumble"| HW
```

## Module Responsibilities

### 1. Windows Driver & Device Cloaking (`src/core/hid_cloaker.py`, `scripts/setup_drivers.ps1`)
- **`scripts/setup_drivers.ps1`**: Verifies `ViGEmBus` and `HidHide` installation via `Win32_PnPSignedDriver`, Windows services, and `HidHideCLI.exe`, installing missing components with `winget` (or GitHub Releases fallback) and reporting pending reboots.
- **`HidHideCloaker`**: Wraps `HidHideCLI.exe` (`--app-reg`, `--inv-off`, `--dev-hide`, `--dev-unhide`, `--cloak-on`, `--cloak-off`).
  - Whitelists `sys.executable` so only `xinput-bridge` can open the hidden physical HID node.
  - Registers `atexit`, signal (`SIGINT`, `SIGTERM`, `SIGBREAK`), and `sys.excepthook` handlers so `--dev-unhide` and `--cloak-off` execute even if the app crashes.
  - Provides a non-elevated Windows SetupAPI (`setupapi.dll`) device enumeration fallback (`list_hid_instance_paths_windows`) for UI discovery before UAC elevation.

### 2. Input Capture (`src/core/input_reader.py`)
- **`GamepadReader`**:
  - **`hidapi` backend**: Native support for Nintendo Switch Pro (`057E:2009`), performing USB handshake + subcommands `0x03` (`0x30`) and `0x48` (`0x01`), decoding 24-bit buttons and 12-bit packed thumbstick coordinates from Report `0x30`, auto-centering sticks, and sending HD rumble packets (`0x10`).
  - **`pygame` backend**: Fallback/generic polling for DirectInput and SDL-compatible controllers.
- **`KeyboardMouseReader`**: Captures `pynput` keyboard and mouse events into normalized `ControllerState` frames with diagonal WASD vector normalization and decaying mouse-delta right-stick emulation.
- **`CompositeInputReader`**: Merges a primary gamepad reader with a secondary keyboard/mouse reader.

### 3. Mapping & 250 Hz Emulation Loop (`src/core/mapper.py`, `src/profiles/*.json`)
- **`InputProfile` / `InputMapper`**: Parses JSON profiles (`default_switch_pro.json`, `switch_pro_nintendo_layout.json`, `keyboard_wasd.json`) supporting 1:1 button remapping, Nintendo `A↔B` / `X↔Y` swapping, radial/axial deadzones, sensitivity, response curves, and axis inversion.
- **`BridgeEngine`**: Runs a dedicated daemon `threading.Thread` targeting `250 Hz` (`4 ms` period) using `time.perf_counter()` deadline scheduling and `threading.Event.wait` to minimize jitter and CPU usage.

### 4. Virtual XInput Output (`src/core/virtual_pad.py`)
- **`VirtualXboxController`**: Thread-safe wrapper around `vgamepad.VX360Gamepad` enforcing XInput ranges (`0..255` triggers, `-32768..32767` stick axes), differential button updates, clean reset on stop/close, and ViGEm rumble notification forwarding.

### 5. Desktop UI & UAC Launcher (`src/ui/app_window.py`, `src/main.py`)
- **`XInputBridgeApp`**: Dark-mode `customtkinter` UI with device discovery, profile selection, HidHide Stealth switch, Start/Stop toggle, and a `30 FPS` (`after(33, ...)`) visual monitor polling an atomic snapshot of `VirtualPadState` without touching Tkinter from the `250 Hz` worker thread.
- **`src/main.py`**: Probes whether HidHide requires Administrator elevation (`0x0005` Access Denied) and requests UAC (`ShellExecuteW(..., "runas", ...)`) only when necessary.
