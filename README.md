# xinput-bridge

Utilitário open-source em Python para Windows que emula controles **Xbox 360 (XInput)** virtuais a partir de **Nintendo Switch Pro**, controles **DirectInput/HID genéricos** e **Teclado & Mouse**, ocultando o controle físico dos jogos via **HidHide** para evitar conflito de duplo input.

## Recursos

- **Emulação XInput nativa (ViGEmBus):** Botões digitais, gatilhos analógicos (`0..255`), analógicos L/R (`-32768..32767`) e retorno de vibração (**rumble**).
- **Modo Invisível (HidHide):** Registra o executável na whitelist (`--app-reg`) e oculta o controle físico dos jogos (`--dev-hide` / `--cloak-on`), restaurando automaticamente (`--dev-unhide` / `--cloak-off`) ao encerrar ou em caso de falha (`atexit`, sinais e `excepthook`).
- **Leitores Modulares:**
  - `hidapi`: suporte nativo ao Switch Pro Controller (`057E:2009`) com Report `0x30`, sticks de 12 bits, auto-calibração e HD rumble.
  - `pygame`: suporte a controles DirectInput/SDL genéricos.
  - `pynput`: captura de Teclado & Mouse (WASD, setas/mouse, cliques e botões).
- **Perfis JSON Configuráveis:** Mapeamento 1:1, inversão opcional `A↔B` / `X↔Y` (Nintendo ↔ Xbox), deadzone `radial` ou `axial`, sensibilidade e curva de resposta a `250 Hz` (`4 ms`).
- **Interface Dark (`customtkinter`):** Seletor de dispositivos e perfis, switch de Modo Invisível e monitor visual em tempo real do controle virtual XInput.

## Pré-requisitos (Windows)

- Windows 10 / 11
- Python 3.11+
- Drivers **ViGEmBus** e **HidHide** (Nefarius)

### 1. Instalar / Verificar Drivers

Execute o script de setup (como Administrador caso algum driver precise ser instalado):

```powershell
.\scripts\setup_drivers.ps1
```

Para apenas verificar o status dos drivers:

```powershell
.\scripts\setup_drivers.ps1 -CheckOnly
```

> **Nota:** Se o HidHide for instalado pela primeira vez, reinicie o Windows antes de ativar o Modo Invisível.

### 2. Instalar Dependências Python

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
$env:VGAMEPAD_SKIP_VIGEMBUS_INSTALL = "true"
pip install -r requirements.txt
```

> **Por que `VGAMEPAD_SKIP_VIGEMBUS_INSTALL=true`?** Evita que o `setup.py` do `vgamepad` abra o instalador MSI interativo do ViGEmBus durante o `pip install` (já tratado pelo `scripts/setup_drivers.ps1`).

## Como Usar

Inicie a interface gráfica:

```powershell
python -m src.main
```

- Se o **HidHide** estiver instalado e exigir privilégios administrativos para alterar regras de ocultação, o `src/main.py` solicitará elevação via **UAC** automaticamente.
- Caso queira iniciar sem prompt de UAC (ex.: usando apenas Teclado & Mouse ou sem ocultação HidHide):

```powershell
python -m src.main --no-uac
```

### Perfis Inclusos (`src/profiles/`)

- `default_switch_pro.json` — **Switch Pro (Layout Xbox)**: inverte `A↔B` e `X↔Y` para a posição padrão Xbox, deadzone radial `0.08`, polling `250 Hz`.
- `switch_pro_nintendo_layout.json` — **Switch Pro (Layout Nintendo)**: mantém rótulos originais (`A→A`, `B→B`, `X→X`, `Y→Y`).
- `keyboard_wasd.json` — **Teclado WASD**: perfil otimizado para Teclado & Mouse.

## Estrutura do Projeto

```text
xinput-bridge/
├── docs/
│   └── ARCHITECTURE.md              # Fluxo de dados e arquitetura interna
├── scripts/
│   └── setup_drivers.ps1            # Verificação/instalação ViGEmBus e HidHide
├── src/
│   ├── core/
│   │   ├── hid_cloaker.py           # Integração HidHideCLI + fail-safe atexit/crash
│   │   ├── input_reader.py          # Leitores hidapi (Switch Pro), pygame e pynput
│   │   ├── mapper.py                # Perfis JSON, deadzone/curvas e loop 250 Hz
│   │   └── virtual_pad.py           # Wrapper vgamepad.VX360Gamepad + rumble
│   ├── profiles/                    # Perfis JSON configuráveis
│   ├── ui/
│   │   └── app_window.py            # Interface CustomTkinter + Monitor XInput
│   └── main.py                      # Launcher com verificação condicional de UAC
├── tests/                           # Testes unitários
├── .gitignore
├── README.md
└── requirements.txt
```

## Testes

```powershell
python -m unittest discover -s tests -v
```

## Build do Executável (`xinput-bridge.exe`)

Para gerar localmente um executável único com manifesto UAC (`--uac-admin`) via PyInstaller:

```powershell
.\scripts\build_exe.ps1 -InstallDeps
```

O binário será gerado em `dist\xinput-bridge.exe` (junto com `dist\xinput-bridge.exe.sha256`).

### Build Automático no GitHub Actions

Ao enviar uma tag iniciada por `v` (ex.: `git tag v0.1.0; git push origin v0.1.0`), o workflow [.github/workflows/build.yml](.github/workflows/build.yml) executa os testes, gera `xinput-bridge.exe` com `--uac-admin` e publica o artifact `xinput-bridge-windows-x64` na aba **Actions**.

Para mais detalhes sobre o fluxo interno de dados, consulte [ARCHITECTURE.md](docs/ARCHITECTURE.md).
