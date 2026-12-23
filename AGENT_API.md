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

## 2. Item IDs

IDs increment **within each project** starting at `#1`; different projects may reuse the same number (project A can have #1, and project B can also have #1).

- Input forms are equivalent: `12` = `#12` = `BT-12`. **In bash, `#` starts a comment, so writing `12` directly is simplest.**
- IDs are assigned by the program — **do not invent them**; numbers are never reused.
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
| Global user pool (name / type `user` for a regular user · `agent` for an AI Agent / whether it's me / repositories) | `$BT --json user ls` | `GET /api/users` |
| Project list | `$BT --json project ls` | `GET /api/projects` |
| Open-item counts | `$BT --json stats` | `GET /api/stats` |
| Weekly report | `$BT --json report --range 2026-11-24..2026-11-30` | `GET /api/week?start=&end=` |
| Statuses and legal transitions | — | `GET /api/meta` → `transitions` |
| Health check (is the service alive, version, data directory) | — | `GET /api/health` → `{"ok", "version", "data_dir", "projects", "items", "pid", "code", "code_now", "ui_code"}` (the last 4 are the backend process ID + code fingerprints) |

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

> Ledger #85 / #86 follow-up: the interface language (`zh-CN` / `zh-TW` / `en`) is stored in the `locale` setting.
> Interface text, the built-in AGENTS.md injection template / preview / write, and Agent prompts all follow the selected language (custom injection templates keep their original text).
> `GET /api/settings` returns it; `POST /api/settings {locale}` is only for the panel to switch languages (it does not touch the username).
> When the language changes, the app automatically synchronizes linked default injection blocks that it can confirm are auto-generated (failed items keep their original text and can be retried individually).
> CLI output / JSON / HTTP protocol / card data, as well as command flags / status codes, do not change with the language; agents neither need to nor should change `locale`.

## 3.1 Card types / tags / priority (ledger #75, decided by the user on 2026-12-19)

**Check the catalogs before starting work or creating a card** (`--json` output includes `description`). Repositories with a linked AGENTS.md also get the current types, tags, and priority order injected into the iteration ledger block automatically.

### Card type rules (read-only — agents cannot modify them)

- **AI Agents cannot create, rename, delete, edit descriptions of, reorder, or apply templates for card types**; the backend / CLI / API all enforce this by actor: only the **username in settings** (the UI identity, default `user`) counts as a user; any other signature (`agent:…`, `Scout`, named agents, etc.) is rejected (400 / CLI non-zero).
- Creating a card must use one of the project's existing card types: run `$BT --json type ls -p <project>` and read each type's `description` before choosing; do not guess from the name. Types for which the user wrote no description show as empty; rather than mislabel, ask the user.
- Type descriptions are maintained by the user via right-click → **Edit description…** in repository settings (`bt type desc` / `POST /api/type/description`; agent calls are rejected).
- Only users may apply card type templates. To add the default types (`Bug`, `Add`, `Imp` and `Del`), omit the template name: `$BT type apply -p "Bakery Row"`. For the HTTP endpoint, use the exact template name returned by `GET /api/type/templates`.

### Tag rules (prefer reuse; select / create only when creating a card)

- **Prefer existing tags**: first run `$BT --json tag ls -p <project>` and find the best match by name + `description`; create a new one only if nothing matches.
- Agents **may create tags, but must include a short description**: `$BT tag add "export" "Handles export functionality" -p <project>`, or `POST /api/tag` (`{project, name, description}`).
- **Select / create tags only when creating a card**: when creating a card, use existing tags with `--tag <name>` / `tags: ["<name>"]`; to create a new tag at the same time, add `--tag-desc <new tag>=<short description>` to the CLI, or `"tag_descriptions": {"<new tag>": "<short description>"}` to HTTP (a new tag without a description is rejected).
- **Do not modify the tags of existing cards**: requests to `set`/`comment`/`/api/item/update`/`/api/item/comment` that change `tags` on an existing card are rejected for agents. Renaming / deleting / editing descriptions of / reordering tags is also user-only (`tag rename/rm/desc`, `/api/tag/rename|remove|description|reorder`).

### Priority order (order for picking and completing cards)

`P0` > `P1` > `P2` > `P3` > no priority (unset).

- Do P0 first, then P1, P2, P3, and finally items with no priority; finished (`closed`) items sink to the bottom and do not count.
- Non-closed cards from `ls` / `GET /api/board` are already ordered as "higher priority first → newest update first" (within the same priority, newer first); take them in returned order.
- Do not compute scores for priorities or change the priority-order rules yourself; P0–P3 / leaving it blank is decided by a person.

### 3.2 User pool / repository members (ledger #84, decided by the user on 2026-12-20)

- **Users are first registered in the global user pool** (Settings → User management; CLI `bt user`, HTTP `/api/user*`), with two types: `user` for a regular user / `agent` for an AI Agent (only AI Agents have **View prompt…** on right-click in the UI).
- **Only users maintain the user pool**: `bt user add/rm/rename/kind` and `POST /api/user*` are rejected for AI Agent signatures (CLI non-zero / HTTP 400).
- **Repository members can only be added from the pool**: `bt member add "Reviewer" -p <project>` / `POST /api/member` requires the name to already exist in the user pool; otherwise it is rejected and asks you to run `bt user add` first — **you cannot create new usernames out of thin air inside a repository**.
- **Every repository must keep at least one member**: removing the last one is rejected; new repositories automatically add the current user (the username in settings) as a member.
- Renaming in the pool (`bt user rename <old> --to <new>` / `POST /api/user/rename`) renames all repository memberships and card assignments together; renaming to an existing user's name merges the two users. The "My username" in settings must always be a regular user and cannot be deleted.
- Each entry from `$BT member ls` / `GET /api/members` includes `kind` (`user` / `agent`) and `kind_label` (display text only; use `kind` for program logic).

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
| Add / remove repository members (**only from the user pool**; at least one must remain) | `$BT member add "Reviewer" -p <project>` / `$BT member rm "Reviewer" -p <project>` | `POST /api/member` / `POST /api/member/remove` |
| User pool: add / rename / change type / delete (**user only, agents rejected**) | `$BT user add "Reviewer" --agent` / `$BT user rename <old name> --to <new name>` / `$BT user kind "Reviewer" agent` / `$BT user rm "Zhang San"` | `POST /api/user` (`name` + `kind`) / `/api/user/rename` (`name` + `new_name`; renaming to an existing name merges and returns `merged`) / `/api/user/kind` (`name` + `kind`) / `/api/user/remove` (`name`) |
| Rename a tag / type (items update too, **user only**) | `$BT tag rename <old name> --to <new name> -p <project>` / `$BT type rename <old name> --to <new name> -p <project>` | `POST /api/tag/rename` / `POST /api/type/rename` (`name` + `new_name`); if the new name matches an existing tag / type, the two merge (items switch to the existing one and the renamed one is deleted), returning `merged: true` |
| Drag-reorder a settings list | — (GUI only) | `POST /api/type/reorder`, `POST /api/tag/reorder`, `POST /api/member/reorder` (`project` + `order` = the **complete** new order of the existing list) |
| Create a project | `$BT project add "<project name>" --alias xx --db D:\ledgers\project-folder` | `POST /api/project` (`name` + optional `alias` / `db` / `repo` / `agents_md`) |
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
| Physically delete a project (**only when the user decides**) | `$BT project purge <project> --yes-i-know` | — (not available over HTTP) |

- **How `project add --db` is interpreted**: an existing directory → create `issues.db` inside it; a non-existing path with **no extension** → treat as a directory, create the directory first, then `issues.db`; a path with an extension → treat as the database file. On success, the CLI echoes the actual database file path.
- **Assignee (owner)**: the repository member list is only a dropdown suggestion (members come from the global user pool); `--owner` / HTTP `owner` can still hold any temporary name and does not automatically add it to the member list. **All cards except Spark must have an assignee** (#77): creating a card without `owner` assigns it to the current user by default (the username in UI settings; if unset, the actor); a non-Spark card's owner cannot be cleared; a Spark must be assigned before turning it into Open (`mv` / `--status new`).
- **Create a card with attachments**: `POST /api/item` may include `files` (same format as `/api/item/comment`, base64); after saving to disk, they are recorded as the card's **first update** in the timeline.
- **List order**: `GET /api/types|tags|members` returns items in the drag order from project settings; tags / types that are in use but not in the list are placed at the end.
- **AGENTS.md auto-injection**: linking writes a marked block into the target file (`<!-- BUGTAVERN:LEDGER:BEGIN ... -->` through `<!-- BUGTAVERN:LEDGER:END -->`); re-injection replaces it in place without touching content outside the block; `project unlink` / removing a project / `project purge` removes the block. Leaving `agents_md` blank means no link. The block also contains the current repository's **card types (with descriptions), tags (with descriptions), and priority order** (`{catalog}` placeholder; automatically appended to the end of the block if a custom template omits it). Adding / removing / renaming / editing descriptions / reordering types or tags, or applying a template, automatically rewrites linked blocks in place (content outside untouched). **The default template states each rule only once** (ledger #83, 2026-12-20): priority order, type rules, and tag rules each remain on their own line in the catalog; the review contact `{owner}` is merged into "assign to user", and examples are merged into the hand-off `comment`; rule content is unchanged. Previously saved custom templates keep being used as-is; catalog placeholders `{types}` `{tags}` `{priorities}` can also be written separately in custom templates. **Ledger #86 follow-up (2026-12-23)**: the built-in default template / catalog headings / explanations are trilingual according to the interface language (command flags, status codes, and user data unchanged); when the language changes, only blocks that can be confirmed as software-generated defaults are synchronized to the new language (only content between the markers changes; bytes / line endings / encoding outside are preserved).

- **Signature**: use the exact member name everywhere. For Scout, put `--as Scout` before the CLI command or set `BT_ACTOR=Scout`. Send `"actor": "Scout"` in HTTP writes. Adding a prefix changes the identity used by `inbox`. Without a signature, the CLI defaults to `user`.
  If an HTTP request has no `actor`, it is recorded as the **username saved in UI settings**, so agents calling HTTP must always pass `actor` explicitly.
- **Description**: since 2026-12-02 an item has only one `description` field; environment, reproduction, expected, and actual all go into this text.
  The old `area / env / repro / expected / actual` fields are read-only compatible (merged into description / tags when opening old databases); do not write to them anymore. Use `--tag` for modules / test items.
- **Change fields with an update**: `comment`'s `--status / --prio / --owner / --due / --type / --tag` are submitted together with the progress text and attachments; the text may be empty as long as fields changed. The timeline records each field's old → new value in `payload.changes`.
- **CLI positional arguments**: for `comment` / `note`, the body can come after the ID or after the options (since #24 on 2026-12-06): `bt comment 12 "Text" -p <project> ...` and `bt comment 12 -p <project> "Text"` are equivalent; quote the body if it contains spaces. Other commands still require positional arguments before options; extra words produce unrecognized arguments.
- An update body over HTTP looks like `{"id": "12", "project": "<project>", "text": "…", "actor": "Scout", "files": [{"name": "a.png", "mime": "image/png", "data": "<base64>"}], "changes": {"status": "in_progress", "priority": "P0", "owner": "me", "due": "2026-12-10", "kind": "Bug", "tags": ["export"]}}`.
- Attachment limits: 20MB per file, 100MB total per update; storage location is chosen by the program — **do not specify paths**.
- **Attachment names are unique within one update** (ledger #60): if files in the same upload share a name, later ones are automatically renamed to `name-2.ext`, `name-3`… (three files all named `image.png` → `image.png` / `image-2.png` / `image-3.png`; case-insensitive).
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
with urlopen(base + "/api/feed?limit=200", timeout=5) as response:
    events = json.load(response)

matches = [e for e in events if e["project"] == project
           and str(e["item"]).lstrip("#") == card_id]
if not matches:
    print("No updates for this card.")
else:
    body = json.dumps({"id": card_id, "project": project, "actor": actor,
                       "text": "I reviewed the sales report."}).encode("utf-8")
    request = Request(base + "/api/item/comment", data=body,
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=5) as response:
        print(response.status)
```

## 5. Don'ts

- Do not read or write `issues.db` / `workspaces.json` directly (that bypasses ID assignment, the state machine, and session locking). **The events table is guarded by SQLite triggers to be append-only**: `UPDATE events` / `DELETE events` fail immediately — that is intentional, not a bug.
- **Do not rewrite history**: if a signature is wrong, do not batch-UPDATE it. Use `bt reattribute 12 "Reason" --as <your name>` to append a correction event (the timeline shows both "who wrote it originally" and "this correction").
- **Do not delete data**: `bt project remove` only removes the project from the list and **never touches the database files on disk**; physical deletion only goes through `bt project purge <project> --yes-i-know` (runs `sqlite backup` first, then moves to the Recycle Bin), and only the user can decide to run it.
- Do not invent or rewrite IDs; do not change `db` paths in `workspaces.json`.
- **Every write must include an `actor`** (`--as Scout`, without an `agent:` prefix): HTTP without an actor falls back to the UI username, producing events like "mmm" with no traceable owner; when the server has `BT_REQUIRE_ACTOR=1`, requests without an actor get a 400.
  Do not use `--as user` or the username in settings to impersonate the user — **changes to the card type / tag catalogs are only allowed for the user identity**, and agent-signed calls to `type add/rm/rename/desc/apply`, `tag rename/rm/desc`, or changing `tags` on an existing card are all rejected directly.
- Empty updates (no text, no attachments, and no field changes) are rejected; do not silently swallow errors — relay them to the user as-is.
- **Do not add new names to the user pool** (`bt user add` and similar only allow the user identity); to create an identity for yourself or another agent, first ask the user to add it under **Settings → User management**.

## 6. Polling advice

In scheduled tasks, run `feed --since <the last seen at>` every N minutes and read new events into context; to reply, use `comment`; to advance a card, use `mv`. Store the incremental cursor in the `at` field (ISO format, `2026-12-01T15:04:05`).