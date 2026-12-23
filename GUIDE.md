# BugTavern for Windows x64

Keep a bug report, screenshots and the discussion about a fix on one card.
BugTavern stores your work locally. It does not require an account or sync
your repositories to a hosted service.

[Run from source](#running-from-source) · [Troubleshooting](#troubleshooting) · [Agent integration](AGENT_API.md)

## Start here with the portable ZIP

1. Extract the entire ZIP to a folder you want to keep. Leave `_internal` next
   to `BugTavern.exe`. Double-click `BugTavern.exe`. You do not need Python, pip
   or administrator privileges. Opening it again brings back the same window.
2. The first launch defaults to Simplified Chinese. Open Settings at the
   bottom left. Under Application, choose English from the language list.
3. Under Personal, enter a username and save it. This is the name other
   people will see on your updates. Set it before creating a repository.
4. Click + beside Repositories. Try the name "Bakery Row". Choose a folder
   for the ledger. Linking a code folder is optional.
5. Click New card. For example, write "Reloading a save counts today's sales
   twice". Add the steps and a screenshot. Use Weekly report to review changes.

Closing the window sends it to the system tray. To stop the app, choose Exit
from the tray menu or quit from Settings. You can also restart from Settings.

## If WebView2 is missing

The desktop window uses Microsoft Edge WebView2 Runtime. It is not bundled.
BugTavern was tested on Windows 11 x64. If the runtime is missing, a dialog
shows the publisher, purpose and download address. Choose Yes to download
Microsoft's Evergreen Bootstrapper over HTTPS. BugTavern verifies Microsoft's
signature, runs the installer for your account and checks again. Choose No
to exit without downloading or installing anything.

If a step fails, retry or cancel. For an offline computer, transfer the
Evergreen Standalone Installer from a connected computer:
https://developer.microsoft.com/microsoft-edge/webview2/

## Settings and project instructions

Choose English, Simplified Chinese or Traditional Chinese. The change applies
immediately and persists across restarts. Your current repository, filters
and drafts stay in place. Built-in AGENTS.md instructions and agent prompts
follow the language. Only recognized default blocks are updated automatically.
Review any reported conflicts or read-only files and retry. Custom templates
and hand-edited blocks stay intact. Copy updated member prompts to your agent.
CLI messages remain in Chinese. Use --json for structured output.

Under System integration, you can start the app at sign-in for your Windows
account (off by default) or create a desktop shortcut after confirmation.
BugTavern checks the personal and public desktops and leaves conflicting
shortcuts and startup entries alone. These options require the desktop app.

## Back up or move your work

The portable ZIP contains the app. Your data stays on the computer.
By default, open `%LOCALAPPDATA%\BugTavern` in File Explorer to find:

```text
settings.json             Username, language and user pool
workspaces.json           Locations of your repositories
read_markers.json         Local read positions
projects\<name>\          Default location for each repository
  issues.db               Cards and history
  attachments\<id>\       Original files
```

Quit BugTavern and stop any browser server before copying a repository.
Copy its entire folder, including issues.db and attachments. On the other
computer, choose Import repository and select the copied folder. If you use
a sync folder, let it finish syncing before opening the copy elsewhere.
Avoid editing the same database on two computers at once.

`BT_DATA_DIR` changes the data root. Repositories stored elsewhere need their
own backups. The source and portable editions share the default data root.
To uninstall, turn off start at sign-in, quit, remove the shortcut and delete
the extracted app folder. Keep your data unless you intend to erase it.

## Optional commands

Run these examples after creating Bakery Row. Replace the sample path with
your own. Quote names and paths containing spaces. PowerShell requires `&`
before a quoted executable path. Command Prompt and Git Bash do not.

PowerShell:

```powershell
& "C:\My Apps\BugTavern\BugTavern.exe" --json ls -p "Bakery Row"
```

Command Prompt:

```bat
"C:\My Apps\BugTavern\BugTavern.exe" --json ls -p "Bakery Row"
```

Git Bash:

```bash
"/c/My Apps/BugTavern/BugTavern.exe" --json ls -p "Bakery Row"
```

From PowerShell in the extracted app folder:

```powershell
.\BugTavern.exe --version
.\BugTavern.exe --as "Agent Owl" inbox -p "Bakery Row"
.\BugTavern.exe project add "Design Notes" --db "D:\Ledgers\Design Notes"
.\BugTavern.exe project import "D:\Ledgers\Other Project"
```

For agent setup, see section 1 of [AGENT_API.md](AGENT_API.md). For the browser panel,
quit the desktop app first, then run:

```powershell
.\BugTavern.exe serve --open
```

Press Ctrl+C to stop the server. It listens on 127.0.0.1:8791 by default.
Other local programs can read and write through this port without a password.
If it is busy, use `serve --open --port 8792` or set `BT_PORT`.

## Troubleshooting

* Window missing? Check the tray, including hidden icons. Confirm that the
  entire ZIP was extracted. Check `logs\ui.log` and `logs\backend.log` in the
  `%LOCALAPPDATA%\BugTavern` folder, even if `BT_DATA_DIR` is set. For runtime
  setup, check `logs\webview2.log` in the same location.
* Restart failed? Check `restart.log` and `restart_child.log` under
  `%LOCALAPPDATA%\BugTavern`.
* Windows security warning? The executable is unsigned. Verify the download
  source and compare the ZIP's SHA-256 with the release before running it.

## Running from source

Skip this section if you downloaded the portable app. The command line and
browser panel use Python 3.11 and its standard library. The desktop app also
needs WebView2 and the packages in `requirements-desktop.txt`.

Open PowerShell in the source folder containing `main.py`. Run:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-desktop.txt
.\bt.cmd --version
.\bt.cmd ui
```

In Command Prompt, the same commands work. If the py launcher is missing,
replace the first line with the full path to your Python 3.11 executable:

PowerShell:

```powershell
& "C:\My Apps\Python311\python.exe" -m venv .venv
```

Command Prompt:

```bat
"C:\My Apps\Python311\python.exe" -m venv .venv
```

For the browser, use `.\bt.cmd serve --open`. For Git Bash, use
`.venv/Scripts/python.exe main.py` instead of `.\bt.cmd`. See `ARCHITECTURE.md`
in the source repository for tests and build instructions.

## Try a card from a source checkout

After saving a username, run these commands in PowerShell. Skip the first
command if you already created Bakery Row. Replace 1 with the card number
printed by the add command. A new repository starts with four card types:
`Bug`, `Add`, `Imp` (improvement) and `Del` (deletion). You can rename or
delete them in repository settings; at least one type must remain. Type names
are case-sensitive. If you customized the list, run `.\bt.cmd type ls -p "Bakery Row"`
and use the exact name shown.

```powershell
.\bt.cmd project add "Bakery Row"
.\bt.cmd add "Reload counts sales twice" -p "Bakery Row" --type Bug --prio P1
.\bt.cmd --as "Agent Owl" comment 1 "Reproduced after loading a save." -p "Bakery Row" --status in_progress
.\bt.cmd show 1 -p "Bakery Row"
.\bt.cmd report -p "Bakery Row" --out weekly-report.md
```

## Licenses

BugTavern uses the MIT License. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
In the portable ZIP, the licenses folder includes upstream terms and the source for pystray
under `licenses/sources/pystray/`.
