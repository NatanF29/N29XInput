<div align="center">
  <img src="assets/n29xinput.png" alt="N29XInput Logo" width="128" />
  <h1>N29XInput</h1>
  <p><strong>Emulador portátil de controles Xbox 360 (XInput) para Windows — até 4 controles simultâneos</strong></p>
  <p>
    <img src="https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?style=flat-square&logo=windows" alt="Windows 10/11" />
    <img src="https://img.shields.io/badge/Vers%C3%A3o-2.0.0-10b981?style=flat-square" alt="Versão 2.0.0" />
    <img src="https://img.shields.io/badge/Port%C3%A1til-.exe%20%C3%BAnico-38bdf8?style=flat-square" alt="Executável Portátil" />
  </p>
</div>

---

O **N29XInput** permite usar controles que não são reconhecidos nativamente como Xbox no Windows (**Nintendo Switch Pro / Joy-Con**, **PS3**, **PS4** e **controles USB genéricos**) como controles **Xbox 360 (XInput)** em qualquer jogo — evitando conflitos de duplo comando ao ocultar automaticamente o controle físico via **HidHide**.

É um **executável portátil único (`N29XInput.exe`)**: não precisa de instalação, abre direto com tudo embutido e pode ficar rodando discretamente na bandeja do sistema.

---

## Funcionalidades

- **Até 4 controles simultâneos:** 4 abas independentes (`Controle 1` a `Controle 4`) para jogar em multiplayer local sem travamentos e com proteção contra seleção duplicada do mesmo dispositivo.
- **Ampla compatibilidade:** suporte nativo para **Nintendo Switch Pro / Joy-Con**, **PlayStation 3 (DualShock 3)**, **PlayStation 4 (DualShock 4)** e **controles USB genéricos (DirectInput / HID)**.
- **Modo Invisível (HidHide):** oculta o controle físico dos jogos mantendo apenas o controle virtual Xbox 360 visível, restaurando tudo automaticamente ao parar ou fechar o programa.
- **Monitor visual de controle Xbox em tempo real:** desenho interativo mostrando movimento dos analógicos, pressão dos gatilhos (`LT`/`RT`), D-Pad e botões pressionados na hora.
- **Mapeamento personalizado de botões:** com a emulação parada, clique em qualquer botão ou gatilho no desenho do controle Xbox (ou em **Mapear Botões**), aperte o botão desejado no controle físico e salve seu perfil em JSON.
- **Perfis prontos inclusos:**
  - *Switch Pro (Layout Xbox)* — padrão automático sem botões trocados
  - *Switch Pro (Layout Nintendo)*
  - *PS4 DualShock 4*
  - *PS3 DualShock 3 / Sixaxis*
  - *USB Genérico (DirectInput)*
- **Bandeja do sistema (System Tray):** ao clicar no **X** para fechar a janela, o aplicativo minimiza para perto do relógio do Windows e continua emulando em segundo plano, com menu para **Abrir N29XInput**, ver o **Status dos Controles** ou **Sair** com segurança.
- **Suporte a vibração (Rumble):** repassa os efeitos de vibração dos jogos de volta para o controle físico.

---

## Como Usar

### 1. Pré-requisitos (Instalação Automática Embutida)
Para criar os controles Xbox 360 virtuais e ocultar o controle físico dos jogos, o Windows precisa de dois drivers oficiais:
- **ViGEmBus** (Nefarius)
- **HidHide** (Nefarius)

**Você não precisa procurar nem baixar nada manualmente:** os instaladores oficiais do **ViGEmBus** e do **HidHide** já vêm **embutidos dentro do `N29XInput.exe`**. Na primeira vez que você abrir o programa em um PC sem esses drivers, ele detecta automaticamente o que falta, avisa o usuário e pede confirmação para instalar na hora.

> Caso prefira instalar por fora manualmente antes de abrir o app, você pode baixar direto das páginas oficiais no GitHub:
> - **ViGEmBus:** https://github.com/nefarius/ViGEmBus/releases
> - **HidHide:** https://github.com/nefarius/HidHide/releases

### 2. Baixar e Executar
1. Baixe o **`N29XInput.exe`** na página de [**Releases**](https://github.com/NatanF29/N29XInput/releases).
2. Execute o `N29XInput.exe` diretamente (ele é portátil — não precisa instalar; se pedir para instalar os drivers na primeira execução, basta confirmar).
3. Na aba desejada (`Controle 1`..`4`), selecione o seu controle físico, escolha o perfil e clique em **Iniciar Emulação**.

> Se você salvar perfis personalizados, eles ficam salvos na pasta `profiles/` ao lado do `N29XInput.exe`.

---

## Desenvolvimento (Opcional)

Se quiser rodar pelo código-fonte em Python ou gerar o `.exe` localmente:

```powershell
# Instalar dependências (evitando o instalador interativo embutido do vgamepad)
$env:VGAMEPAD_SKIP_VIGEMBUS_INSTALL = "true"
pip install -r requirements.txt

# Iniciar o app
python -m src.main

# Executar testes unitários
python -m unittest discover -s tests -v

# Gerar executável portátil único (dist\N29XInput.exe)
.\scripts\build_exe.ps1
```

Para detalhes técnicos sobre a arquitetura interna, consulte [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
