# N29XInput — Arquitetura (v2.0)

O **N29XInput** converte controles físicos não-Xbox (Nintendo Switch Pro / Joy-Con, PS3, PS4 e controles USB DirectInput/HID genéricos) em até **4 controles virtuais Xbox 360 (XInput)** simultâneos no Windows, ocultando os dispositivos físicos dos jogos através do **HidHide**.

## Fluxo de Dados

```mermaid
flowchart LR
    HW["Controles Físicos (1 a 4)<br/>Switch Pro / Joy-Con / PS3 / PS4 / USB HID"] -->|USB / Bluetooth| HH["HidHide Filter Driver"]
    HH -->|"Oculto (Cloaked)"| Games["Jogos e Outros Apps"]
    HH -->|"Whitelist (--app-reg)"| Reader["GamepadReader (hidapi / pygame)"]
    Reader -->|"ControllerState"| Mapper["InputMapper + Perfil JSON"]
    Mapper -->|"BridgeEngine (250 Hz por aba)"| VPad["VirtualXboxController (vgamepad)"]
    VPad -->|"IOCTL"| ViGEm["ViGEmBus Kernel Driver"]
    ViGEm -->|"Xbox 360 XInput"| Games
    Games -->|"Vibração (Rumble)"| ViGEm
    ViGEm -->|"Callback"| VPad
    VPad -->|"set_rumble()"| Reader
    Reader -->|"HID 0x10 / SDL Rumble"| HW
```

## Módulos Principais

- **`src/core/driver_manager.py`**:
  - Verifica na inicialização se **ViGEmBus** e **HidHide** estão instalados e, se faltar algum, pede confirmação ao usuário e executa os instaladores oficiais embutidos em `assets/drivers/`.
- **`src/core/hid_cloaker.py`**:
  - `HidHideCloaker`: gerencia `HidHideCLI.exe` com restauração segura (`atexit`, sinais e `excepthook`).
  - `HidHideCoordinator`: coordenação por contagem de referência entre os slots `1..4`, garantindo que parar um controle não desative o cloak dos demais que ainda estejam ativos.
- **`src/core/input_reader.py`**:
  - `GamepadReader`: backend `hidapi` nativo para Switch Pro / Joy-Con (Report `0x30`, sticks de 12 bits, auto-calibração e HD rumble) e backend `pygame` sincronizado via `_PYGAME_LOCK` para PS3, PS4 e DirectInput, filtrando controles Xbox virtuais/nativos.
- **`src/core/mapper.py` & `src/profiles/`**:
  - `InputProfile`, `InputMapper` e `BridgeEngine` (thread dedicada a `250 Hz` por slot), com suporte a remapeamento dinâmico (`rebind_input`) e persistência em pasta `profiles/` ao lado do executável portátil.
- **`src/core/virtual_pad.py`**:
  - `VirtualXboxController` encapsulando `vgamepad.VX360Gamepad` com clamping XInput (`0..255` e `-32768..32767`) e callback de vibração.
- **`src/ui/` & `src/main.py`**:
  - `N29XInputApp` (`app_window.py`): interface dark `customtkinter` com 4 abas independentes, prevenção de conflito entre abas, monitor visual vetorial (`xbox_canvas.py`), mapeamento interativo ao clicar no desenho e minimização para a bandeja via `pystray` + ícones gerados com `Pillow` (`icon_assets.py` / `scripts/generate_icon.py`).
  - `src/main.py`: launcher com `AppUserModelID` dedicado e elevação UAC condicional.
