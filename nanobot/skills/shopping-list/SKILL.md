---
name: shopping-list
description: Manage ongoing shopping lists such as Costco/Home Depot items; add, list, dedupe, and mark purchased items using Apple Reminders as the backing store.
metadata: {"nanobot":{"emoji":"🛒"}}
---

# Shopping List

Use `exec_tool` to run the `event reminders` CLI for ongoing shopping lists.
Apple Reminders is the source of truth: the user can also open Reminders.app and
check off purchased items manually.

This skill is for **ongoing shopping items** that accumulate over time:

- "Costco 加牛奶和鸡蛋"
- "明天去 Home Depot，记一下要买种植土"
- "帮我记一下，还要给宝宝买尿布，还有棉柔巾"
- "Costco 的牛奶买到了"
- "Costco 还有什么没买?"

For one-off personal to-dos that are not shopping items, use the **reminders**
skill instead. For appointments or activities that belong on the calendar, use
the **calendar** skill.

## Data model

- Each store/place/category/list context maps to one Apple Reminders list.
- Prefer specific contexts over broad defaults:
  - Store/place names: `Costco`, `Trader Joe's`, `Home Depot`.
  - Category or life-domain names when no store is named but the domain is
    clear: `Baby Shopping`, `Pet Shopping`, `Home Shopping`, `Garden Shopping`.
- `Shopping` is only the fallback when there is no clear store, place, category,
  household member, or life domain.
- Each item is one reminder in that list.
- Incomplete reminders are active shopping items.
- Completed reminders are purchased history and should not be modified unless
  the user asks to undo or inspect history.

If the user does not name a store/list but the items imply a clear category, use
that category list. For example:

- Baby or child-care items (`宝宝`, `baby`, diapers, wipes, formula, bottles) ->
  `Baby Shopping`.
- Pet items -> `Pet Shopping`.
- Home repair/household maintenance items -> `Home Shopping`.
- Garden/planting items -> `Garden Shopping`.

Only use `Shopping` for genuinely uncategorized items. Do not ask a
clarification question when the category is obvious from the items.

## List setup

Before adding to a store/list, make sure the Reminders list exists:

```bash
event reminders lists list --json
event reminders lists create --name "Costco" --json
```

Only create the list if it is missing. Do not create duplicate lists with
slightly different casing or punctuation.

## Add items

When the user asks to add shopping items:

1. Identify the store/place/category list.
2. Extract concrete item names.
3. Read current incomplete reminders for that list.
4. Add only items that are not already incomplete.
5. If an item exists only as completed, create a new reminder for the new
   shopping cycle.

```bash
event reminders list --list "Costco" --json
event reminders create --list "Costco" --title "牛奶" --json
event reminders create --list "Costco" --title "鸡蛋" --json
```

Keep item titles short and item-like. Put optional details in notes only when
they are truly details:

```bash
event reminders create --list "Costco" --title "牛奶" --notes "2 gallons" --json
```

Do **not** add a due time by default. Shopping-list entries are checklist items,
not timed reminders, unless the user explicitly asks for a deadline.

Reply with one concise sentence:

> 已加到 Costco: 牛奶、鸡蛋。

For category lists, name the category list explicitly:

> 已加到 Baby Shopping: 尿布、棉柔巾。

If every requested item was already active:

> Costco 购物清单里已经有牛奶和鸡蛋了。

## List active items

Use `list` without `--completed` for the active shopping list:

```bash
event reminders list --list "Costco" --json
```

Reply with a short grouped list. Do not include completed items unless the user
asks for purchased/history items.

## Mark purchased

When the user says an item was bought, find the active reminder and mark it
completed:

```bash
event reminders list --list "Costco" --json
event reminders update --id "<REMINDER_ID>" --completed true --json
```

If multiple active items could match, ask one concise clarification question.
If no active item matches, say it was not found and offer to list current active
items.

## Rename or remove items

For a correction like "Costco 的牛奶改成有机牛奶", update the active item title:

```bash
event reminders update --id "<REMINDER_ID>" --title "有机牛奶" --json
```

For "不用买牛奶了", prefer marking it completed only if the user's wording means
it is done. If they mean remove/cancel, use delete after finding the exact active
item:

```bash
event reminders delete --id "<REMINDER_ID>"
```

When unsure whether the user means "bought" or "cancel/remove", ask one concise
clarification question.

## Matching and dedupe rules

- Compare active item titles case-insensitively and ignore surrounding
  punctuation/whitespace.
- Treat exact normalized matches as duplicates.
- Do not aggressively merge similar but distinct items: `牛奶`, `有机牛奶`,
  `鸡蛋`, `咸蛋` may be different.
- For quantities, keep the user-visible title/detail simple. If the same item is
  already active and the user adds a quantity/detail, update notes or ask if the
  intended change is unclear.

## Safety rules

- Never claim success if the command failed or returned an error.
- For destructive operations (`delete`, bulk complete), confirm if the target is
  ambiguous.
- Apple Reminders is the source of truth. Do not rely on conversation memory as
  the current list state; read Reminders before add/list/complete operations.
