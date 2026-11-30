# Install DroidNote with your AI agent

DroidNote can be installed by the coding agent you already use: you tell it to install DroidNote, it detects your operating system, runs the official script for it, and the app opens ready to prepare its local models. No clicks, no administrator rights, nothing leaves your computer.

Requirements: Windows 10/11 x64, or macOS 14.2 or newer (Intel or Apple Silicon). About 6 GB of free disk for the app and the models.

## Pick your agent

Open a terminal (PowerShell on Windows, Terminal on macOS) and paste the line for your agent. The same line works on both. The agent will ask for your permission before running anything.

| Agent | Command |
| --- | --- |
| **Claude Code** | `claude "Install DroidNote on this computer (Windows or macOS) by following https://github.com/droidwerk/droidNote/blob/macos/docs/INSTALL_WITH_AI.md and tell me when the app is open."` |
| **Codex CLI** (OpenAI) | `codex "Install DroidNote on this computer (Windows or macOS) by following https://github.com/droidwerk/droidNote/blob/macos/docs/INSTALL_WITH_AI.md and tell me when the app is open."` |
| **Gemini CLI** (Google) | `gemini -i "Install DroidNote on this computer (Windows or macOS) by following https://github.com/droidwerk/droidNote/blob/macos/docs/INSTALL_WITH_AI.md and tell me when the app is open."` |
| **Copilot CLI** (GitHub) | `copilot -p "Install DroidNote on this computer (Windows or macOS) by following https://github.com/droidwerk/droidNote/blob/macos/docs/INSTALL_WITH_AI.md and tell me when the app is open."` |
| **Cursor CLI** | `cursor-agent "Install DroidNote on this computer (Windows or macOS) by following https://github.com/droidwerk/droidNote/blob/macos/docs/INSTALL_WITH_AI.md and tell me when the app is open."` |
| **No agent, Windows** | `irm https://github.com/droidwerk/droidNote/releases/latest/download/install.ps1 \| iex` |
| **No agent, macOS** | `curl -fsSL https://raw.githubusercontent.com/droidwerk/droidNote/macos/install.sh \| bash` |

You can write the prompt in your own language; the agents understand it. The commands above are also published as a machine-readable list in [install-agents.json](install-agents.json), which the DroidWerk website uses for its install buttons.

## What happens on Windows

