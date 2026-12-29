# Architecture

```text
BugTavern/
├── main.py                 Composition root (CLI entry; serve / ui are also dispatched here)
├── bt.cmd                  Windows launcher (uses .venv if present, otherwise system python)
├── core/                   Inside: models / state machine / use cases / report rules (zero IO, zero third-party deps)
│   ├── items/              Item model · states state machine · repository interface · ItemBoard use cases
│   ├── projects/           Project model · interface · ProjectBook · members (user pool rules) · permissions (login / system admin / repository admin / member rules)
│   ├── reports/            Reporter + WeekReport (weekly report rules)
│   ├── locales.py          Interface language rules (Simplified Chinese / Traditional Chinese / English · defaults · fallback; pure rules)
│   └── version.py          Single source of truth for the version number
├── adapters/               Outside: SQLite / CLI / HTTP / desktop shell / import-export / Windows integration
│   ├── sqlite_repo.py      SQLite implementation (items / projects / events / evidence)
│   ├── multi_store.py      Multi-database routing (one sqlite file per project) + actor scope / repository permission guards
│   ├── system_db.py        System database system.db (settings / projects / removed / read_markers / admin_log / passwords / auth_sessions; verified legacy JSON migration)
│   ├── auth.py             Optional login password hashing (stdlib scrypt + random salt) and opaque session token hashing
│   ├── data_dir.py         System data directory resolution (BT_DATA_DIR > location.json > default) and safe migration / restore
│   ├── user_settings.py    Preferences, user pool, system administrator, remembered login, sessions, password records, admin log (stored in system.db)
│   ├── workspaces.py       Repository list and removed records (stored in system.db)
│   ├── read_state.py       Per-user unread markers (stored in system.db)
│   ├── cli.py              Command line (shared by people + agents; --json)
│   ├── web_api.py          JSON API (/api/board · /api/item · /api/settings · /api/auth/* · /api/data_dir* · /api/week …)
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

- The system data directory defaults to `%LOCALAPPDATA%\BugTavern\BugTavern_System` (or `~/BugTavern/BugTavern_System`) and holds `system.db` plus a `log/` subdirectory; the parent `%LOCALAPPDATA%\BugTavern` keeps only `BugTavern_System` and one `location.json` pointer (written for default and custom locations alike; restoring default writes it back pointing at the default folder). Resolution order: `BT_DATA_DIR=<directory>` (used directly, no pointer, default untouched) > `location.json` pointer (new `<parent>/location.json`, falling back to a valid legacy `%LOCALAPPDATA%\BugTavern_System\location.json` when the new one is missing/broken) > default. First use auto-upgrades old default layouts: the previous default `%LOCALAPPDATA%\BugTavern_System` folder migrates as a whole (logs included), while an older `%LOCALAPPDATA%\BugTavern` directory holding data directly migrates only program-owned data (registered internal repositories, attachments, logs, `evidence/`, `_purge_backup`, legacy JSON / `index.db`) and preserves unknown files / unregistered repositories; failures roll back and keep the old layout readable for retry. A custom location is chosen / restored in Settings (system administrator only): the user picks a parent folder and the actual data directory is `<parent>\BugTavern_System` (a folder already named `BugTavern_System` is used directly); the parent default location keeps only `location.json` when a custom directory is active.
- `<data dir>/system.db` stores settings (including the global user pool, system administrator, remembered login / last user, injection template, locale), the repository list, removed-repository records, read markers, the append-only administrator operation log (`admin_log`, guarded by SQLite triggers), password derived records (`passwords`; salted scrypt only), and hashed session records (`auth_sessions`). Legacy `settings.json` / `workspaces.json` / `read_markers.json` are migrated once in a temporary database, verified and replaced atomically; corrupted files are skipped and left in place.
- Each repository has one SQLite file. A new repository's folder name matches the repository name exactly and defaults to `<app folder>/REPOSITORY/<repository name>/issues.db` (`<app folder>` = source root or the portable exe folder; **not** the system data directory; `BT_REPOSITORY_ROOT` overrides it for isolated tests); the UI / `--parent` / HTTP `parent` may choose another parent directory, still creating `<parent>/<repository name>/`. Names are validated as safe Windows folder names; existing names / target folders / unwritable paths are rejected without leaving partial folders or registrations. Imported or existing repositories keep their paths (legacy `<data dir>/projects/...` folders remain supported and are never migrated); renaming a repository does not move its folder. Its members and its single administrator (`meta.admin`) are stored in that database and travel with it.
- Attachments go in `attachments/<id>/` next to each repository's database file; metadata is stored in the database.
- Cross-repository card transfer keeps the source card, its old ID, events and attachment files/URLs permanently as read-only history, records the move in a `transfers` table and a `transfer` event, and allocates the target repository's next new ID with copied content, timeline and attachments (target attachment IDs/URLs; historical events carry source-origin metadata; relative `#N` references in old content stay resolved against the source repository). Source and target database changes share one cross-database SQLite transaction with canonical lock order and busy retry; attachment files are staged, hash-verified and finalized under the target repository before commit, with rollback/cleanup and idempotent retry. Transfer authorization (ordinary: both-repository member + source max ID + immutable created-event actor; both-repository administrator exception; system administrator per existing rules), target compatibility checks and the `item.transfer` audit entry are enforced server-side for CLI, HTTP and UI.
- Changing the system data directory: when the source is the managed `BugTavern_System` folder, the whole folder is migrated as a unit (all files and subdirectories copied; SQLite files via sqlite backup; verified for integrity, item counts and file completeness); when the source is a legacy-layout directory, only program-owned data (`system.db`, registered internal repositories, their `attachments/`, `_purge_backup`, `evidence/`, logs, legacy JSON / `index.db`) is migrated with logs mapped into the data directory's `log/` (collisions preserved under a suffix), and unknown files / unregistered repositories stay in place. Internal repository paths are rewritten, external repository paths (including all new repositories under `<app folder>/REPOSITORY`) are preserved, `location.json` is written, then the moved source is cleaned up; any failure rolls back and leaves the old data untouched. Unregistered repositories and private files in a legacy source directory are left in place for the user to review (never deleted automatically); program-owned logs / `evidence/` are migrated, and `evidence/` is no longer created; files the user placed inside the managed `BugTavern_System` folder travel with the folder. Commit safety: real-path comparison rejects junction / symlink aliases of the source or a containing folder; pre-existing SQLite sidecars in a legacy target are conflicts; the target carries a migration marker plus per-file fingerprints while files are staged through unique temp names and `system.db` is published last, so an interrupted default restore is never selected (the old source remains active) and can be recovered on retry; pointer write failures during restore abort and roll back; cleanup and rollback delete only manifest files whose fingerprint is unchanged and only empty directories (post-switch source writes and foreign files written into the target during rollback survive); a locked source file (Windows exclusive-open probe) cancels the migration before switching rather than leaving a false success. A corrupted new `location.json` does not mask a valid legacy pointer. The pointer write is the commit point: once the pointer reads back validly to the target (or, for restore-default, the pointer reads back pointing at the default folder; a legacy no-pointer default with a complete `system.db` also counts), later marker / hook failures never roll back the active target (the result reports `post_commit_errors`), while restore-default deletes non-active pointers first and the active pointer last so a refused deletion never removes the readable active pointer. Before switching, the marker records the owned source cleanup manifest; a committed marker left in the active directory is completed by cleaning only files whose content + `dev/ino` identity is unchanged (old default residue removed, keeping only `location.json`) and is then removed, making restore-default / second migrations proceed. Publication is exclusive (Windows rename / POSIX link, `mkdir` for dirs, exclusive initial marker) so a same-name private file appearing after the conflict check is never overwritten and survives rollback; ownership fingerprints include `dev/ino`; marker temp files are the exact `.bt-marker-<id>.tmp` of this migration and rollback never wildcard-deletes foreign `.bt-marker-*.tmp` files. The internal repository path rewrite happens on the unpublished temp `system.db` before publication (the published target database is never rewritten or opened read-write; SQLite verification uses read-only `immutable=1` URIs so foreign `-wal` / `-shm` / `-journal` files are never destroyed), any late target sidecar for a planned database is treated as a conflict and preserved while this migration's files roll back, and a committed marker left by a post-commit crash is still cleaned by `POST /api/data_dir/restore` (a normal already-default request still returns 400). Existing databases keep native SQLite recovery; migration publishes a hidden `.bt-open-credential.json` ownership credential listing the SQLite relative paths it just published, and a normal open before first successful use refuses any sidecar adjacent to those files (preserving bytes and credential across restarts; corrupted credentials fail safe) until the sidecar is removed and the first connection consumes the credential. Credential consumption is per database (system.db plus every managed internal repository DB, never external repositories), matched by platform file identity (`st_dev` / `st_ino`) with exact real-filesystem canonical path comparison as fallback (no case-folding), and resolved across lexical and physical ancestor paths and known migration roots (deduplicated by directory identity); multiple matching roots fail safely while preserving both credentials and sidecars.
- Legacy single-database bootstrap (`bugtavern.db` → `<manifest dir>/projects/<code>/issues.db`) never overwrites an existing target database or any pre-existing sidecar (`issues.db-wal`, `-shm`, `-journal`): such a project is skipped before opening/writing, without registration or counting as migrated, the target database, sidecars and attachments stay byte-for-byte unchanged, the source `bugtavern.db` is kept for a later retry, and other non-conflicting projects still migrate. Each new database is built in a unique temporary file in the same folder and published atomically (concurrent starts/publishes succeed at most once). Registering a project and clearing its `removed` tombstone happen in one `system.db` transaction (rolling back together on any failure; removing a project and writing its tombstone are likewise atomic). If registration raises at any point, the bootstrap re-reads persistent state before touching the file: a committed registration for the same target keeps the queryable database and counts as migrated; only a confirmed non-registration (or registration to another path) may reclaim the file, and only after confirming on the same open handle that it is still the exact file written (identity + SHA-256; Windows delete-on-close; POSIX has no handle-based unlink primitive, so it always keeps the file and reports `rollback_conflict`, eliminating the stat-then-remove race). A failed recheck leaves the file in place and reports `registration_unknown` in `migration_conflicts` (`{code, target, reason}`).
- Logs live in `<active data dir>/log/` (`backend.log`, `ui.log`, `webview2.log`, `restart.log`, `restart_child.log`) and follow the active data directory (default, custom or `BT_DATA_DIR`; source-mode `ui.log` is included; the parent default location keeps only `location.json` when a custom directory is active; logs migrate with the system folder and old-layout logs are migrated into `log/` during upgrade) and are rotated on demand when they exceed the size threshold. A missing-but-creatable custom directory is created by startup logging; if `<data dir>/log` is occupied by a file, logs stay in the data directory root instead of falling back to the default location; fallback to the default location happens only when the active data directory itself is unusable. Old `logs/` / `restart*.log` files in a legacy directory are program-owned and migrated into the data directory `log/` during upgrade, then cleaned up from the source.
- Copy an entire repository folder (database + `attachments/`) to migrate it, then use **Import repository** in BugTavern to relink it.

