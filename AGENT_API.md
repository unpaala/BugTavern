# AGENT_API.md — Integration guide for AI agents

People and agents share the same ledger and the same entry points (CLI and HTTP API). **Do not read or write SQLite directly.**

## 1. Entry points

Quote **project names, member names, review contacts, and paths** that contain spaces with double quotes (for example `-p "Bakery Row"`, `--as "Agent Owl"`, `--owner "Big Boss"`).
In **PowerShell**, a command that starts with a quoted executable or Python path must be prefixed with the call operator `&`; **cmd / Git Bash** do not use `&`.

Below, `$BT` represents the launch command. When running the examples, replace it with the appropriate command prefix and keep the arguments that follow. For example, to run `$BT --json ls` in a source directory from PowerShell, actually type `.\bt.cmd --json ls`.

**Source version** (see the source setup steps in [GUIDE.md](GUIDE.md)). Inside the directory containing `main.py`, cmd and PowerShell can run:

```bat
.\bt.cmd --json ls -p "Bakery Row"
```

In Git Bash, run the following in the same directory:

```bash
.venv/Scripts/python.exe main.py --json ls -p "Bakery Row"
```

**Portable version** requires no Python installation. Double-click `BugTavern.exe` to open the desktop window; running it with arguments enters the CLI. Pick one terminal, and replace the sample path and repository name with your own.

PowerShell:

```powershell
& "C:\My Apps\BugTavern\BugTavern.exe" --json ls -p "Bakery Row"
```

cmd:

```bat
"C:\My Apps\BugTavern\BugTavern.exe" --json ls -p "Bakery Row"
```

Git Bash:

```bash
"/c/My Apps/BugTavern/BugTavern.exe" --json ls -p "Bakery Row"
```

> The built-in `AGENTS.md` injection block and member prompts quote project names / review contacts / member names that contain spaces. The portable injection block provides both cmd / Git Bash (`"…\BugTavern.exe"`) and PowerShell (`& "…\BugTavern.exe"`) command prefixes.

| Method | Address | When to use |
|---|---|---|
| CLI | the source `python` / `bt.cmd` above, or portable `BugTavern.exe` | Use this by default; reads the database file directly and **works even when the panel is not open** |
| HTTP JSON | `http://127.0.0.1:8791` | Only available while the panel / service is running |

## 1.1 Identity and permissions

- **Everyone comes from the global user pool.** A name must be registered under
  **Settings -> User management** by the system administrator, with kind `user`
  (regular user) or `agent` (AI Agent). Names are case-sensitive.
- **Login and switching (desktop / browser).** The login screen lists regular
  users only. The first regular user created on a fresh profile becomes the **system administrator**.
  The last choice is remembered. **Switch user** only opens the chooser without ending the current
  session: cancelling (Cancel / Esc) or keeping the current user returns to the unchanged page and
  session (no logout, no cache clear, no password re-entry). Only choosing a different user verifies
  that user (password if protected) and clears both the server-side repository connection cache and
  the UI caches; **Sign out** is a separate explicit action that clears caches and calls
  `POST /api/auth/logout`. `POST /api/auth/login` sets an `HttpOnly` opaque session cookie
  (`bt_user`); `POST /api/auth/logout` clears the session. Regular users may optionally set a login
  password (see section 3.4): protected accounts must verify the password on login, when switching
  to them and after a restart; a remembered username never bypasses verification.
- **HTTP identity.** Send the `bt_user` session cookie from login, or an explicit identity via the
  `X-BT-Actor` header, `?actor=<name>`, or body `actor`. Requests with no identity get `401`.
  A name outside the pool gets `403`. An AI Agent cannot sign in on the login screen. A protected
  account (one with a login password) cannot be obtained from an explicit actor, remembered
  username, or a legacy raw-username cookie; it requires a verified session token.
- **CLI identity.** CLI uses the remembered login user (`user_name` in settings) by default;
  `--as <name>` (or `BT_ACTOR`) selects another pool member and is **validated against the
  pool and repository membership**. Agents must use `--as <agent name>`; it must be an
  `agent` entry in the pool and a member of the repository. If the selected regular user is
  protected by a login password, the CLI prompts for the password interactively on stdin / TTY
  (never as a command-line argument); AI Agents and passwordless users are unchanged.
- **Authority order:** system administrator > repository administrator >
  ordinary user > AI Agent. The **system administrator** manages the global user pool **and can
  view and manage every registered repository like its repository administrator**, including
  repositories where the system administrator is not a member: repository settings, card types,
  tag catalog, AGENTS.md injection, card operations, member add / remove / reorder, and transfer
  of the repository administrator role. System administrator authority is independent of
  membership: the system administrator is never added to members automatically and never replaces
  the repository administrator. Each repository still keeps its single regular-user
  administrator (stored in `meta.admin`, travelling with `issues.db`); the system administrator
  cannot be removed from the pool or changed to an AI Agent.
- **Repository administrator and members** live in each repository's own `issues.db` (they
  travel with the database file). The creator of a repository is its administrator and a
  member. The repository administrator (or the system administrator acting as administrator) can
  configure the repository (name / alias / CODE link, card types, tag catalog, member add /
  remove / reorder), and transfer the administrator role atomically to another regular member.
  After transfer the old administrator becomes an ordinary member. The administrator cannot leave
  or remove themselves before transferring. Ordinary members can view, create cards, update,
  comment, attach files, assign owners, and leave the repository by themselves. Card owners and
  historical event authors are preserved when a member leaves or is removed.
- **Visibility.** Ordinary users (non-system-administrators) and AI Agents see only repositories
  where they are members: project list, board, feed, stats, weekly report, unread, member / tag /
  type lists and attachments include only those repositories, and direct access by project
  returns `403`. The **system administrator** sees and manages every registered repository, even
  without membership (the system administrator role is never written into members or `meta.admin`).
- **Roles in the UI.** The current identity and the user / repository member lists show short
  role labels by precedence: system administrator (`system admin`) > repository administrator
  (`repo admin`) > ordinary member (`member`) > AI Agent (`AI`); an ordinary user outside a
  repository context shows `user` (the labels are localized in Simplified Chinese, Traditional
  Chinese and English). Hovering shows the full role name. Labels refresh after switching users /
  repositories.
- **Status codes.** `401` = no login identity; `403` = identity / role / membership denied;
  `400` = validation error; `404` = not found (also used when a non-member has no access to
  an item without a project, or an item is hidden).

## 2. Item IDs

