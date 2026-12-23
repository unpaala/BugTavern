# -*- coding: utf-8 -*-
"""☆外部：AGENTS.md 注入块的三语文案（zh-CN / zh-TW / en）。

台账 #86 续（2026-12-23 用户定）：内置注入模板、清单标题与规则说明随界面语言走。
这里只放文案；渲染 / 同步 / 字节级写回的逻辑在 `ledger_inject.py`。
命令参数标志、状态码、优先级、占位符在三种语言里必须完全一致（由测试守着）。
2026-12-23 复核：内置模板只在 shell 命令位置使用带引号变体（{code_q} / {owner_q}），
展示文本仍用 {code} / {owner} 原样；{shell_note} 只在便携形态渲染 PowerShell 调用运算符提示。
"""
from __future__ import annotations

from core.locales import DEFAULT_LOCALE, normalize_locale

# 内置默认模板：三语。占位符与 zh-CN 版一致；{cmd} 由运行时形态决定命令前缀。
DEFAULT_TEMPLATES = {
    "zh-CN": """## BugTavern 迭代台账（自动注入）

- 项目 code：`{code}`；库文件：{db}。{shell_note}
  清遗留 / 接活前先看未闭卡片 `{cmd} ls -p {code_q}`，
  再跑 `{cmd} --as 你的名字 inbox -p {code_q}`
  （列出最后一条**不是自己**写的未闭卡片 —— 用户或其它 agent 的新回复都在评论里，只看卡片描述会漏）。
  清理名下遗留只处理本人获派未闭卡（`{cmd} ls -p {code_q} --owner 你的名字`），按既有优先级顺序。
{catalog}
- **署名**：建卡 / 评论 / 改状态一律带 `--as 你的名字`，`--as` 放在子命令**前**
  （例：`{cmd} --as 名字 comment 12 "…" -p {code_q}`）。
  名字由项目主人在成员里分配，不知道就先问用户；不带 `--as`（缺省记成 `user`）会被当成用户发言。
- 动手时置 `in_progress`；做完 `comment <编号> "改了什么 / 怎么验证的 / 提交哈希" -p {code_q}`，
  UI / 显示类改动必须附截图或实测数据（`--image 图.png`），不许空口说完成。
- **不要自己 close**：只有完全解决且不需要用户验证才 close；UI / 显示类改动转 `in_progress`
  等用户验证，由用户转为 closed。
- **需要用户看 / 确认 / 拍板就指派给用户**：汇报对象 `{owner}`（机器设置里的用户名，所有项目通用）。
  等验收 / 等确认：comment 后用 `--owner {owner_q}` 交回用户并保持 `in_progress`；
  缺材料 / 需决定无法继续：在原卡 comment 写明原因和所需材料或决定，转 `blocked` 并用 `--owner {owner_q}` 交回用户，
  不关闭也不停下等待，继续做下一张自己名下可做的卡，直到没有可做的；
  不要留在自己名下等，也不要硬做后 close。
- **收尾自检**：提交后跑一次 `ls -p {code_q}`；凡是你在做 / 刚做完的未闭卡，若还需要用户看，
  必须已经用 `--owner {owner_q}` 交回用户。留在自己名下 = 没交付。
- 硬规矩：事件只追加；署名更正只走 `bt reattribute`；不擅删数据。接口见 `{api}`。""",
    "zh-TW": """## BugTavern 迭代台帳（自動注入）

- 專案 code：`{code}`；資料庫檔案：{db}。{shell_note}
  清遺留 / 接活前先看未關閉卡片 `{cmd} ls -p {code_q}`，
  再跑 `{cmd} --as 你的名字 inbox -p {code_q}`
  （列出最後一條**不是自己**寫的未關閉卡片 —— 使用者或其它 agent 的新回覆都在評論裡，只看卡片描述會漏）。
  清理名下遺留只處理本人獲派未關閉卡片（`{cmd} ls -p {code_q} --owner 你的名字`），按既有優先級順序。
{catalog}
- **署名**：建卡 / 評論 / 改狀態一律帶 `--as 你的名字`，`--as` 放在子命令**前**
  （例：`{cmd} --as 名字 comment 12 "…" -p {code_q}`）。
  名字由專案主人在成員裡分配，不知道就先問使用者；不帶 `--as`（預設記成 `user`）會被當成使用者發言。
- 動手時設 `in_progress`；做完 `comment <編號> "改了什麼 / 怎麼驗證的 / 提交雜湊" -p {code_q}`，
  介面 / 顯示類改動必須附截圖或實測資料（`--image 圖.png`），不許空口說完成。
- **不要自己 close**：只有完全解決且不需要使用者驗證才 close；介面 / 顯示類改動轉 `in_progress`
  等使用者驗證，由使用者轉為 closed。
- **需要使用者看 / 確認 / 拍板就指派給使用者**：回報對象 `{owner}`（機器設定裡的使用者名稱，所有專案通用）。
  等驗收 / 等確認：comment 後用 `--owner {owner_q}` 交回使用者並保持 `in_progress`；
  缺資料 / 需決定無法繼續：在原卡 comment 寫明原因和所需資料或決定，轉 `blocked` 並用 `--owner {owner_q}` 交回使用者，
  不關閉也不停下來等待，繼續做下一張自己名下可做的卡，直到沒有可做的；
  不要留在自己名下等，也不要硬做後 close。
- **收尾自檢**：提交後跑一次 `ls -p {code_q}`；凡是你在做 / 剛做完的未關閉卡片，若還需要使用者看，
  必須已經用 `--owner {owner_q}` 交回使用者。留在自己名下 = 沒交付。
- 硬規矩：事件只追加；署名更正只走 `bt reattribute`；不擅刪資料。介面見 `{api}`。""",
    "en": """## BugTavern iteration ledger (auto-generated)

- Project code: `{code}`; database file: {db}.{shell_note}
  Before picking up work or clearing leftovers, list open cards with `{cmd} ls -p {code_q}`,
  then run `{cmd} --as your-name inbox -p {code_q}`
  (lists open cards whose last entry was **not written by you** — the user's or another agent's new replies are in the comments; reading only the card description will miss them).
  Clearing your own backlog covers only open cards assigned to you (`{cmd} ls -p {code_q} --owner your-name`), in the existing priority order.
{catalog}
- **Attribution**: creating cards / commenting / changing status always includes `--as your-name`, with `--as` **before** the subcommand
  (e.g. `{cmd} --as name comment 12 "what changed" -p {code_q}`).
  Names are assigned by the project owner in the member list; ask the user if you do not know yours. Writes without `--as` (defaults to `user`) are treated as the user speaking.
- When you start work, set the card to `in_progress`; when done, run `comment <id> "what changed / how it was verified / commit hash" -p {code_q}`.
  UI / display changes must include a screenshot or measured data (`--image picture.png`); do not just claim success.
- **Do not close cards yourself**: close only when the issue is fully resolved and needs no user verification; UI / display changes move to `in_progress`
  and wait for the user to verify and move them to closed.
- **When the user needs to look / confirm / decide, assign the card to the user**: the report-to user is `{owner}` (the user name in machine settings, shared by all projects).
  Awaiting acceptance / confirmation: hand the card back with `--owner {owner_q}` in a comment and keep it `in_progress`;
  missing materials / needing a decision and unable to continue: comment on the original card with the reason and what materials or decision are needed, move it to `blocked` and hand it back with `--owner {owner_q}`;
  do not close it and do not stop to wait — continue with the next card assigned to you that you can do, until none are left;
  do not leave it assigned to yourself, and do not force a close.
- **Final self-check**: after committing, run `ls -p {code_q}` once; for any open card you are working on or just finished that still needs the user to look,
  it must already be handed back with `--owner {owner_q}`. Leaving it assigned to yourself means it was not delivered.
- Hard rules: events are append-only; attribution corrections go only through `bt reattribute`; never delete data on your own. API reference: `{api}`.""",
}

