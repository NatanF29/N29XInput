# xinput-bridge

Open-source Windows utility in Python for emulating virtual **Xbox 360 (XInput)** controllers from **Nintendo Switch Pro** controllers, generic **DirectInput/HID** gamepads, and **Keyboard + Mouse**, while hiding the physical input device from games to prevent double-input conflicts.

## Planned Architecture

- **Virtual Controller Emulation:** ViGEmBus via `vgamepad`
- **Device Hiding (Anti-Double-Input):** HidHide CLI / device cloaking integration
- **Input Backends:**
  - `hidapi` for low-level HID / Nintendo Switch Pro communication
  - `pygame` for generic DirectInput/XInput controller polling
  - `pynput` for keyboard & mouse capture and remapping
- **Desktop UI:** `customtkinter`

## Project Structure

```text
xinput-bridge/
├── assets/          # Icons, controller diagrams, and UI assets
├── docs/            # Architecture notes, driver setup guides, and protocol references
├── scripts/         # Setup, driver installation (ViGEmBus/HidHide), and helper scripts
├── src/
│   ├── core/        # Device discovery, HID/DirectInput readers, XInput mapper, HidHide bridge
│   ├── profiles/    # Input mapping profiles and serialization
│   └── ui/          # CustomTkinter desktop interface
├── .gitignore
├── README.md
└── requirements.txt
```

## Prerequisites (Windows)

- Windows 10 / 11
- Python 3.11+
- [ViGEmBus](https://github.com/nefarius/ViGEmBus) driver (for virtual Xbox 360 controller emulation)
- [HidHide](https://github.com/nefarius/HidHide) driver (for hiding physical HID controllers from games)

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## License

TBD (Open Source)