IDs increment **within each project** starting at `#1`; different projects may reuse the same number (project A can have #1, and project B can also have #1).

- Input forms are equivalent: `12` = `#12` = `BT-12`. **In bash, `#` starts a comment, so writing `12` directly is simplest.**
- IDs are assigned by the program — **do not invent them**; numbers are never reused. Cross-repository transfer keeps the source project's old ID permanently as read-only history and allocates the target repository's next new ID; see section 3.5.
- Always **include the project** when operating on an ID: CLI `-p <project>`, HTTP `project=<project>`. If no project is given and the same ID exists in multiple projects, the command reports an explicit error instead of guessing.

## 3. Reading

| What you want | CLI | HTTP |
|---|---|---|
| What's new (incremental event stream) | `$BT --json feed --since 2026-12-01T00:00 --limit 200` | `GET /api/feed?since=…&limit=200` |
| Show one item (including timeline + attachments) | `$BT --json show 12 -p MistValley` | `GET /api/item?id=12&project=MistValley` |
| List items | `$BT --json ls -p MistValley --tag export --all` | `GET /api/board?project=MistValley&tag=export&all=1` |
| Project tags (with `description`) | `$BT --json tag ls -p MistValley` | `GET /api/tags?project=MistValley` |
| Project card types (with `description`) | `$BT --json type ls -p MistValley` | `GET /api/types?project=MistValley` |
| Card type templates (default + custom) | — | `GET /api/type/templates` |
| Repository members (with `kind` / `kind_label`; options for assignee) | `$BT --json member ls -p MistValley` | `GET /api/members?project=MistValley` |
| Global user pool (name / type `user` for a regular user · `agent` for an AI Agent / whether it's me / repositories) | `$BT --json user ls` | `GET /api/users` (system administrator only; repository mappings list only visible repositories) |
| Project list (visible repositories only) | `$BT --json project ls` | `GET /api/projects` |
| Open-item counts | `$BT --json stats` | `GET /api/stats` |
| Weekly report | `$BT --json report --range 2026-11-24..2026-11-30` | `GET /api/week?start=&end=&project=&as_of=` (dates strictly `YYYY-MM-DD` — compact `20261227` is rejected; `start` and `end` are inclusive and must be given together; defaults to this week; invalid date/format or `start > end` → `400`) |
| Statuses and legal transitions | — | `GET /api/meta` → `transitions` |
| Health check (is the service alive, version, data directory) | — | `GET /api/health` → `{"ok", "version", "data_dir", "projects", "items", "pid", "code", "code_now", "ui_code"}` (counts cover only the current identity's visible repositories; the last 4 are the backend process ID + code fingerprints) |
| Login status / regular-user picker | — | `GET /api/auth/status`, `GET /api/auth/users` (no login required; also works on the login screen) |
| System data directory info | — | `GET /api/data_dir` (requires login; includes `mode` = `default` / `custom` / `env`, `can_change`, `is_system_admin`) |

Each `feed` entry looks like this (`kind` is one of `created / changed / status / comment`):

```json
{"item": "#12", "title": "Night-watch log occasionally missing", "status": "in_progress",
 "project": "MistValley", "project_name": "MistValley",
 "at": "2026-12-01T15:04:05", "kind": "comment", "actor": "Scout",
 "payload": {"text": "After replacing the lantern, the north gate watch is stable",
             "attachments": [{"id": 3, "name": "lantern.png", "size": 78,
                              "is_image": true, "url": "/api/file?p=…&id=3"}]}}
```

Image / attachment download: `GET /api/file?p=<project code>&id=<attachment id>` (the `url` field is already complete — just prepend the host).

**Panel-only endpoints that agents should not call**: `POST /api/attachment/reveal` (locates an attachment in Explorer and pops up a window on the user's desktop), `GET /api/settings` (UI preferences, not project data).

> Interface language follow-up: the interface language (`zh-CN` / `zh-TW` / `en`) is stored in the `locale` setting.
> Interface text, the built-in AGENTS.md injection template / preview / write, and Agent prompts all follow the selected language (custom injection templates keep their original text).
> `GET /api/settings` returns it; `POST /api/settings {locale}` is only for the panel to switch languages (it does not touch the username).
> When the language changes, the app automatically synchronizes linked default injection blocks that it can confirm are auto-generated (failed items keep their original text and can be retried individually).
> CLI output / JSON / HTTP protocol / card data, as well as command flags / status codes, do not change with the language; agents neither need to nor should change `locale`.

## 3.1 Card types / tags / priority

**Check the catalogs before starting work or creating a card** (`--json` output includes `description`). Repositories with a linked AGENTS.md also get the current types, tags, and priority order injected into the iteration ledger block automatically.

### Card type rules (only the repository administrator or the system administrator can modify them; AI Agents never)

- **Only the repository administrator or the system administrator can create, rename, delete, edit descriptions of, reorder, or apply templates for card types.** AI Agents can never be administrator. Ordinary non-admin members, AI Agents, and non-members (other than the system administrator) are rejected (`403` / CLI non-zero).
- Creating a card must use one of the project's existing card types: run `$BT --json type ls -p <project>` and read each type's `description` before choosing; do not guess from the name. Types without a description show as empty; rather than mislabel, ask the user.
- Type descriptions are maintained by the repository administrator or the system administrator via right-click -> **Edit description...** in repository settings (`bt type desc` / `POST /api/type/description`; non-admin / agent calls are rejected).
- Only the repository administrator or the system administrator may apply card type templates. To add the default types (`Bug`, `Add`, `Imp` and `Del`), omit the template name: `$BT type apply -p "Bakery Row"`. For the HTTP endpoint, use the exact template name returned by `GET /api/type/templates`. Saving / removing custom templates (`/api/type/template/save|remove`) is restricted to the system administrator.

### Tag rules (prefer reuse; select / create only when creating a card)

- **Prefer existing tags**: first run `$BT --json tag ls -p <project>` and find the best match by name + `description`; create a new one only if nothing matches.
- Agents **may create tags, but must include a short description**: `$BT tag add "export" "Handles export functionality" -p <project>`, or `POST /api/tag` (`{project, name, description}`).
- **Select / create tags only when creating a card**: when creating a card, use existing tags with `--tag <name>` / `tags: ["<name>"]`; to create a new tag at the same time, add `--tag-desc <new tag>=<short description>` to the CLI, or `"tag_descriptions": {"<new tag>": "<short description>"}` to HTTP (a new tag without a description is rejected).
- **Do not modify the tags of existing cards**: requests to `set`/`comment`/`/api/item/update`/`/api/item/comment` that change `tags` on an existing card are rejected for agents. Renaming / deleting / editing descriptions of / reordering the tag catalog is reserved for the repository administrator (or the system administrator) (`tag rename/rm/desc`, `/api/tag/rename|remove|description|reorder`; ordinary non-admin members and agents are rejected).

### Priority order (order for picking and completing cards)

`P0` > `P1` > `P2` > `P3` > no priority (unset).

- Do P0 first, then P1, P2, P3, and finally items with no priority; finished (`closed`) items sink to the bottom and do not count.
- Non-closed cards from `ls` / `GET /api/board` are already ordered as "higher priority first → newest update first" (within the same priority, newer first); take them in returned order.
- Do not compute scores for priorities or change the priority-order rules yourself; P0–P3 / leaving it blank is decided by a person.

### 3.2 User pool / login / repository permissions

- **Users are first registered in the global user pool** (Settings -> User management; CLI `bt user`, HTTP `/api/user*`), with two types: `user` for a regular user / `agent` for an AI Agent (only AI Agents have **View prompt...** on right-click in the UI). The pool is stored in the system data directory's `system.db` (`settings` table).
- **The first regular user becomes the system administrator** (first login on a fresh profile, or the local remembered username when upgrading existing data). **Only the system administrator maintains the user pool**: `bt user add/rm/rename/kind` and `POST /api/user*` require the system administrator (regular user); AI Agents and ordinary non-admin members are rejected (`403` / CLI non-zero). The system administrator can also view and manage every registered repository like its repository administrator (settings, member add / remove / reorder, administrator transfer, card types / tags, card operations), without being a member; this authority never adds the system administrator to members and never replaces the repository administrator.
- **Repository members can only be added from the pool**: `bt member add "Reviewer" -p <project>` / `POST /api/member` requires the name to already exist in the user pool and requires the caller to be that repository's administrator (or the system administrator); otherwise it is rejected. **Only the repository administrator or the system administrator can add / remove / reorder members** (`bt member add/rm`, `POST /api/member`, `/api/member/remove`, `/api/member/reorder`).
- **Repository administrator**: the creator of a new repository (`bt project add` / `POST /api/project`) becomes its administrator and a member. The unique administrator is stored in that repository's `issues.db` (`meta.admin`) and travels with the database file. AI Agents can never be repository administrator; AI Agents cannot create / import repositories.
- **Transfer and leave**: the administrator (or the system administrator acting as administrator) may atomically transfer the role to another regular member of the same repository (`bt member transfer "NewAdmin" -p <project>` / `POST /api/member/transfer_admin` or `/api/member/transfer`); the old administrator becomes an ordinary member. An administrator cannot leave or remove themselves before transferring. Ordinary members may leave by themselves (`bt member leave -p <project>` / `POST /api/member/leave`). Every repository must keep at least one member (the administrator).
- **What members can do**: ordinary members (and AI Agent members using `--as <name>`) can view the repository, create cards, update fields / status, comment, attach files and assign owners. Changing repository settings (name / alias / CODE link / types / tag catalog / member management) is administrator-only (or the system administrator). Card owners and historical event authors are kept unchanged when a member is removed or leaves.
- Each entry from `$BT member ls` / `GET /api/members` includes `kind` (`user` / `agent`), `kind_label` (display text only; use `kind` for program logic), `admin` (whether this member is the repository administrator), `system_admin` (whether this member is the system administrator), and `role` (`system_admin`, `repo_admin`, `member`, or `agent`; project entries from `GET /api/projects` also carry `role`). `GET /api/users` entries include `role` (`system_admin` / `user` / `agent`) and `has_password` (boolean only; never password material). `GET /api/auth/users` entries also include `role`, `system_admin`, and `has_password`. In the UI, role badges share one badge style everywhere; the badge next to a name shows the highest role, while repository settings → **My role** lists every role the current user holds in that repository (for example `System administrator · Repository administrator`).
- Renaming in the pool (`bt user rename <old> --to <new>` / `POST /api/user/rename`) renames all repository memberships, repository administrators, card assignments and the system administrator together; renaming to an existing user's name merges the two users. The administrator cannot be removed from the pool or changed to an AI Agent without transferring the repository administrator role first. A password record follows the user on rename; merging into a user without a password carries the old password over, while an existing target password is kept. Renaming, changing a user to AI Agent, removing a user, or setting / changing / cancelling a password revokes that user's old sessions.
- **Upgrade behavior**: existing repositories keep their members. The first upgrade after this change assigns the local remembered username (or the first regular member) as administrator when `meta.admin` is missing, and never overwrites an administrator that has already been transferred. No personal identity is hardcoded in the code.

## 3.3 Login, session and system data directory

- **Desktop / browser login**: select a regular user on the login screen; the last choice is remembered. `POST /api/auth/login` and `POST /api/auth/switch` accept `{"name": "..."}` (plus `"password"` for a protected account) and return `Set-Cookie: bt_user=...` with an `HttpOnly` random session token; logout is `POST /api/auth/logout`. A protected account without a password is rejected (`400`), and with a wrong password is rejected (`403`). When the request already carries a valid session for the **same** user, `login` / `switch` are a no-op: `200` with `"unchanged": true`, no new `Set-Cookie`, no password prompt, and the connection cache is kept (so cancelling a switch or keeping the current user never signs out or refreshes). Switching to a **different** user clears server-side repository connection caches and the UI session caches; logging out does the same. `GET /api/auth/status` reports `{authenticated, user, kind, last_user, system_admin, is_system_admin, has_password, pool_empty, regular_users, auto_login, locale}`. `auto_login` is the remembered last user (`settings.user_name`, set at the last login and cleared by an explicit logout) only when that user is still a regular pool member without a login password; the desktop/browser UI uses it at startup to sign in through `POST /api/auth/login` instead of showing the login screen first. A protected account, first run, an explicit logout, or a removed/AI user leaves `auto_login` empty, so the login screen appears as before and normal verification applies. `GET /api/auth/users` lists regular users with `role`, `system_admin`, `has_password`, and `last`.
- **HTTP identity for scripts**: send the `bt_user` session cookie, or pass an explicit identity with `X-BT-Actor: <name>`, `?actor=<name>`, or body `"actor": "<name>"`. Explicit identity is validated against the user pool and repository membership. A protected account cannot be obtained from an explicit actor, `X-BT-Actor`, query / body actor, remembered username, or a legacy raw-username cookie without a valid verified session (`401` / `403`). There is no implicit anonymous access to repository data (`401` when login is required).
- **System data directory**: default `%LOCALAPPDATA%\BugTavern\BugTavern_System` (or `~/BugTavern/BugTavern_System`) — the folder holds `system.db` and a `log/` subdirectory; the parent `%LOCALAPPDATA%\BugTavern` keeps only `BugTavern_System` and one `location.json` pointer (written for both default and custom locations; restoring default writes it back pointing at the default folder). `BT_DATA_DIR` has highest priority and is used directly as the data directory (no pointer written, default locations untouched). Legacy pointer compatibility: `%LOCALAPPDATA%\BugTavern_System\location.json` is still read and migrated to the new pointer. First use auto-upgrades old default layouts into the new default: the previous default `%LOCALAPPDATA%\BugTavern_System` folder moves as a whole (including logs), while an even older `%LOCALAPPDATA%\BugTavern` directory holding data directly migrates only program-owned data (registered internal repositories + attachments, logs, `evidence/`, `_purge_backup`, legacy JSON / `index.db`), leaving unknown files and unregistered repositories in place; failures roll back and keep the old layout readable for retry. `settings`, repository list / removed tombstones, read markers, administrator operation log (`admin_log`), password derived records (`passwords`), and hashed session records (`auth_sessions`) are stored in `<data dir>/system.db`; legacy `settings.json` / `workspaces.json` / `read_markers.json` are migrated with verification and then removed.
- **Changing / restoring the data directory**: `POST /api/data_dir/change` with `{"path": "<parent folder>"}` and `POST /api/data_dir/restore` (system administrator only). The actual data directory is `<parent>\BugTavern_System` (or the chosen folder itself when it is already named `BugTavern_System`); the response `result.to` reports it. When the source is the managed `BugTavern_System` folder, the whole folder is migrated as a unit (all files and subdirectories; SQLite databases via sqlite backup); when the source is a legacy-layout directory, only software-owned data (`system.db`, registered internal repositories, their `attachments/`, `_purge_backup`) is migrated and unknown files / unregistered repositories stay in place. Internal repository paths are rewritten, external repository paths are preserved, `location.json` is written in the parent folder (restoring default writes it pointing at the default folder), logs and other program-owned files travel with the migration, and any failure rolls back with the old data untouched. Migration is crash-safe: paths are compared by real path (Windows junctions / symlinks cannot alias the source or a containing folder); pre-existing SQLite sidecars in a legacy target are conflicts and are never opened or modified; the target carries a `.bt-data-dir-migration.json` marker and per-file fingerprints while files are written through unique temp names with `system.db` published last; an incomplete default target is never selected; cleanup/rollback only delete manifest files whose fingerprint is unchanged, and a held Windows handle on a source SQLite file cancels the migration before switching. The pointer write is the commit point: after the pointer reads back validly to the target (or restore-default has no pointer and a complete default `system.db`), later marker / hook failures never roll back the active target. Publication is exclusive (a same-name private target file is never overwritten), and rollback removes only this migration's exact marker temp file. The internal repository path rewrite happens on the unpublished temp `system.db` before publication; verification opens target SQLite databases read-only immutable (never destroys concurrent `-wal` / `-shm` / `-journal` sidecars); late foreign sidecars for planned databases are preserved target conflicts. Existing databases use native SQLite recovery; migration publishes a hidden `.bt-open-credential.json` ownership credential listing the SQLite files it just published, and a normal open before first successful use refuses any sidecar adjacent to those files (preserving bytes and the credential across restarts; corrupted credentials fail safe) until the sidecar is removed and the first connection consumes the credential. Credential consumption is per database (system.db and each managed internal repository separately), matched by platform file identity (`st_dev` / `st_ino`) with exact real-filesystem canonical path comparison as fallback (no string case-folding), and resolved across lexical and physical ancestor paths and known migration roots so junctions / case variants hit the same record while distinct files are never conflated. When `BT_DATA_DIR` is set, changing the directory is rejected (`400`).
- **Data directory contents**: `system.db` (settings, user pool, system administrator, repository list / removed records, read markers, administrator operation log, password derived records, hashed session tokens), `log/` (`backend.log`, `ui.log`, `webview2.log`, `restart.log`, `restart_child.log`), legacy internal repositories under `projects/<name>/issues.db` with attachments next to each database, and `_purge_backup`. A target `BugTavern_System` folder with existing content is reported as a conflict; an unrelated parent folder is fine and its other entries are untouched. Logs (including source-mode `ui.log`) live in the active data directory's `log/` and are rotated on demand; when a custom / `BT_DATA_DIR` directory is active, the parent default location keeps only the `location.json` pointer. A missing-but-creatable custom directory is created by startup logging. If `<data dir>/log` is occupied by a regular file, logs stay in the data directory root instead of falling back to the default location; logs fall back to the default location only if the active data directory itself is unusable. Program-owned logs (`log/`, `logs/`, `restart*.log`), `evidence/` and legacy config/data in a legacy source directory are migrated (logs into the data directory `log/`, collisions preserved under a suffix) and then cleaned up; unknown files, unregistered repositories and private files stay in place untouched.

## 3.4 Administrator operation log, system administrator transfer and optional passwords

### Administrator operation log

- **Append-only.** Administrator operations are recorded in `system.db` table `admin_log`; SQLite triggers reject `UPDATE admin_log` and `DELETE admin_log` immediately. Each entry has time, actor, action, optional repository code / name, target, and necessary non-secret changes (JSON). Never write password material, hashes, salts, session tokens, cookies or other secrets to the log; sensitive keys are stripped before writing.
- **Coverage.** User pool add / rename / merge / kind / remove; system administrator transfer; repository member add / remove / leave / reorder and repository administrator transfer; repository add / rename / update / remove / import / AGENTS.md link / unlink; card type and tag catalog add / remove / rename / description / reorder / apply template; custom card type template save / remove; global template settings updates; data directory change / restore; password set / change / cancel (action and actor only). Successful mutations append a matching record; failed operations do not append.
- **Visibility.** The system administrator sees the global log (optionally filtered by project). A repository administrator sees only records for repositories they currently administer (optionally filtered by one of their administered projects). Ordinary members, AI Agents and anonymous requests are rejected (`403` / `401`). For a repository administrator's view, `item.transfer` entries reuse the same target/source repository visibility rules as card reads: if the target repository is not currently visible, target project/ID/attachment-count fields are removed from `target` / `changes` (with `changes.target_hidden: true`); if the source repository is not visible, source-side fields are removed (`changes.source_hidden: true`). The system administrator still sees the full transfer audit record.
- **Reading.** CLI: `$BT log [-p <project>] [--limit N] [--json]` (newest first; `--as` / remembered user applies). HTTP: `GET /api/admin_log?project=<code or alias>&limit=N` (default 200, maximum 1000). Entry shape: `{id, at, actor, action, project, project_name, target, changes}`.

### System administrator transfer

- **Rule.** The current system administrator can atomically transfer the role to another existing regular user in the pool. AI Agents, the current administrator themselves, empty names, and names not in the pool are rejected (`400`); non-system-administrators are rejected (`403`). The role always stays unique.
- **API / CLI.** HTTP `POST /api/system_admin/transfer` with `{"name": "<new system administrator>"}` (aliases `new_admin`, `to`); CLI `$BT sysadmin transfer "<new system administrator>" [--json]`. Success returns `{ok, previous, admin}` and appends a `system_admin.transfer` record in the same transaction as the setting change (compare-and-swap; only one concurrent transfer can win).
- **Effect.** Existing sessions are evaluated against the current role dynamically: the previous system administrator immediately loses system privileges while keeping their independent repository memberships / repository administrator roles, and the new system administrator immediately gains global rights without being added to repository members or replacing any repository administrator. The choice persists across restarts. A protected system administrator still needs a verified session / CLI password to call this endpoint.

### Optional login passwords

- **Scope.** Any regular user (ordinary user, repository administrator or system administrator) may set, change or cancel their own login password; passwords are optional and default off for existing users. AI Agents cannot have login passwords. Passwords are never passed as command-line arguments or environment variables.
- **Storage.** Passwords are stored only as salted slow-hash derived records (`scrypt`, random salt; stored in `system.db` table `passwords`), never plaintext or reversible ciphertext. Session cookies contain a random opaque token; `system.db` table `auth_sessions` stores only its SHA-256 hash and is bound to the current server instance, so a restart invalidates old sessions. Passwords, derived records and session tokens are never returned by the API or written to the administrator log.
- **Protected accounts.** Login and switching require the password (`400` missing, `403` wrong). The remembered username alone never bypasses verification, including after a restart. HTTP requests without a verified session token cannot obtain a protected identity via `X-BT-Actor`, query / body actor, or a legacy raw-username cookie. Setting / changing / cancelling a password, renaming the user, changing the user to AI Agent, removing the user, or restarting invalidates old sessions; password changes and cancellation issue a fresh session cookie to the current verified request.
- **Password endpoints.** All require a real verified session cookie for the same actor. `POST /api/password/set` (`new_password`; rejected if a password is already set) → `{ok, has_password}`; `POST /api/password/change` (`current_password`, `new_password`); `POST /api/password/cancel` (`current_password`) → `{ok, has_password}`. Missing current password is `400`; wrong current password is `403`; the new password must be a non-empty string of at most 128 characters without control characters.
- **CLI.** `$BT password set|change|cancel` manages the selected user's own password by prompting interactively (TTY uses hidden input; piped stdin reads one line per prompt). Protected commands prompt for the password before running; wrong / missing input exits non-zero. AI Agents and passwordless regular users keep their existing `--as` / remembered-username behavior. `bt --password ...` and similar options are rejected as unknown arguments.
- **UI wording.** Settings shows the current password status and Set / Change / Cancel buttons (with a modal and old-password field where required); the login screen shows a password field when a protected user is selected; Settings shows the administrator operation log and the system administrator transfer control (selection plus explicit confirmation). All new text is available in Simplified Chinese, Traditional Chinese and English.

## 3.5 Cross-repository card transfer (formal transfer: keep old ID and history)

- **Semantics.** `POST /api/item/transfer` with `{id, project, target}` (aliases `target_project`, `to`) / `$BT transfer <id> -p <source> --to <target> [--json]` formally transfers a card. The **source card keeps its old ID permanently** (never released or reused), stays as **read-only history**, and keeps its original fields, events, attachment files and old attachment URLs readable; edit / comment / attach / reattribute / status / re-transfer of a transferred source card are rejected by the server. A `transfer` event and a `transfers` row record the move, and `moved_to_project` / `moved_to_id` / `moved_at` / `moved_by` give an explicit redirect (`GET /api/item` includes a `transfer` object with `moved_to` / `moved_from` / `can_transfer` / `targets`).
- **Target card.** The target repository allocates its next new ID and receives a copy of the current fields (title, description, kind, author, status, priority, owner, due, tags, links, timestamps) plus the original timeline / comments / attachments. The target card is editable and its new events belong to the target repository. Source history events and attachments are copied with `origin_project` / `origin_item_id` metadata on the copied events; relative `#N` references in original content/comments still resolve against the **source** project, not the target card with the same number. Attachment bytes are copied to target `attachments/<new id>/` and referenced with target attachment IDs / URLs; source attachment files and URLs remain untouched, so old external links never point to a wrong card or file. Target card replies carry `moved_from_project` / `moved_from_id` / `moved_at` / `moved_by` and a `transfer` object.
- **Authorization (server-side for CLI / HTTP / UI).** An ordinary operator may transfer only if: (1) they are a current member of both source and target repositories (existing member rules apply to AI Agents too; no extra privilege), (2) the card is the source repository's current maximum ID (source card stays, so nothing is freed), and (3) the immutable actor of the card's `created` event equals the operator (`reattribute` changing `author` cannot unlock transfer). The both-repository-administrator exception applies only to a regular user who is repository administrator of **both** source and target; an administrator of only one side falls back to the ordinary rule. System administrators keep the existing all-repository authority. Same-repository transfer and transferring an already-transferred source card are rejected.
- **Target compatibility.** Before any mutation the server checks that a non-Spark card has an owner who is a current member of the target repository, that `kind` exists in the target type catalog, and that every tag exists in the target tag catalog. Any incompatibility returns an explicit error (`400`) and leaves the source card untouched; fields are never silently dropped.
- **Consistency / retries.** Source and target writes happen in one cross-database SQLite transaction (attached DBs, canonical path lock order, `BEGIN IMMEDIATE`, busy retry). Attachment files are copied into a staging area and verified before being finalized in the target folder; any failure rolls back both databases and removes files created by this attempt. A repeated request after a successful transfer to the same target is idempotent and returns the existing target (`already_moved: true`), but **current source and target access is re-checked first**: if either repository is no longer visible to the caller the retry is rejected (`403`) without revealing target metadata. Legacy project-less item resolution (including `transfer` without `project`) searches only the caller's authorized repository set, matching `show` / `get` visibility, so same-number cards in invisible repositories neither cause false ambiguity nor get selected. Concurrent transfers allocate distinct target IDs and only one transfer of the same source succeeds. Successful transfers append an `item.transfer` administrator-log entry (`changes` records source/target project and IDs). The audit row is backed by persisted transfer data plus a deterministic `admin_log` dedupe key: if a process exits after both databases commit but before writing the audit entry, later retries (including concurrent retries) backfill **exactly one** entry. Staging cleanup and orphan attachment recovery only remove regular files whose size and SHA-256 match the marker manifest, and every deleted attachment / marker / control file is re-verified and marked delete-on-close on the same open handle (Windows `SetFileInformationByHandle`; no verify-then-delete-by-path); staged directories and the shared cross-process staging lock are held from ownership verification through disposal, with directories locked by a handle and removed only when empty. Unknown or changed files (and unknown subdirectories) are preserved, directories are removed only when empty, and an orphan directory with leftovers is not overwritten. Staging cleanup on retry only removes directories proven to belong to the same interrupted transfer and currently inactive (matching token/source/target marker plus an acquirable cross-process lock); unrelated files, invalid markers, or active staging are left untouched. Platforms without equivalent handle-bound disposal (for example POSIX), directories that cannot be confirmed as plain directories (links / reparse points), or objects whose identity/type cannot be confirmed preserve the files and return explicit diagnostics (`unsupported_platform`, `unsafe_directory`, `identity_changed`, `bound_open_failed`, etc.) via exception notes, staging `cleanup_diagnostics`, or a transfer result's `cleanup_diagnostics`. When such a platform retains an uncommitted finalized attachment directory, a normal retry read-only verifies that directory's marker ownership, preserves the old directory and files, skips that number, and continues at the next safe available target number without creating a placeholder card, reusing the skipped number, or duplicating the audit entry; stale reclaim acquires an existing lock read-only without initializing or writing it before marker/path/ownership verification, so an unknown empty lock file stays empty and unverifiable staging is preserved.
- **Visibility / references on read surfaces.** When the caller currently cannot see the other repository, read APIs, CLI output, feed, and the UI strip the hidden repository's project code/name/ID and remove jump actions: a source-only caller sees a generic "moved out" read-only state with `moved_to_project` empty and `transfer.moved_to == null`; a target-only caller sees a generic origin hint with `moved_from_project` empty, no `origin_project` on copied events, and the incoming transfer payload reduced to `{"direction": "in", "hidden": true}` (the source card's outgoing event is similarly hidden). `GET /api/item` adds `description_refs` and per-event `refs` maps keyed by canonical `#N`; an entry exposes `{project, id, visible, exists}` only when the caller can currently see the reference's repository (old target-card description / copied events resolve against the source repository; new target-card content resolves against the target repository), otherwise just `{visible: false}`. The UI renders only visible+existing references as safely escaped clickable links that navigate through the normal `GET /api/item` endpoint (server re-checks access); user text is escaped and never rendered as raw HTML.

## 4. Writing

| What you want | CLI | HTTP |
|---|---|---|
| Check which cards are waiting for your reply | `$BT --as Scout inbox -p "Bakery Row"` | List open cards with `GET /api/board?project=Bakery%20Row`. For each card, fetch `GET /api/item?project=Bakery%20Row&id=1` with its own ID. Skip empty timelines and cards whose last event has `actor` equal to your name. |
| Record a bug / task | `$BT add "Title" -p <project> --type Bug --prio P1 --tag export --desc "Symptoms / Environment / Reproduction / Expected"`; for new tags add `--tag-desc <new tag>=<short description>` | `POST /api/item` (new tags go in `tag_descriptions: {name: description}`) |
| Record a spark (Spark) | `$BT add "An idea" -p <project> --spark --desc "Save it for later"` | `POST /api/item` (`spark: true`) |
| Create a tag (agents may create, **must include description**) | `$BT tag add "export" "Handles export functionality" -p <project>` | `POST /api/tag` (`project` + `name` + `description`) |
| Delete / rename / edit description of a tag (**user only**) | `$BT tag rm "export" -p <project>` / `$BT tag rename <old> --to <new> -p <project>` / `$BT tag desc "export" "Description" -p <project>` | `POST /api/tag/remove` / `/api/tag/rename` / `/api/tag/description` (agents rejected) |
| Create / delete / rename / edit description of card types (**user only, agents rejected**) | `$BT type add "Feature" "New feature or capability" -p <project>` / `$BT type rm "Feature" -p <project>` / `$BT type desc "Feature" "Description" -p <project>` | `POST /api/type` / `/api/type/remove` / `/api/type/rename` / `/api/type/description` (the last two also need `name` + `description` / `new_name`) |
| Apply a card type template (**user only**) | `$BT type apply -p <project>` | `POST /api/type/template/apply` (`project` + `name`; types with the same name are skipped) |
| Create / edit / delete custom templates (**user only**) | — (managed under **Apply template** in the UI) | `POST /api/type/template/save` (`name` + `types`; include `original` when editing) / `/api/type/template/remove` (`name`); at most 64, the default template cannot be edited |
| User pool: add / rename / change type / delete (**system administrator only; AI Agents and non-admin members rejected**) | `$BT user add "Reviewer" --agent` / `$BT user rename <old name> --to <new name>` / `$BT user kind "Reviewer" agent` / `$BT user rm "Zhang San"` | `POST /api/user` (`name` + `kind`) / `/api/user/rename` (`name` + `new_name`; renaming to an existing name merges and returns `merged`) / `/api/user/kind` (`name` + `kind`) / `/api/user/remove` (`name`) |
| Repository members: add / remove (**repository administrator or system administrator**) / leave (**ordinary members**) / transfer administrator (**current administrator or system administrator -> another regular member**) | `$BT member add "Reviewer" -p <project>` / `$BT member rm "Reviewer" -p <project>` / `$BT --as Reviewer member leave -p <project>` / `$BT member transfer "NewAdmin" -p <project>` | `POST /api/member` / `POST /api/member/remove` / `POST /api/member/leave` / `POST /api/member/transfer_admin` (alias `/api/member/transfer`) |
| Login / logout / switch (desktop or browser) | — | `POST /api/auth/login`, `/api/auth/switch` (`{"name": "..."}`, plus `"password"` for protected accounts), `/api/auth/logout`; `GET /api/auth/status`, `GET /api/auth/users` |
| Optional login password: set / change / cancel own password (**regular users only; interactive input, never a CLI password argument**) | `$BT password set` / `$BT password change` / `$BT password cancel` (interactive prompt; protected CLI commands also prompt) | `POST /api/password/set` (`new_password`) / `/api/password/change` (`current_password` + `new_password`) / `/api/password/cancel` (`current_password`); requires a real session cookie |
| View administrator operation log (**system administrator: global; repository administrator: administered repositories only**) | `$BT log [-p <project>] [--limit N] [--json]` | `GET /api/admin_log?project=<code or alias>&limit=200` |
| Transfer system administrator (**current system administrator -> another existing regular user; AI / self / invalid rejected**) | `$BT sysadmin transfer "<new system administrator>" [--json]` | `POST /api/system_admin/transfer` (`name`, aliases `new_admin` / `to`); returns `{ok, previous, admin}` |
| Data directory: change / restore default (**system administrator; rejected when `BT_DATA_DIR` is set**) | — | `POST /api/data_dir/change` (`path`) / `POST /api/data_dir/restore`; `GET /api/data_dir` |
| Rename a tag / type (items update too, **user only**) | `$BT tag rename <old name> --to <new name> -p <project>` / `$BT type rename <old name> --to <new name> -p <project>` | `POST /api/tag/rename` / `POST /api/type/rename` (`name` + `new_name`); if the new name matches an existing tag / type, the two merge (items switch to the existing one and the renamed one is deleted), returning `merged: true` |
| Drag-reorder a settings list | — (GUI only) | `POST /api/type/reorder`, `POST /api/tag/reorder`, `POST /api/member/reorder` (`project` + `order` = the **complete** new order of the existing list) |
| Create a project (**regular pool user only; creator becomes repository administrator + member; AI Agents rejected**) | `$BT project add "<project name>" --alias xx [--parent D:\ledgers]` (legacy `--db <path>` still accepted) | `POST /api/project` (`name` + optional `alias` / `parent` / `repo` / `agents_md`; legacy `db` still accepted) |
| Link AGENTS.md (inject iteration instructions) | `$BT project link <project> --repo D:\repo [--agents D:\repo\AGENTS.md]` | `POST /api/project/link_agents` (`code` + `repo` / `agents_md`) |
| Unlink (remove the injected block) | `$BT project unlink <project>` | `POST /api/project/unlink_agents` (`code`) |
| **Post an update (recommended)** | `$BT comment 12 "Fixed" -p <project> --status in_progress --prio P0 --type Bug --owner me --due 2026-12-10 --tag export --image shot.png` | `POST /api/item/comment` |
| Change status | `$BT mv 12 in_progress -p <project> --note "Starting investigation"` | `POST /api/item/move` |
| Change fields | `$BT set 12 priority=P0 owner=me -p <project>` | `POST /api/item/update` |
| Append a note only (without advancing status) | `$BT note 12 "Confirmed the lantern got damp" -p <project>` | `POST /api/item/note` |
| Rename a project / change its alias | `$BT project rename <old name> <new name>` | `POST /api/project/update` (`code` + `new_name`, optional `alias`) |
| Link an existing database directory | `$BT project import D:\some-folder --alias xx --name "<project name>"` | `POST /api/project/import` (`dir`/`folder` + `alias` + `name`) |
| Remove a project from the list (**database files untouched**) | `$BT project rm <project>` | `POST /api/project/remove` (`project`/`code`) |
| **Correct an attribution** (append-only, history unchanged) | `$BT reattribute 12 "Unify signature convention" --as Scout -p <project>` | `POST /api/item/reattribute` (`id` + `reason` + `actor`) |
| **Transfer a card to another repository** (source card stays as read-only history; target gets a new ID, copied timeline and attachments; see section 3.5) | `$BT transfer 12 -p <source> --to <target> [--json]` | `POST /api/item/transfer` (`id` + `project` + `target`, aliases `target_project` / `to`) |
| Physically delete a project (**only when the user decides**) | `$BT project purge <project> --yes-i-know` | — (not available over HTTP) |

- **Where a new repository is created**: the repository folder name **equals the repository name exactly**. By default a new repository is created at `<app folder>/REPOSITORY/<repository name>/` (`<app folder>` = the source checkout root for source runs, or the folder containing `BugTavern.exe` for the portable build — **not** the system data directory); `issues.db` and `attachments/` live inside that folder. `--parent <folder>` / HTTP `parent` (aliases `repo_parent`, `parent_dir`) picks a different parent directory and still creates `<parent>/<repository name>/`; the UI form only asks for the repository name and parent folder (and previews the folder to create). Names that cannot be a folder on Windows (empty, over 40 characters, `\ / : * ? " < > |` or control characters, leading/trailing spaces, trailing dot, `.` / `..`, reserved device names `CON` / `PRN` / `AUX` / `NUL` / `COM1–9` / `LPT1–9`) are rejected, as are an existing repository with the same name/alias, an already existing target folder (including an old repository folder holding `issues.db` — use **Import existing repository** instead), a parent path that is a file, and unwritable/unusable paths. Failed creation leaves no partial folder or database file and does not register anything. Existing repository database paths (including external and legacy `<data dir>/projects/...` folders) are kept untouched and never migrated; renaming a repository changes only its display name and never moves its folder. `GET /api/settings` includes `default_repo_parent`; automated isolated tests may override the default parent with the `BT_REPOSITORY_ROOT` environment variable.
- **How legacy `project add --db` is interpreted**: an existing directory → create `issues.db` inside it; a non-existing path with **no extension** → treat as a directory, create the directory first, then `issues.db`; a path with an extension → treat as the database file. `--db` cannot be combined with `--parent`. On success, the CLI echoes the actual database file path.
- **Assignee (owner)**: members come from the global user pool, and a new or changed assignee **must be a current member of the target repository**. Every create / owner change entry point — CLI, HTTP API, desktop UI, and updates (`comment`) that carry `owner` — validates this at write time; a non-member (or a removed / left member) is rejected (`400` / non-zero CLI), and owner rejection happens before new tags or attachments are written so no partial data is left. Existing cards keep their stored owner when `owner` is not changed and can still receive unrelated edits / comments / status changes after that member leaves or is removed; historical owners and event authors are never rewritten. **All cards except Spark must have an assignee**: creating a card without `owner` assigns it to the current user by default (the username in UI settings; if unset, the actor); if that default user is not a member (for example a non-member system administrator creating a card), the default falls back to a valid member: the repository administrator, otherwise the first member. Explicitly assigning a non-member (including the non-member system administrator) is still rejected. A non-Spark card's owner cannot be cleared; a Spark may legally clear its owner and must be assigned before turning it into Open (`mv` / `--status new`). In the UI, the remembered "last assignee" for new cards is scoped per current user and repository (legacy shared `bt_new_owner` is ignored and cleared); a remembered owner who has left / is not a member is ignored and the default falls back to the current user when a member, otherwise to the repository administrator / first member.
- **Create a card with attachments**: `POST /api/item` may include `files` (same format as `/api/item/comment`, base64); after saving to disk, they are recorded as the card's **first update** in the timeline.
- **List order**: `GET /api/types|tags|members` returns items in the drag order from project settings; tags / types that are in use but not in the list are placed at the end.
- **AGENTS.md auto-injection**: linking writes a marked block into the target file (`<!-- BUGTAVERN:LEDGER:BEGIN ... -->` through `<!-- BUGTAVERN:LEDGER:END -->`); re-injection replaces it in place without touching content outside the block; `project unlink` / removing a project / `project purge` removes the block. Leaving `agents_md` blank means no link. The block also contains the current repository's **card types (with descriptions), tags (with descriptions), and priority order** (`{catalog}` placeholder; automatically appended to the end of the block if a custom template omits it). Adding / removing / renaming / editing descriptions / reordering types or tags, or applying a template, automatically rewrites linked blocks in place (content outside untouched). **The default template states each rule only once**: priority order, type rules, and tag rules each remain on their own line in the catalog; the review contact `{owner}` is merged into "assign to user", and examples are merged into the hand-off `comment`; rule content is unchanged. Previously saved custom templates keep being used as-is; catalog placeholders `{types}` `{tags}` `{priorities}` can also be written separately in custom templates. **Trilingual defaults**: the built-in default template / catalog headings / explanations are trilingual according to the interface language (command flags, status codes, and user data unchanged); when the language changes, only blocks that can be confirmed as software-generated defaults are synchronized to the new language (only content between the markers changes; bytes / line endings / encoding outside are preserved).

- **Signature**: use the exact member name everywhere. For Scout, put `--as Scout` before the CLI command or set `BT_ACTOR=Scout`. Send `"actor": "Scout"` (or the `X-BT-Actor` header / `bt_user` cookie) in HTTP. The name must be in the global user pool and, for repository operations, a member of that repository. Without `--as`, the CLI uses the **remembered login username** (`user_name` in settings); if none is set the command exits non-zero. Agents must always use `--as <agent name>`; names outside the pool are rejected (`403`). If the selected regular user has a login password, the CLI prompts for it interactively; HTTP needs a verified session cookie (see sections 3.3 and 3.4).
- **Description**: an item has only one `description` field; environment, reproduction, expected, and actual all go into this text.
  The old `area / env / repro / expected / actual` fields are read-only compatible (merged into description / tags when opening old databases); do not write to them anymore. Use `--tag` for modules / test items.
- **Change fields with an update**: `comment`'s `--status / --prio / --owner / --due / --type / --tag` are submitted together with the progress text and attachments; the text may be empty as long as fields changed. The timeline records each field's old → new value in `payload.changes`.
- **CLI positional arguments**: for `comment` / `note`, the body can come after the ID or after the options: `bt comment 12 "Text" -p <project> ...` and `bt comment 12 -p <project> "Text"` are equivalent; quote the body if it contains spaces. Other commands still require positional arguments before options; extra words produce unrecognized arguments.
- An update body over HTTP looks like `{"id": "12", "project": "<project>", "text": "…", "actor": "Scout", "files": [{"name": "a.png", "mime": "image/png", "data": "<base64>"}], "changes": {"status": "in_progress", "priority": "P0", "owner": "me", "due": "2026-12-10", "kind": "Bug", "tags": ["export"]}}`.
- Attachment limits: 20MB per file, 100MB total per update; storage location is chosen by the program — **do not specify paths**.
- **Attachment names are unique within one update**: if files in the same upload share a name, later ones are automatically renamed to `name-2.ext`, `name-3`… (three files all named `image.png` → `image.png` / `image-2.png` / `image-3.png`; case-insensitive).
  `[filename]` in the body (for example `see [image-2.png]`) is a **pointer marker** referring to the attachment with that name in the same update: the author uses it to indicate "which attachment this passage is about", and readers / agents match the attachment by name; you can use the same marker when writing updates yourself.
- **Spark (idea) items are not returned by default**: `ls` / `--all` / `inbox` / `/api/board` exclude Spark by default; only `-s spark` / `status=spark` finds them; agents should not handle Spark by default. A Spark can only turn into Open (`mv 12 new`), and cannot return to Spark once converted.
- Statuses can only be chosen from `transitions` in `/api/meta`; illegal transitions are rejected (400 + the "can go" list) — do not retry the same call in place.

```python
# Run against a local test server. This example posts one real comment
# only if the feed contains an update for the specified test card.
import json
from urllib.request import Request, urlopen

base = "http://127.0.0.1:8791"
project, card_id, actor = "Bakery Row", "1", "Scout"
feed_request = Request(base + "/api/feed?limit=200",
                       headers={"X-BT-Actor": actor})
with urlopen(feed_request, timeout=5) as response:
    events = json.load(response)

matches = [e for e in events if e["project"] == project
           and str(e["item"]).lstrip("#") == card_id]
if not matches:
    print("No updates for this card.")
else:
    body = json.dumps({"id": card_id, "project": project, "actor": actor,
                       "text": "I reviewed the sales report."}).encode("utf-8")
    request = Request(base + "/api/item/comment", data=body,
                      headers={"Content-Type": "application/json",
                               "X-BT-Actor": actor})
    with urlopen(request, timeout=5) as response:
        print(response.status)
```

## 5. Don'ts

- Do not read or write `issues.db` / `system.db` / `location.json` directly (that bypasses ID assignment, the state machine, permission checks and session locking). **The events table is guarded by SQLite triggers to be append-only**: `UPDATE events` / `DELETE events` fail immediately — that is intentional, not a bug. **The administrator operation log (`admin_log`) is likewise append-only**: `UPDATE admin_log` / `DELETE admin_log` fail with an error; use the CLI / HTTP entry points and never try to edit or delete log rows.
- **Never pass passwords as command-line arguments or environment variables** (use `$BT password ...` or the login / password UI / API). Do not try to obtain a protected identity with only a username through an explicit actor, header, query / body actor, remembered username, or legacy raw cookie; protected accounts require password verification and a valid session. Do not echo or log passwords, password hashes / salts, or session tokens.
- **Do not rewrite history**: if a signature is wrong, do not batch-UPDATE it. Use `bt reattribute 12 "Reason" --as <your name>` to append a correction event (the timeline shows both "who wrote it originally" and "this correction").
- **Do not delete data**: `bt project remove` only removes the project from the list and **never touches the database files on disk**; physical deletion only goes through `bt project purge <project> --yes-i-know` (runs `sqlite backup` first, then moves to the Recycle Bin), and only the user can decide to run it.
- Do not invent or rewrite IDs; do not change `db` paths or the data directory outside the Settings / data-dir API.
- **Every write must include an `actor`** (`--as Scout`; agents use their pool name, without an `agent:` prefix): HTTP requests need a valid identity (cookie or explicit `actor` / `X-BT-Actor`); requests with no login identity get `401`, names outside the pool get `403`. When the server has `BT_REQUIRE_ACTOR=1`, HTTP writes without an explicit actor get `400`.
  Do not impersonate another user or an administrator: **repository settings (types, tag catalog, members, linking, renaming) are only allowed for that repository's administrator or the system administrator**, and agent calls to `type add/rm/rename/desc/apply`, `tag rename/rm/desc`, or changing `tags` on an existing card are all rejected directly. AI Agents can never be repository or system administrator.
- Empty updates (no text, no attachments, and no field changes) are rejected; do not silently swallow errors — relay them to the user as-is.
- **Do not add new names to the user pool** (`bt user add` and similar only allow the system administrator); to create an identity for yourself or another agent, first ask the user to add it under **Settings -> User management** and add you to the repository members. A new repository or member cannot be created out of thin air, and every repository must keep at least one member (its administrator). The system administrator cannot be removed from the pool or changed to an AI Agent.

## 6. Polling advice

In scheduled tasks, run `feed --since <the last seen at>` every N minutes and read new events into context; to reply, use `comment`; to advance a card, use `mv`. Store the incremental cursor in the `at` field (ISO format, `2026-12-01T15:04:05`).