# 最旧一版内置默认模板（2026-12-23 增补之前）：只用于切语言同步时识别旧版自动生成的注入块，
# 不参与新注入 / 预览。旧块若被手改过则不会匹配，仍按手改保留原文。
_OLDEST_DEFAULT_TEMPLATES = {
    'zh-CN': (
        '## BugTavern 迭代台账（自动注入）\n\n- 项目 code：`{code}`；库文件：{db}。\n  清遗留 / 接活前先看未闭卡片 `{cmd} ls -p {code}`，\n  再跑 `{cmd} --as 你的名字 inbox -p {code}`\n  （列出最后一条**不是自己**写的未闭卡片 —— 用户或其它 agent 的新回复都在评论里，只看卡片描述会漏）。\n{catalog}\n- **署名**：建卡 / 评论 / 改状态一律带 `--as 你的名字`，`--as` 放在子命令**前**\n  （例：`{cmd} --as 名字 comment 12 "…" -p {code}`）。\n  名字由项目主人在成员里分配，不知道就先问用户；不带 `--as`（缺省记成 `user`）会被当成用户发言。\n- 动手时置 `in_progress`；做完 `comment <编号> "改了什么 / 怎么验证的 / 提交哈希" -p {code}`，\n  UI / 显示类改动必须附截图或实测数据（`--image 图.png`），不许空口说完成。\n- **不要自己 close**：只有完全解决且不需要用户验证才 close；UI / 显示类改动转 `in_progress`\n  等用户验证，由用户转为 closed。\n- **需要用户看 / 确认 / 拍板就指派给用户**：汇报对象 `{owner}`（机器设置里的用户名，所有项目通用）。\n  做完、等验证、需要用户选择、卡住，都在 comment 后用 `--owner {owner}` 交回用户\n  （等确认 `in_progress`，卡住 `blocked`）；不要留在自己名下等，也不要硬做后 close。\n- **收尾自检**：提交后跑一次 `ls -p {code}`；凡是你在做 / 刚做完的未闭卡，若还需要用户看，\n  必须已经用 `--owner {owner}` 交回用户。留在自己名下 = 没交付。\n- 硬规矩：事件只追加；署名更正只走 `bt reattribute`；不擅删数据。接口见 `{api}`。',
    ),
    'zh-TW': (
        '## BugTavern 迭代台帳（自動注入）\n\n- 專案 code：`{code}`；資料庫檔案：{db}。\n  清遺留 / 接活前先看未關閉卡片 `{cmd} ls -p {code}`，\n  再跑 `{cmd} --as 你的名字 inbox -p {code}`\n  （列出最後一條**不是自己**寫的未關閉卡片 —— 使用者或其它 agent 的新回覆都在評論裡，只看卡片描述會漏）。\n{catalog}\n- **署名**：建卡 / 評論 / 改狀態一律帶 `--as 你的名字`，`--as` 放在子命令**前**\n  （例：`{cmd} --as 名字 comment 12 "…" -p {code}`）。\n  名字由專案主人在成員裡分配，不知道就先問使用者；不帶 `--as`（預設記成 `user`）會被當成使用者發言。\n- 動手時設 `in_progress`；做完 `comment <編號> "改了什麼 / 怎麼驗證的 / 提交雜湊" -p {code}`，\n  介面 / 顯示類改動必須附截圖或實測資料（`--image 圖.png`），不許空口說完成。\n- **不要自己 close**：只有完全解決且不需要使用者驗證才 close；介面 / 顯示類改動轉 `in_progress`\n  等使用者驗證，由使用者轉為 closed。\n- **需要使用者看 / 確認 / 拍板就指派給使用者**：回報對象 `{owner}`（機器設定裡的使用者名稱，所有專案通用）。\n  做完、等驗證、需要使用者選擇、卡住，都在 comment 後用 `--owner {owner}` 交回使用者\n  （等確認 `in_progress`，卡住 `blocked`）；不要留在自己名下等，也不要硬做後 close。\n- **收尾自檢**：提交後跑一次 `ls -p {code}`；凡是你在做 / 剛做完的未關閉卡片，若還需要使用者看，\n  必須已經用 `--owner {owner}` 交回使用者。留在自己名下 = 沒交付。\n- 硬規矩：事件只追加；署名更正只走 `bt reattribute`；不擅刪資料。介面見 `{api}`。',
    ),
    'en': (
        '## BugTavern iteration ledger (auto-generated)\n\n- Project code: `{code}`; database file: {db}.\n  Before picking up work or clearing leftovers, list open cards with `{cmd} ls -p {code}`,\n  then run `{cmd} --as your-name inbox -p {code}`\n  (lists open cards whose last entry was **not written by you** — the user\'s or another agent\'s new replies are in the comments; reading only the card description will miss them).\n{catalog}\n- **Attribution**: creating cards / commenting / changing status always includes `--as your-name`, with `--as` **before** the subcommand\n  (e.g. `{cmd} --as name comment 12 "what changed" -p {code}`).\n  Names are assigned by the project owner in the member list; ask the user if you do not know yours. Writes without `--as` (defaults to `user`) are treated as the user speaking.\n- When you start work, set the card to `in_progress`; when done, run `comment <id> "what changed / how it was verified / commit hash" -p {code}`.\n  UI / display changes must include a screenshot or measured data (`--image picture.png`); do not just claim success.\n- **Do not close cards yourself**: close only when the issue is fully resolved and needs no user verification; UI / display changes move to `in_progress`\n  and wait for the user to verify and move them to closed.\n- **When the user needs to look / confirm / decide, assign the card to the user**: the report-to user is `{owner}` (the user name in machine settings, shared by all projects).\n  When done, waiting for verification, needing a user decision, or blocked, add a comment and hand the card back with `--owner {owner}`\n  (`in_progress` while awaiting confirmation, `blocked` when stuck); do not leave it assigned to yourself, and do not force a close.\n- **Final self-check**: after committing, run `ls -p {code}` once; for any open card you are working on or just finished that still needs the user to look,\n  it must already be handed back with `--owner {owner}`. Leaving it assigned to yourself means it was not delivered.\n- Hard rules: events are append-only; attribution corrections go only through `bt reattribute`; never delete data on your own. API reference: `{api}`.',
    ),
}

