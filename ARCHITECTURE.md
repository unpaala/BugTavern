# Architecture

```text
BugTavern/
├── main.py                 Composition root (CLI entry; serve / ui are also dispatched here)
├── bt.cmd                  Windows launcher (uses .venv if present, otherwise system python)
├── core/                   Inside: models / state machine / use cases / report rules (zero IO, zero third-party deps)
│   ├── items/              Item model · states state machine · repository interface · ItemBoard use cases
│   ├── projects/           Project model · interface · ProjectBook · members (user pool / repository membership rules)
│   ├── reports/            Reporter + WeekReport (weekly report rules)
│   ├── locales.py          Interface language rules (Simplified Chinese / Traditional Chinese / English · defaults · fallback; pure rules)
│   └── version.py          Single source of truth for the version number
├── adapters/               Outside: SQLite / CLI / HTTP / desktop shell / import-export / Windows integration
│   ├── sqlite_repo.py      SQLite implementation (items / projects / events / evidence)
│   ├── multi_store.py      Multi-database routing (one sqlite file per project)
│   ├── user_settings.py    Local settings settings.json (username / user pool / injection template / interface language)
│   ├── workspaces.py       Repository list workspaces.json
│   ├── cli.py              Command line (shared by people + agents; --json)
│   ├── web_api.py          JSON API (/api/board · /api/item · /api/settings · /api/week …)
│   ├── http.py             Local HTTP (127.0.0.1:8791) + static resources
│   ├── gui.py              WebView2 frameless window (pywebview; integrated title bar; desktop shell bridge)
│   ├── win_integration.py  Windows current-user sign-in auto-start / desktop shortcut (registry + IShellLinkW)
│   ├── ledger_inject.py    AGENTS.md injection block rendering / byte-level sync / removal
│   ├── ledger_text.py      Trilingual injection block copy (zh-CN / zh-TW / en)
│   ├── runtime.py          Source / portable runtime paths and log locations
│   ├── webview2.py         Detection and consent-based installation guide when the WebView2 Runtime is missing
│   ├── tray.py             Tray icon and menu
│   ├── clock.py            Time (core only consumes strings)
│   ├── ui_text.py          UI copy lookup (desktop shell window title / tray / filters / shell errors)
│   └── ui/                 index.html · app.js · shell.js (shell-specific title bar) · style.css (fantasy tavern palette)
│                           i18n.js (trilingual runtime) · i18n.json (single trilingual key table: key → zh-CN / zh-TW / en)
├── tools/
│   ├── make_icon.py        Generates the icon and assets/logomark.png (dark wood base + cream bug shape, no outline)
│   ├── build_portable.py   Reproducible Windows x64 portable ZIP build (bundled Python / dependencies / licenses)
│   ├── launch.vbs          Launcher used by the desktop shortcut (starts the window without a console)
│   └── launch_ui.cmd       cmd wrapper called by launch.vbs (output redirected to temp\ui.log)
├── assets/logomark.png     Full-size logo matching the icon
├── bugtavern.ico           App / shortcut icon
├── packaging/portable/     Portable package top-level readme, third-party notices, and extra license texts
├── tests/                  Regression tests: contract, storage migration, CLI arguments, i18n, injection sync, Windows integration concurrency, etc.
├── AGENT_API.md            CLI / HTTP integration guide for AI agents
└── requirements-desktop.txt / requirements-build.txt
```

## Dependency direction

- `adapters → core` one-way dependency: `core/` contains only business rules and never reads or writes files, connects to SQLite, or touches UI / network.
- Change `adapters/` when the outside world changes (storage / libraries / protocols / UI / Windows interfaces); change `core/` when business rules change.

## Where data lives

- The project list lives in the config directory at `%LOCALAPPDATA%\BugTavern\workspaces.json` (override with `BT_DATA_DIR=<directory>`).
- Each project has one SQLite file, by default at `%LOCALAPPDATA%\BugTavern\projects\<project name>\issues.db`, or any folder you specify when creating / importing a project.
- Attachments go in `attachments/<id>/` next to each project's database file; metadata is stored in the database.
- Copy an entire project folder (database + `attachments/`) to migrate it, then use **Import repository** in BugTavern to relink it.

## Self-checks

```bash
python tests/test_contract.py          # Layering contract (core does not depend on adapters / external IO)
python tests/test_win_integration.py   # Windows integration (isolated registry subkeys and temporary desktop directory)
python tests/test_settings_concurrency.py  # settings concurrent saving
```

All scripts under `tests/` can be run directly with Python 3.11 (some UI checks require `node` in PATH and are skipped automatically if it is missing).

## Starting

```powershell
.\bt.cmd ui                 # Desktop window (WebView2)
.\bt.cmd serve --open       # Browser panel
.\bt.cmd ls                 # Command line
```

## Building a release

- **Build** (reproducible): on Python 3.11 x64, run `python tools/build_portable.py`. It creates a
  build venv according to `requirements-build.txt` (which includes `-r requirements-desktop.txt`)
  and produces `temp/build-portable/release/BugTavern-<version>-win-x64-portable-<commit>.zip`,
  `.sha256`, and `.build.json` (timing / size / version).
- **Public source export** (reproducible):
  `python tools/export_public_source.py --out <output-directory> --build-portable`. Specify a new
  empty directory. The script copies the whitelisted public files into `source/`, excluding Git
  history, runtime data, and local configuration. Use this source to create the public release;
  GitHub provides source downloads for the tag. Use `RELEASE_NOTES.md` as the release body and
  upload only the Windows portable ZIP and `SHA256SUMS.txt` from `release/`. Omitting
  `--build-portable` exports the source only.