## Permissions

- Every operation runs with an actor identity from the global user pool (`core/projects/permissions.py` rules, enforced in `adapters/multi_store.py` through a thread-local actor scope used by CLI, HTTP and the desktop shell).
- Login: first regular user becomes system administrator; system administrator manages the global user pool and can view and manage every registered repository like its repository administrator (settings, members, transfer, catalog, card operations) without being added to members or replacing the repository administrator. Authority order: system administrator > repository administrator > regular user > AI Agent.
- Repository creator becomes administrator and member. The repository administrator (or the system administrator acting as administrator) can configure the repository and add / remove / reorder members, or transfer the administrator role atomically to another regular member; ordinary members can create / update / comment / attach / assign and leave. AI Agents must be pool members and repository members, and can never be administrator.
- Non-members only see repositories they belong to; board queries, feeds, reports, statistics, unread counts and attachments are filtered to visible repositories, and direct access is rejected. Truly switching users or logging out clears the server repository connection caches and UI session caches; clicking Switch user only opens the chooser, so cancelling it or keeping the same user keeps the session and page unchanged (no refresh, no cache clear, no password re-entry). UI role badges share one style; the badge beside a name shows the highest role, while repository settings → My role lists all roles held in that repository.
- Optional login passwords: regular users may protect their own username with a salted scrypt record; protected accounts require password verification on login, when switching to them, on restart and in the CLI, and cannot be obtained from remembered usernames, explicit HTTP actors, legacy raw cookies or CLI password arguments. A valid session for the same user makes login / switch a no-op (`unchanged: true`, same session, no cache clear). Session cookies hold opaque random tokens whose hashes are stored bound to the server boot; old sessions are invalidated by password changes / cancellation, rename, removal, changing to AI Agent, or restart. AI Agents cannot have passwords.
- System administrator transfer is atomic (compare-and-swap + administrator log in one transaction): only the current system administrator can hand the role to another existing regular user; AI Agents, self and invalid targets are rejected; the previous administrator immediately loses system privileges while keeping repository identities; the role stays unique.
- Administrator operation log records successful administrator actions (user pool, members, repository settings, catalogs, both levels of administrator transfer, data directory and password operations) with time, actor, action, project, target and non-secret changes. The system administrator sees all records; a repository administrator sees only administered repositories; passwords, hashes, salts and session secrets are never logged.

## Self-checks

```bash
python tests/run_all.py                # Full suite; isolates parent env and checks outer sentinel hashes
python tests/test_contract.py          # Layering contract (core does not depend on adapters / external IO)
python tests/test_win_integration.py   # Windows integration (isolated registry subkeys and temporary desktop directory)
python tests/test_settings_concurrency.py  # settings concurrent saving
python tests/test_data_dir_permissions.py  # isolated synthetic tests: system.db migration, data directory migration, login / permissions
```

All scripts under `tests/` can be run directly with Python 3.11 (some UI checks require `node` in PATH and are skipped automatically if it is missing). Tests isolate `LOCALAPPDATA`, `APPDATA`, `USERPROFILE` / `HOME` and data paths (`BT_DATA_DIR` / `BT_REPOSITORY_ROOT`) in temporary directories; `tests/run_all.py` does this from the parent process and verifies that an outer simulated real default directory (sentinel files plus an existing sentinel `TT` repository database) is unchanged by content hash after the full run.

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
