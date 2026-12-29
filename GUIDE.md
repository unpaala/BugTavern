# BugTavern for Windows x64

Keep a bug report, screenshots and the discussion about a fix on one card.
BugTavern stores your work locally. It does not require an account or sync
your repositories to a hosted service.

[Run from source](#running-from-source) · [Troubleshooting](#troubleshooting) · [Agent integration](AGENT_API.md)

## Start here with the portable ZIP

1. Extract the entire ZIP to a folder you want to keep. Leave `_internal` next
   to `BugTavern.exe`. Double-click `BugTavern.exe`. You do not need Python, pip
   or administrator privileges. Opening it again brings back the same window.
2. The first launch shows the username login screen and defaults to
   Simplified Chinese. Enter a name to create the first regular user; that
   user becomes the system administrator. The choice is remembered and can
   be switched later under Settings. Open Settings at the bottom left and,
   under Application, choose English from the language list if you prefer.
3. Click + beside Repositories. Try the name "Bakery Row". Choose a folder
   for the ledger. Linking a code folder is optional. The creator becomes
   that repository's administrator and first member.
4. Click New card. For example, write "Reloading a save counts today's sales
   twice". Add the steps and a screenshot. Use Weekly report to review changes.

Closing the window sends it to the system tray. To stop the app, choose Exit
from the tray menu or quit from Settings. You can also restart from Settings.

## Users, login and repository permissions

BugTavern has no account registration or cloud sign-in; it uses local usernames
from a global user pool stored in the system data directory. Regular users can
optionally protect their own username with a login password.

* **Login:** the login screen lists regular users only. The first regular
  user on a fresh profile becomes the **system administrator**. Your last
  choice is remembered and can be switched from Settings → Personal info.
  **Switch user** only opens the chooser: cancelling it (Cancel / Esc) or
  confirming the current user keeps your session and page unchanged, with no
  refresh or password prompt. Only choosing another user (verified, with its
  password if protected) or **Sign out** clears the server connection cache
  and the UI session cache.
* **Optional login passwords:** each regular user (including administrators)
  can set, change or cancel their own password under Settings. Passwords are
  optional and off by default; existing passwordless users keep working as
  before. A protected account must enter its password when signing in,
  switching to it, or after restarting the app / service — a remembered
  username, an old session, an HTTP `actor` claim or a command-line argument
  cannot bypass it. Changing or cancelling a password requires the old
  password. Only a salted slow-hash (scrypt) derived record is stored — never
  the password itself — and sessions are random tokens stored only as hashes,
  invalidated by password changes, renames, removal, changing the user to an
  AI Agent, or restarting. In the CLI, protected accounts are prompted for
  the password interactively (`BugTavern password set|change|cancel`); never
  pass a password as a command-line option. AI Agents and passwordless users
  keep their existing `--as` workflow.
* **System administrator:** maintains the global user pool (Settings ->
  User management: add users, mark AI Agents, rename, merge, change type,
  delete). The system administrator can also view and manage every registered
  repository like its repository administrator, even without being a member:
  repository settings, member add / remove / reorder, administrator transfer,
  card types / tags and card operations. This authority is independent of
  membership — the system administrator is never added to members
  automatically and never replaces the repository administrator, and the
  account cannot be removed from the pool or changed to an AI Agent.
* **Transferring system administrator:** the current system administrator can
  hand the role to another existing regular user under Settings by choosing
  the new person and confirming. AI Agents, yourself and invalid names are
  rejected, and the role always stays unique. The handover is atomic: the
  previous system administrator loses system privileges immediately (even in
  an already open session) while keeping their repository memberships and
  repository administrator roles; the new system administrator gains global
  rights without being added to repository members or replacing repository
  administrators. If the current system administrator has a password, a
  verified session is required.
* **Repository administrator and members:** members and the single
  administrator are stored inside each repository's `issues.db` and move
  with the database file. The creator of a repository is its administrator
  and a member. The repository administrator (or the system administrator
  acting as administrator) can configure the repository (name, alias, CODE
  link, card types, tag catalog, add/remove/reorder members) and transfer the
  administrator role to another regular member. After transfer the old
  administrator becomes an ordinary member. The administrator cannot leave or
  remove themselves before transferring. Ordinary members can view, create
  cards, update, comment, attach files and assign owners; they can leave a
  repository by themselves. Card owners and historical event authors are
  preserved after a member leaves or is removed.
* **Administrator operation log:** Settings -> Administrator operation log
  shows an append-only record of administrator actions (time, operator,
  action, target, repository, necessary changes). It covers user pool changes,
  member changes, repository settings, card type / tag catalogs, repository
  and system administrator transfers, data-directory changes and password
  actions. The system administrator sees all records; a repository
  administrator sees only records for repositories they administer. Passwords,
  hashes, salts and session secrets are never written to the log. Records
  cannot be edited or deleted, including through SQLite.
* **AI Agents:** register the agent in the user pool (type AI Agent) and add
  it to the repository members. Agents operate with `--as <name>` and must
  be both a pool member and a repository member. An AI Agent can never be a
  repository administrator or a system administrator, and cannot have a login
  password.
* **Visibility:** ordinary users (non-system-administrators) and AI Agents
  see only repositories they belong to. Project lists, boards, feeds,
  reports, statistics, members and attachments are filtered to those
  repositories, and direct access to another repository is rejected in the
  desktop window, browser panel, HTTP API and CLI. The system administrator
  sees all registered repositories.
* **Role labels:** the current identity and user / repository member lists
  show short role labels by precedence — system administrator (`system admin`) >
  repository administrator (`repo admin`) > member (`member`) > AI Agent (`AI`);
  an ordinary user outside a repository context shows `user`. Hovering shows
  the full role name, and the labels are localized in all three interface
  languages.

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

Under System and data, the system administrator can view the current system
data directory, change it, or restore the default location. The default is
`%LOCALAPPDATA%\BugTavern\BugTavern_System`, a folder holding `system.db` and
a `log/` subdirectory; the parent `%LOCALAPPDATA%\BugTavern` keeps only that
folder and one `location.json` pointer. Changing the directory asks for a
parent folder; the actual data directory becomes `<parent>\BugTavern_System`
(or the chosen folder itself if it is already named `BugTavern_System`), and
the parent default location then keeps only `location.json` pointing to it.
Changing directories moves the whole `BugTavern_System` folder as a unit
(logs included), verifies it (integrity, item
counts, file completeness), rewrites internal repository paths, keeps
external repository paths unchanged, and rolls back on failure while leaving
the old data untouched. A target `BugTavern_System` folder with existing
content, overlapping paths, or an unusable target are reported instead of
overwritten. Old default layouts (`%LOCALAPPDATA%\BugTavern_System` from earlier versions,
or an older `%LOCALAPPDATA%\BugTavern` directory holding data directly) are
upgraded automatically and safely into the new folder on first use, including
logs; unknown files are kept. An old `location.json` pointer in the previous
default folder is still read and migrated. `BT_DATA_DIR` has the
highest priority, is used directly as the data directory, and disables
changing the directory in Settings.

## Back up or move your work

The portable ZIP contains the app. Your data stays on the computer.
By default, open `%LOCALAPPDATA%\BugTavern\BugTavern_System` in File Explorer (or the
custom data directory chosen under Settings, or the legacy
`%LOCALAPPDATA%\BugTavern` when an existing install still uses it) to find:

```text
system.db                 Preferences, user pool, repository list, read markers
location.json             In the parent folder; points at the active BugTavern_System location
log\                      Logs (in the active data directory; rotated on demand)
projects\<name>\          Legacy repositories stored inside the data directory
  issues.db               Cards, history, members and the repository administrator
  attachments\<id>\       Original files
```

New repositories created in the app live outside the data directory, by
default under the app folder's `REPOSITORY\<name>\`.

Older versions stored `settings.json`, `workspaces.json` and
`read_markers.json`. On first launch they are merged into `system.db` with a
consistency check, and the old JSON files are removed after a successful
migration. The repository list and removed-repository records are kept, and
each repository's members and administrator live in its own `issues.db`.

Quit BugTavern and stop any browser server before copying a repository.
Copy its entire folder, including issues.db and attachments. On the other
computer, choose Import repository and select the copied folder. If you use
a sync folder, let it finish syncing before opening the copy elsewhere.
Avoid editing the same database on two computers at once.

`BT_DATA_DIR` changes the data root and overrides `location.json`. Repositories
stored elsewhere need their own backups and keep their original paths when
the system data directory moves. The source and portable editions share the
default data root (and `location.json` pointer). To uninstall, turn off start
at sign-in, quit, remove the shortcut and delete the extracted app folder.
Keep your data unless you intend to erase it.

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

When you create a repository, its folder name is exactly the repository name.
By default BugTavern creates it under `REPOSITORY\<repository name>\` in the
app folder (next to `BugTavern.exe` for the portable build), with `issues.db`
and `attachments/` inside; you can pick a different parent folder in the New
repository dialog (the folder is still named after the repository). Existing
and imported repositories keep their current paths.

From PowerShell in the extracted app folder:

```powershell
.\BugTavern.exe --version
.\BugTavern.exe --as "Agent Owl" inbox -p "Bakery Row"
.\BugTavern.exe project add "Design Notes" --parent "D:\Ledgers"
.\BugTavern.exe project import "D:\Ledgers\Other Project"
```

For agent setup, see section 1 of [AGENT_API.md](AGENT_API.md). CLI commands
use the remembered login user by default; `--as "<name>"` selects another
member from the user pool. AI Agents must be registered in the user pool and
added to the repository members. For the browser panel, quit the desktop app
first, then run:

```powershell
.\BugTavern.exe serve --open
```

Press Ctrl+C to stop the server. It listens on 127.0.0.1:8791 by default.
Open the browser panel and choose a user on the login screen. Switch user only
opens the chooser (cancel or keep the same user to stay signed in without a
refresh); choosing another user or signing out clears the session and
connection caches. Other local programs must send the
login cookie or an explicit `X-BT-Actor` / `actor` identity, which is checked
against user pool membership and repository membership. If the port is busy,
use `serve --open --port 8792` or set `BT_PORT`.

## Troubleshooting

* Window missing? Check the tray, including hidden icons. Confirm that the
  entire ZIP was extracted. Check `log\ui.log` and `log\backend.log` in the
  active data directory (by default `%LOCALAPPDATA%\BugTavern\BugTavern_System`; it follows
  the legacy default, a custom data directory or `BT_DATA_DIR`). For runtime
  setup, check `log\webview2.log` in the same location.
* Restart failed? Check `log\restart.log` and `log\restart_child.log` in the
  active data directory (by default `%LOCALAPPDATA%\BugTavern\BugTavern_System`).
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

After logging in (or creating the first regular user on a fresh profile),
run these commands in PowerShell. Skip the first command if you already
created Bakery Row. Replace 1 with the card number printed by the add
command. `Agent Owl` must first be added to the user pool and to the
repository members; only the repository administrator can do that. A new
repository starts with four card types:
`Bug`, `Add`, `Imp` (improvement) and `Del` (deletion). You can rename or
delete them in repository settings; at least one type must remain. Type names
are case-sensitive. If you customized the list, run `.\bt.cmd type ls -p "Bakery Row"`
and use the exact name shown.

```powershell
.\bt.cmd project add "Bakery Row"
.\bt.cmd user add "Agent Owl" --agent
.\bt.cmd member add "Agent Owl" -p "Bakery Row"
.\bt.cmd add "Reload counts sales twice" -p "Bakery Row" --type Bug --prio P1
.\bt.cmd --as "Agent Owl" comment 1 "Reproduced after loading a save." -p "Bakery Row" --status in_progress
.\bt.cmd show 1 -p "Bakery Row"
.\bt.cmd report -p "Bakery Row" --out weekly-report.md
```

## Licenses

BugTavern uses the MIT License. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
In the portable ZIP, the licenses folder includes upstream terms and the source for pystray
under `licenses/sources/pystray/`.