# 上一版内置默认模板（2026-12-23 增补之后、命令引用修复之前）：由当前默认模板还原
# 占位符（去掉 shell 提示与命令参数引号变体）。切语言同步时把它也当作可确认自动生成，
# 旧版未手改块可安全升级；旧块被手改则仍按 manual_edit 保留原文。
PREVIOUS_DEFAULT_TEMPLATES = {
    loc: (DEFAULT_TEMPLATES[loc]
          .replace("{shell_note}", "")
          .replace("{owner_q}", "{owner}")
          .replace("{code_q}", "{code}"))
    for loc in DEFAULT_TEMPLATES
}

# 切语言同步可识别的全部旧版内置模板（最旧一版在前，上一版在后）。
LEGACY_DEFAULT_TEMPLATES = {
    loc: tuple(_OLDEST_DEFAULT_TEMPLATES.get(loc) or ()) + (PREVIOUS_DEFAULT_TEMPLATES[loc],)
    for loc in DEFAULT_TEMPLATES
}


TEXT = {
    "zh-CN": {
        "types_head": "- **卡片类型**（只读，只能由用户维护；建卡必须从已有类型里选）：",
        "types_empty": "  - （还没有卡片类型）",
        "type_no_desc": "（未写描述，由用户补充）",
        "tags_head": "- **标签**（优先复用已有；确实没有才在**新建卡片**时建一个并带一句描述；不改已有卡片的标签）：",
        "tags_empty": "  - （还没有标签）",
        "tag_no_desc": "（未写描述）",
        "priority_order": "P0 > P1 > P2 > P3 > 无优先级（未定）",
        "priority_line": "- **优先级顺序**：`%s`，选卡 / 完成卡片按此顺序；已结束的沉底不算。",
        "owner_fallback": "用户的名字",
        "db_fallback": "见项目设置",
        "shell_note": "PowerShell 命令前缀用 `%s`（开头 `&` 是调用运算符）；cmd / Git Bash 用 `%s`。",
    },
    "zh-TW": {
        "types_head": "- **卡片類型**（唯讀，只能由使用者維護；建卡必須從已有類型裡選）：",
        "types_empty": "  - （還沒有卡片類型）",
        "type_no_desc": "（未寫描述，由使用者補充）",
        "tags_head": "- **標籤**（優先沿用已有；確實沒有才在**新建卡片**時建一個並附一句描述；不改已有卡片的標籤）：",
        "tags_empty": "  - （還沒有標籤）",
        "tag_no_desc": "（未寫描述）",
        "priority_order": "P0 > P1 > P2 > P3 > 無優先級（未定）",
        "priority_line": "- **優先級順序**：`%s`，選卡 / 完成卡片按此順序；已結束的沉底不算。",
        "owner_fallback": "使用者的名字",
        "db_fallback": "見專案設定",
        "shell_note": "PowerShell 命令前綴用 `%s`（開頭 `&` 是呼叫運算子）；cmd / Git Bash 用 `%s`。",
    },
    "en": {
        "types_head": "- **Card types** (read-only, maintained only by the user; when creating a card you must choose from the existing types):",
        "types_empty": "  - (no card types yet)",
        "type_no_desc": "(no description yet; to be filled in by the user)",
        "tags_head": "- **Tags** (reuse existing ones first; create a new one only when **creating a card**, with a one-sentence description; do not change tags on existing cards):",
        "tags_empty": "  - (no tags yet)",
        "tag_no_desc": "(no description)",
        "priority_order": "P0 > P1 > P2 > P3 > no priority (unset)",
        "priority_line": "- **Priority order**: `%s`; pick and finish cards in this order; closed cards sink to the bottom and are not counted.",
        "owner_fallback": "the user's name",
        "db_fallback": "see project settings",
        "shell_note": "In PowerShell use the command prefix `%s` (the leading `&` is the call operator); in cmd / Git Bash use `%s`.",
    },
}


def legacy_templates(locale) -> tuple:
    """上一版内置默认模板（按语言）；没有就空元组。"""
    code = normalize_locale(locale)
    return tuple(LEGACY_DEFAULT_TEMPLATES.get(code) or ())


def for_locale(locale) -> dict:
    code = normalize_locale(locale)
    return TEXT.get(code) or TEXT[DEFAULT_LOCALE]


def template(locale) -> str:
    code = normalize_locale(locale)
    return DEFAULT_TEMPLATES.get(code) or DEFAULT_TEMPLATES[DEFAULT_LOCALE]