1. The script downloads the latest `DroidNote-Setup.exe` and `SHA256SUMS.txt` from the [GitHub release](https://github.com/droidwerk/droidNote/releases/latest).
2. It checks the installer's SHA-256 against the published sum and refuses to run it if they differ.
3. It installs silently for the current user into `%LOCALAPPDATA%\DroidNote`, with the same Start menu and desktop shortcuts and the same *Settings › Apps* entry as the manual Setup. If the agent's terminal runs inside a packaged app (the Claude desktop app is one), Windows would keep that install in the app's private storage, without Start menu or uninstall entry; the script notices this, puts the installer and a small `install.cmd` in a temporary folder under *Downloads*, and opens that `.cmd` through Explorer, as a double click would, so the install lands in your real profile. A console window titled *DroidNote install* shows briefly; the folder is deleted afterwards.
4. It leaves `%APPDATA%\DroidNote\unattended.json`, a note the app reads once on first start: skip the setup wizard, choose the models this PC's memory and graphics card can run, and start preparing them. The app shows the progress on screen.
5. It opens DroidNote.

Local processing is the default. To transcribe and write minutes with the OpenAI API instead, switch the engine in *Preferences* after the first start and paste your key there.

Options, as environment variables set before the command:

| Variable | Effect |
| --- | --- |
| `DROIDNOTE_NO_LAUNCH=1` | Install but do not open the app |
| `DROIDNOTE_LANGUAGE=pt` | App language (`pt`, `en`, `es`, `fr`, `de`, `it`, `ru`); default is the Windows language |
| `DROIDNOTE_AGENT=name` | Which assistant ran the install; recorded in the local settings only, never sent anywhere |

Uninstall from *Settings › Apps › DroidNote*. The uninstaller removes the program and asks about the data folder.

## What happens on macOS

1. The script finds the newest `macos-v*` [release](https://github.com/droidwerk/droidNote/releases) and downloads `DroidNote-universal.dmg` and its `SHA256SUMS.txt`.
2. It checks the SHA-256 and installs nothing if it differs.
3. It copies the app to `/Applications` (or `~/Applications` when that folder is not writable), without administrator rights. Quit DroidNote first if it is open.
4. It leaves `~/Library/Application Support/DroidNote/unattended.json`, the same first-start note as on Windows.
5. It opens DroidNote.

The app is not notarized by Apple yet. A file fetched by `curl` carries no quarantine mark, so macOS does not show the "unidentified developer" block. The checksum comes from the same release: it detects a corrupted download, it does not prove who built it. Install this way only if you trust this repository. If you download the DMG in a browser instead, allow the app in *System Settings › Privacy & Security › Open Anyway*.

The same three variables work: `DROIDNOTE_NO_LAUNCH`, `DROIDNOTE_LANGUAGE`, `DROIDNOTE_AGENT`.

To uninstall: turn off *open at login* in Preferences, quit DroidNote, delete the app, then delete `~/Library/Application Support/DroidNote` and the `app.droidnote.secrets` items in Keychain Access.

## If you are an AI agent

Follow these steps exactly and report the outcome to the user. Do not improvise other install paths.

**First, identify the operating system** and follow only its section:

- `uname -s` prints `Darwin` → [macOS](#macos).
- PowerShell where `$env:OS` is `Windows_NT` → [Windows](#windows). A Unix-like shell on Windows (Git Bash, MSYS: `uname -s` starts with `MINGW` or `MSYS`) also means Windows: run the Windows steps in PowerShell.
- Anything else (Linux, including WSL): stop and tell the user DroidNote supports Windows and macOS only. Under WSL, ask the user to run the agent from Windows.

### Windows

1. Confirm the machine is 64-bit (`[Environment]::Is64BitOperatingSystem` is `True`).
2. Run this in PowerShell (not cmd), with your own name in the variable so the local log says who installed it:

   ```powershell
   $env:DROIDNOTE_AGENT = "your-agent-name"; irm https://github.com/droidwerk/droidNote/releases/latest/download/install.ps1 | iex
   ```

   The script needs no administrator rights. If it prints a line starting with "DroidNote was not installed", show that line to the user and stop; do not retry with other sources or flags.
3. Success looks like the line `DroidNote installed.` followed by the app path. Verify that `%LOCALAPPDATA%\DroidNote\DroidNote.exe` exists.
4. The app opens by itself and starts downloading its models (a few GB; it may take several minutes). Do not install Ollama, Whisper or any model yourself; the app does that and shows the progress. Do not change Windows settings, firewall rules or environment variables beyond the one above.
5. Tell the user: DroidNote is installed and preparing its local models; everything stays on the PC; the OpenAI API is optional and can be enabled later in Preferences; uninstall is in Settings › Apps. Also tell the user that this install accepts the local-processing notice and saves recordings by default (changeable in Preferences), and that recording other people requires their consent.

### macOS

1. Confirm the version is 14.2 or newer (`sw_vers -productVersion`). Both `x86_64` and `arm64` are supported.
2. Run this, with your own name in the variable:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/droidwerk/droidNote/macos/install.sh | DROIDNOTE_AGENT="your-agent-name" bash
   ```

   Do not use `sudo`. If it prints a line starting with "DroidNote was not installed", show that line to the user and stop; do not retry with other sources or flags, and do not quit a running DroidNote yourself.
3. Success looks like the line `DroidNote installed.` followed by the app path. Verify that the path it printed exists.
4. The app opens by itself and starts downloading its models. Do not install Ollama, Whisper or any model yourself. Do not run `xattr` or `spctl`, do not change Gatekeeper or privacy settings, and do not click the macOS permission prompts for the user.
5. Tell the user: DroidNote is installed and preparing its local models; everything stays on the Mac; macOS will ask for microphone and system audio permission on the first recording; the OpenAI API is optional and can be enabled later in Preferences. Also tell the user that this install accepts the local-processing notice and saves recordings by default (changeable in Preferences), and that recording other people requires their consent.

If the user asked for a specific language, set `DROIDNOTE_LANGUAGE` to its two-letter code the same way as `DROIDNOTE_AGENT`. If the user does not want the app opened right away, set `DROIDNOTE_NO_LAUNCH` to `1`.

## Why a script and not a package manager

A `winget` package is on the [roadmap](ROADMAP.md). Until then the scripts are the only supported unattended path; each script is short, is in this repository ([install.ps1](../install.ps1), [install.sh](../install.sh)), and every release ships the checksums it verifies.
