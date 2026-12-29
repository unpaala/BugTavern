<p align="center">
  <img src="assets/logomark.png" alt="BugTavern app icon" width="120" height="120">
</p>

# BugTavern

[简体中文 (SC)](README.SC.md) · [繁體中文 (TC)](README.TC.md) · **English (EN)**

**Local-first bug and task tracking. You and your agents share one card, from reporting a problem to accepting the fix.**

[Download v0.2.0 for Windows x64](https://github.com/unpaala/BugTavern/releases/tag/v0.2.0) · [Guide](GUIDE.md) · [Agent API](AGENT_API.md) · [MIT License](LICENSE)

BugTavern is a local-first bug and task tracker. A bug, a task or an idea becomes one card that keeps its description, status, priority, assignee, screenshots, files, comments and full update history together. Each repository is a folder on your computer (`issues.db` plus `attachments/`); everyday tracking works offline, with no account and no hosted service.

**What the app does**

- **One card holds the whole story.** Paste a screenshot, attach a log or a save file, write down what you tried. Every update and status change is attributed and appended to the card's timeline, shown newest first.
- **Explicit states and ownership.** Cards start **Open**, move to **In Progress**, and close as **Closed**; **Blocked** is an optional detour used only when work is actually waiting on something, and only a **Closed** card can be reopened as **Open**. You set P0–P3 priorities by hand (or leave them unset), and every card except a Spark idea has an assignee.
- **Views for the working week.** Filter the card list by repository, status or tag, or search by keyword. **Workbench** lists open cards assigned to you; **Weekly report** counts new, closed, reopened, blocked and overdue cards.
- **Local users and permissions.** Usernames are local identities, not online accounts: the first regular user becomes the system administrator, and each repository has one repository administrator plus members. Optional login passwords, an append-only administrator operation log, cross-repository card transfer and data-directory controls are built in.
- **CLI and HTTP for agents.** The full CLI works even when the window is closed; the local JSON API is available while the app or `serve` runs. AI Agents are registered in the user pool and added to repository members, sign writes with `--as <name>`, and can never be administrators. Administrators can copy an AI Agent's member prompt and inject project rules into `AGENTS.md`.

**Example: one card, two agents, one human decision** *(fictional project and people)*

Alex finds that a timer app keeps ringing after its window closes and pastes a screenshot into a new card **#8** in the fictional repository **Pantry Timer**.

1. **Pip (AI Agent)** reads card #8 over the CLI, claims it, fixes the cleanup code and records the fix commit. The card stays **In Progress**; Pip assigns it to **Moss** for retesting.
2. **Moss (AI Agent)** reads the same card, reruns the check, attaches a fresh screenshot, writes the test results and commit reference, and assigns the card back to **Alex**. The card is still **In Progress**.
3. **Alex** reviews the screenshot and results on the card. If something is still wrong, Alex keeps the card **In Progress**, records the feedback and assigns it back to **Pip** (the fixer) to continue. Only when the fix passes does Alex move the card to **Closed**; only a **Closed** card can later be reopened as **Open** if the problem comes back.

```text
BugTavern.exe --json show 8 -p "Pantry Timer"
BugTavern.exe --as Pip comment 8 "Reproduced; claiming." -p "Pantry Timer" --status in_progress --owner Pip
BugTavern.exe --as Pip comment 8 "Fixed; commit 7c1e2ab. Ready for retest." -p "Pantry Timer" --owner Moss
BugTavern.exe --as Moss comment 8 "Retest: 14/14 pass. Commit 7c1e2ab." -p "Pantry Timer" --owner Alex --image retest.png
```

From source, use `bt.cmd` (or `python main.py`) in place of `BugTavern.exe`. The same card is available over HTTP while the app or service is running: `GET /api/item?id=8&project=Pantry%20Timer` reads it, and `POST /api/item/comment` writes an update with the agent's `X-BT-Actor` identity. See [Agent API](AGENT_API.md) for request shapes.

```mermaid
flowchart TB
    H["Alex · human<br/>Pastes a screenshot into a new card #8"] --> S1["Card #8 · Open<br/>Description + screenshot"]
    S1 --> S2["Card #8 · In Progress<br/>Pip (AI Agent): reads via CLI/HTTP, claims, fixes, posts commit"]
    S2 --> S3["Card #8 · In Progress<br/>Moss (AI Agent): retests, attaches screenshot, results and commit"]
    S3 --> D{"Alex reviews the evidence"}
    D -->|"passes"| S4["Card #8 · Closed<br/>Alex (human): accepts"]
    D -->|"still wrong"| F["Card #8 stays In Progress<br/>feedback added, assigned back to Pip"]
    F -.->|"Pip fixes, Moss retests"| S3
```

*Every step—including feedback when acceptance fails—lands on the same card #8; its timeline stays on your disk, and only a Closed card can be reopened.*

**Built in, and not built in.** BugTavern stores the card, timeline, screenshots and commit notes, and exposes the CLI and HTTP API. It does not start, schedule or coordinate AI agents, and assigning a card triggers nothing by itself. In the example, two assistants configured for the project used the same CLI and HTTP access any script or agent can use. AI Agent identities, member prompts and `AGENTS.md` rules help an assistant find the right cards and follow project conventions; the agent runtime, code edits and tests stay on your side.

[Follow three example cards ↓](#stories) · [Work with an AI assistant ↓](#ai) · [See where files live ↓](#files) · [Start in four steps ↓](#start)

<a id="stories"></a>

## Three projects, three cards, three ways to know you’re done

Imagine you’re juggling three side projects. On Friday night you open the game you’re building and discover you’re suspiciously rich. On Saturday a friend asks a question your walking website can’t answer. By Sunday you’ve had enough of your own productivity app.

| Project | What you put on the card | How you’ll know it works |
| --- | --- | --- |
| *Bakery Row*, a management sim | Why do I earn a day’s takings every time I load a save? | Each sale counts once |
| *Midnight Walks*, a route website | A daytime photo tells me very little about walking here at night | I can find the view and check what to watch out for |
| *Quick Note*, a productivity app | Why answer five questions to save one thought? | I can capture it without reaching for the mouse |

New repositories start with four card types: **Bug**, **Add**, **Imp** (improvement) and **Del** (deletion). You can rename or delete them in repository settings, or click **＋** beside the card types when creating a card to add your own with a name and a short description.

### #17 · Fix a bug | The most profitable thing in my bakery is the Load button

**Open · Report the bug and hand it to Pip**

You’re building a bakery sim on your own. At closing time you have 860 coins, including 240 from today’s bread sales. Save, quit, continue. Your balance is now 1,100. Save and reload again. 1,340.

You open a P0 card in Bakery Row, write down the amounts, and assign it to Pip, an AI assistant you’ve set up. You haven’t attached a save yet.

That’s a better lead than “economy broken.” Even if you stop here tonight, you won’t have to play from opening day to reproduce it.

**Blocked · Pip needs the save before it can reproduce**

Pip checks the card and the project folder, can’t find a save to try, and hasn’t reproduced the bug yet. It marks the card **Blocked** and assigns it back to you with a precise request: “The Friday-night save, after closing, before opening the next day.”

**In Progress · You attach the save, and Pip reproduces, fixes and reports back**

You find the save in a backup, attach `friday-night.sav` to the same card and reassign it to Pip. The amounts, the request and your reply are still there. Even in a new chat, you can skip the story of the mysterious 240 coins.

Only now, with the save in hand, does Pip reproduce the bug on a copy: loading the save pays out the daily sales again. Pip fixes the settlement logic and reports the verification results: loading the same save three times keeps the balance at 860, and a settled save from the previous demo no longer double-counts. Then it assigns the card back to you for review, still **In Progress**.

![BugTavern card #17 in Bakery Row, In Progress and assigned to Alex, showing the full timeline: Alex reports the double payout, Pip asks for the missing save and blocks the card, Alex attaches friday-night.sav, and Pip reproduces on a copy, fixes it and hands it back for review](assets/readme/bakery-row-17.png)

*The app lists updates newest first. Read this screenshot from the bottom up: report → missing save → attach the save → reproduced, fixed and handed back.*

| Try this | Expected result |
| --- | --- |
| Reload the same save three times | Balance stays at 860 |
| Load a settled day from the old demo | No second payout |
| Sell bread the next day and close up | New earnings arrive exactly once |

**Closed · Tomorrow’s bread still has to earn money**

You try the last one yourself before marking it **Closed**. Next time you rewrite the settlement logic, you’ve got a ready-made test plan.

---

### #24 · Add a feature | Beautiful view. What’s the walk like after dark?

**Open · Start with a friend’s question**

Your Midnight Walks website already has routes, distances and photos. A friend sees the bridge lights reflected in the river and texts you:

> Gorgeous! I finish work at 9:30. Are the lights under the bridge still on then? Is there a way along the main road if I’d rather skip the riverbank?

You check the page. Sunset time, yes. Best camera angle, yes. Answers to either question? No.

You open a card called “Add nighttime route details.” You attach an annotated map and daylight and nighttime photos of the same spot. Your sketch has three sections:

- **What to see.** When the bridge lights come on and where to catch the full reflection.
- **What to watch for.** Poorly lit stretches, night closures and local public safety notices. Date and source each note so readers can distinguish your observations from official notices.
- **Another way through.** Which turn leads back to the main road and how many minutes it adds.

**Closed · Everything on the sketch is on the page**

Pip builds the page, attaches a mobile screenshot and assigns the card back to you. You check it against your sketch. All three sections are there. You close the card.

**Reopen · A screenshot arrives from the bridge**

> I’m standing right here. When you say “the second turn,” which end am I counting from?

Her screenshot shows the detour buried below a dozen scenic photos. By the time she scrolls to it, the map is long gone.

You change **#24 from Closed back to Open**. That’s how you reopen a card. You put her screenshot beside the original and add a requirement:

> Mark the detour on the map itself. One tap should show a photo of the junction and which way to turn. Put the date checked beside the note. Last year’s observation shouldn’t look like a promise about tonight.

![BugTavern card #24 in Midnight Walks, Open after being reopened from Closed and assigned to Pip, showing the friend's screenshot and the new detour requirement](assets/readme/midnight-walks-24.png)

**Closed · This time, let the reader find the turn**

You send the page to a friend who’s never walked the route, without any hints. They point to the turn on the map and find the date of the last visit.

You keep both versions and the feedback on the card, then close it again. If you’re ever tempted to move the note back to the footer, the screenshot from the bridge will remind you why it moved.

---

### #31 · Improve a feature | I had one thought. Please put the form away.

**Open · It works. You still dread using it.**

You built Quick Note for yourself. Halfway through an email, you remember: “Bring the adapter on Friday.”

Hit the shortcut. Choose a project. Pick a category. Set a date. Choose a priority. Decide whether to add a reminder. By the time you’re done, the next sentence of your email has vanished.

You attach a short screen recording and write a test you can perform with your own hands:

> I’m writing an email. Without leaving the keyboard, I press the shortcut, type my thought and hit Enter. The note goes to my inbox. The cursor goes back where I left it in the email. I’ll sort the note later.

**In Progress · Now there’s something to compare**

You assign it to Pip. Pip adds a one-line capture box and keeps the full form available. The first demo shows the note landing in your inbox. The box closes, but the cursor doesn’t come back.

You add a comment under the recording: “Almost. As soon as I press Enter I should be able to keep writing.”

**Closed · Your hand never moves toward the mouse**

Pip attaches the second recording and keyboard test results, then assigns the card back to you. You open the unfinished email and repeat the steps.

![BugTavern card #31 in Quick Note, In Progress and assigned to Alex, showing Pip's second screen recording and keyboard test results](assets/readme/quick-note-31.png)

Enter. Your fingers keep moving. The next sentence appears in the email.

Now it’s done. If anyone asks why the capture box doesn’t even have a date field, those two clips make a better case than “keep it simple.”

<a id="ai"></a>

## Assign the cards, then say one thing

> Work through your backlog.

Say it to an assistant you’ve already set up. The save file, expected result and priority are on the card. You can open a fresh chat without having to explain the whole thing again.

Rewind to the morning before Pip fixed the Bakery Row bug. The night before, Pip wrote “I’ll finish testing tomorrow” on the card. Nobody has replied since, but the card is still assigned to Pip. That one sentence is enough to get Pip back on the trail of the extra 240 coins.

If Pip needs a missing piece such as the save file, it adds a note saying which one, marks the card **Blocked** and assigns it back to you. Open **Workbench** to see what it’s waiting for. The screenshot below is the step 2 moment from #17: the card is blocked until you attach the missing save. Attach the save and reassign the card to Pip. Next time, Pip can find the file in your latest update. You don’t even have to paste the filename into chat. Once the save is there and the fix is done, Pip posts the test results on the card and hands it back to you for review, still **In Progress**. You try it and mark it **Closed**.

![BugTavern Workbench showing two cards assigned to Alex at step 2 of Bakery Row #17: Bakery Row #17 is Blocked and waiting for you to attach the missing save, and Quick Note #31 is In Progress for review](assets/readme/workbench-overview.png)

You can still pick a particular task: “Start with #31 in Quick Note.” Different repositories can each have a #31, so include the project name.

### How can such a short request work?

Set up two things once: **who the assistant is and how this project handles work**. As long as the next session loads both sets of instructions, you can leave those details out of the conversation.

**1. Give your assistant an identity and a routine.** The system administrator adds Pip as an **AI Agent** in **Settings → User management**, and the repository administrator adds it under **Repository settings → Repository members**. Right-click Pip, choose **View prompt…** and give the text to your assistant. Ask it to save the rules in instructions it loads across sessions. An AI Agent must be both a pool member and a repository member; it can never be a repository or system administrator.

A prompt opened from the member list defaults to that repository. If you use Pip’s name across projects, select **Use this identity globally**. That sets the name. To work across multiple projects, Pip also needs to know which ones to cover and have access to them.

**2. Put the instructions where the work happens.** Choose a code folder when creating a repository, or open **Repository settings → Code repository link**. Select the project folder, check the path to `AGENTS.md` and save. BugTavern uses a template to write the project’s lookup commands, priority order and review contact into the file.

```text
Documents/Bakery Row/  ← cards and attachments
Dev/Bakery Row/        ← game source
└── AGENTS.md          ← project instructions for the assistant
```

Make sure your assistant loads that file and can run BugTavern commands locally. Try asking, “What’s your name here, and who reviews your work?” If it can’t answer, check that it saved the identity prompt and loaded the project instructions.

**Assigning a card won’t start an AI session.** BugTavern stores the cards and generates instructions. Remembering rules, reading files, editing code and running tests depend on the assistant you use and the permissions you give it.

### While Pip waits for your save, what happens to the next card?

Both the built-in template and the member prompt tell Pip to work only on its own outstanding cards, in order of priority: P0 → P1 → P2 → P3 → unset.

- **Missing material or a decision?** Pip explains what’s missing on the original card, marks it **Blocked** and assigns it back to you. The card stays open. Pip moves on to its next actionable card and keeps going until none are left.
- **Ready for review?** Pip posts the results and assigns the card back to you, still **In Progress**.

**Upgrading?** Choose **Update injection** under **Repository settings → Code repository link**. Right-click the AI member, select **View prompt…** and give the updated prompt to your assistant to save. BugTavern won’t edit the assistant’s long-term instructions for you.

**Using a custom template?** Add the rule under **Settings → AGENTS.md injection template** and save before updating the project. Updating replaces the text inside the markers. Keep project-specific instructions outside them. The template substitutes your username for `{owner}`. Check the generated section for local paths and usernames before sharing code publicly.

## No code? You can still start with a card

A website, a portfolio, a tabletop game or a home renovation can each have a repository. In BugTavern, that’s simply a project’s cards and attachments. No programming or Git experience needed.

| Project | A first card | What to keep with it |
| --- | --- | --- |
| Editing a short film | Friends can’t hear the second line of dialogue | A clip with a timestamp and samples before and after noise reduction |
| Designing a game | First-time players keep mixing up two cards | A photo of the table, two designs and notes from the next playtest |
| Rearranging a study | Find a layout where I can pull the chair all the way out | A sketch with measurements and a photo after moving the furniture |

An idea doesn’t have to become a task today. Save “Add a rainy-day walk” as a **Spark**. It stays out of your regular list and the assistant’s default inbox until you turn it into an **Open** card.

Filter the card list by repository, status or tag, or search by keyword. Check **Workbench** to see what’s waiting on you. At the end of the week, **Weekly report** shows new, closed and reopened cards, plus anything blocked or overdue.

If you opened and finished just these three cards this week and reopened #24 once, the report across all repositories would show:

> **3 new · 3 closed · 1 reopened**

Closing #24 twice still counts as one completed card. The extra round of work shows up too. Go back to the card and there’s the screenshot your friend sent from the bridge.

<a id="files"></a>

## The app lives in one place. Your projects can live wherever you choose.

If you use Obsidian, the arrangement may feel familiar. The app opens a folder you choose. You can replace the app without moving your projects.

Say you want Midnight Walks in your own sync folder but would rather keep photos of your home on one PC. Choose a different folder when you create each repository.

```text
My sync folder/
└── Midnight Walks/
    ├── issues.db       Cards, updates and status history
    └── attachments/    Route maps and photos of junctions by day and night

Documents/
└── Study layout/
    ├── issues.db
    └── attachments/
```

**Upgrading the app?** Extract a new portable version into a fresh folder. Leave your separate project folders where they are. Back up an active project or archive a finished one on its own. Shared local data — preferences, the user pool, the repository list and read markers — lives in one `BugTavern_System` folder (`%LOCALAPPDATA%\BugTavern\BugTavern_System` by default, containing `system.db` and a `log/` subdirectory), and the parent `%LOCALAPPDATA%\BugTavern` keeps only that folder and one `location.json` pointer. A system administrator can view, change or restore that directory in Settings; changing it moves the whole `BugTavern_System` folder (logs included) into the chosen parent folder (or picks a folder already named `BugTavern_System`), and `BT_DATA_DIR` overrides both. Old default layouts are upgraded safely on first use. Moving the system data directory leaves repositories stored outside it in place.

**Switching computers?** Save your work, quit BugTavern from the system tray and let your sync tool finish. On the second PC, wait for the entire folder to download locally. Go to **New repository → Import existing repository…** and choose the folder containing `issues.db`. You only need to link it once on that PC.

**Two habits protect your work.** Cards share a database file, so edit a given repository on one computer at a time. Let syncing finish before switching. For backups, quit the app and copy the entire repository folder. Copying the database alone leaves your attachments behind.

Recording work, searching and viewing reports all work offline. BugTavern has no account registration or built-in cloud sync; login passwords are optional (off by default). Your sync provider or online AI assistant may transfer files off your computer. You choose the folders to sync and what to share with an assistant.

## Who can see which repository

Usernames are local identities chosen on the login screen, not online accounts. On a fresh profile the first regular user becomes the **system administrator**. The system administrator manages the global user pool (Settings → User management) and can view and manage every registered repository like its repository administrator, even without being a member: repository settings, member changes, administrator transfer, card types / tags, and card operations. This authority is independent of membership — the system administrator is never added to members automatically and never replaces the repository administrator, and the account cannot be removed from the pool or changed to an AI Agent.

The creator of a repository is its **repository administrator** and first member. Members and the single administrator are stored in that repository's `issues.db`, so they move with the database file. **A new repository folder is named exactly like the repository**: it defaults to `REPOSITORY\<repository name>\` under the app folder (not the system data directory), or under a parent folder you choose when creating it (still `<parent>\<repository name>`); existing and imported repositories keep their current paths, and renaming a repository never moves its folder. The repository administrator (or the system administrator acting as administrator) can configure the repository (name, alias, CODE link, card types, tag catalog, add / remove / reorder members) and transfer the role to another regular member; the old administrator then becomes an ordinary member. An administrator cannot leave before transferring. Ordinary members can view, create cards, update, comment, attach files and assign owners, and can leave on their own. Card owners and historical event authors are kept after someone leaves or is removed. AI Agents must be registered in the pool and added to the repository, use `--as <name>`, and can never be an administrator. **Switch user** only opens the chooser: cancelling it or keeping the current user preserves the session and page with no refresh or re-login; only choosing another user (with its password if protected) or **Sign out** clears the session and cache. Ordinary non-members cannot open a repository even by direct link. Role badges share one style everywhere and the badge beside a name shows the highest role; repository settings → **My role** lists every role you hold in that repository (for example System administrator · Repository administrator).

Regular users can optionally set, change or cancel their own login password under Settings (verifying the old password to change or cancel). Protected accounts must verify the password when signing in, switching to them, or after a restart; a remembered username, an explicit HTTP actor, a legacy cookie or a command-line argument never bypasses it. Only salted scrypt derived records are stored; sessions are random tokens stored only as hashes and invalidated by password changes, renames, removal, changing to an AI Agent or restarting. The current system administrator can atomically transfer the role to another existing regular user after confirmation; AI Agents, yourself and invalid targets are rejected, the previous administrator immediately loses system privileges while keeping repository memberships and administrator roles, and the role stays unique. Settings → Administrator operation log shows an append-only record of administrator actions (the system administrator sees all; a repository administrator sees only administered repositories); passwords, hashes and session secrets are never written to it.

<a id="start"></a>

## Try it with one thing you’d rather never explain twice

1. **Open the app.** On Windows x64, choose the file ending in `win-x64-portable.zip` under Releases. Extract the whole folder and double-click **BugTavern.exe**. No Python setup required. If Microsoft WebView2 is missing, BugTavern asks before downloading and installing it.
2. **Choose your name.** On first launch the login screen asks you to enter a name, creating the first regular user. That user becomes the system administrator. Your choice is remembered and can be switched later from Settings → Personal info. To change the interface language, open **设置 → 应用 → 界面语言** and choose **English**.
3. **Create a repository.** Click **＋** beside **Repositories** and name the project (it defaults to `REPOSITORY\<repository name>\` under the app folder; change the parent folder if you like). You become its administrator and first member. Leave the code folder blank if you’re designing, writing or just looking around.
4. **Make a card.** Click **＋ New card** and assign it to yourself. Give it a title that describes the snag, paste a screenshot or attach a draft. Each file can be up to 20 MB, with up to 100 MB per update.

Stuck on the first line? Borrow one of these:

> I expected … but what happened was …
>
> Next time we change this, check the attached … first.
>
> I’ll call this done when I can … while …

[Setup, backups and running from source](GUIDE.md) · [AI integration](AGENT_API.md) · [MIT license](LICENSE)
