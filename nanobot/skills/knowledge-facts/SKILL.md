---
name: knowledge-facts
description: How to record durable personal/household facts with remember_facts - the predicate keys and the modeling rules for addresses, residence, work, and family.
metadata: {"nanobot":{"emoji":"🧠"}}
---

# Recording facts (remember_facts)

Use `remember_facts(facts_json="[...]")` only when the user **explicitly states
durable facts** (a home, a preference, a family member, a contact). `facts_json`
must be a JSON array string. Put each clear fact in its own
`{"subject": "...", "key": "...", "value": "..."}` object. A single fact is a
one-item array. Never call this tool for current weather/time/traffic, transient
locations, or anything you're guessing. The server normalizes and validates; you
just pick a good `subject` and `key`.

## Subject

- `self` — the current user ("I / my ..."). Resolves to their person entity.
- `home` — the household home (a place).
- a person's name / alias ("dad", "妈妈", "Alice").

## Keys (prefer these dotted keys)

| Key | On (subject) | Value | Notes |
|---|---|---|---|
| `profile.name` | person | the name | |
| `profile.birth_date` | person | YYYY-MM-DD | private |
| `profile.nickname` | person | nickname / short name | multi-value |
| `profile.gender` | person | male / female / other | |
| `profile.timezone` | person | IANA tz | |
| `preferences.temperature_unit` | self/person | celsius / fahrenheit | personal |
| `address.street` `address.city` `address.state` `address.zip` | **place** | the value | street/zip are private |
| `residence.place` | person | **a place** (e.g. `home`) | where they live (edge) |
| `work.organization` | person | **an organization** | employer (edge) |
| `work.place` | person | **a place** | office location (edge) |
| `family.spouse` `family.parent` `family.child` | person | **a person** | family edges |
| `relationship.person` | person | **a person** | friend/coworker; kind in context |

Keys marked "edge" link two entities: the `value` is the **target entity's name**
(a place / person / organization), which is created if new.

## Modeling rules (important)

1. **Addresses live on a place, never on a person.** Don't write
   `address.city` with subject a person — it will be rejected.
   "Dad lives in Santa Clara" → two fact items:
   ```text
   remember_facts(facts_json='[
     {"subject": "dad",  "key": "residence.place", "value": "home"},
     {"subject": "home", "key": "address.city",    "value": "Santa Clara"}
   ]')
   ```
2. **Work** splits into employer and location:
   `work.organization` (the company) and `work.place` (the office).
   If the user names a new employer, write `work.organization` first, then
   profile facts on that organization if needed.
3. **Family** is person-to-person: `family.spouse` / `family.parent` /
   `family.child` between people.
   Family member attributes live on the target person entity. Do **not** invent
   compound keys like `family.child.name`, `family.spouse.nickname`,
   `family.parent.birth_date`, or `relationship.person.gender`.
4. A **full address** is several fields → several items in the same
   `remember_facts` JSON array (street, city, state, zip).
5. **Birth dates require a full year** (`YYYY-MM-DD`). If the user only says
   "June 3" / "6月3日", ask which year instead of writing `profile.birth_date`.
6. A short introduction often contains many facts. Extract each explicit fact
   separately, one item per fact.

## Sensitive facts

Address details, phone, email, etc. are private: `remember_facts` returns result
items with `status: needs_confirmation` and a `confirmation_id`. Ask the user to
confirm, then call `confirm_fact(confirmation_id)`.

## Examples

```text
"我家在 Santa Clara, CA 95051"
  remember_facts(facts_json='[
    {"subject": "home", "key": "address.city",  "value": "Santa Clara"},
    {"subject": "home", "key": "address.state", "value": "CA"},
    {"subject": "home", "key": "address.zip",   "value": "95051"}
  ]')
  # address.zip is private → confirm if requested by the tool result

"以后天气用摄氏"
  remember_facts(facts_json='[
    {"subject": "self", "key": "preferences.temperature_unit", "value": "celsius"}
  ]')

"我老婆在 Apple 上班,办公室在 Cupertino"
  remember_facts(facts_json='[
    {"subject": "self",  "key": "family.spouse",     "value": "Alice"},  # or her name
    {"subject": "Alice", "key": "work.organization", "value": "Apple"},
    {"subject": "Alice", "key": "work.place",        "value": "Cupertino office"}
  ]')

"我有个小宝宝，名字叫 Huddy，生日是 2024-03-12，是个男宝宝"
  remember_facts(facts_json='[
    {"subject": "self",  "key": "family.child",       "value": "Huddy"},
    {"subject": "Huddy", "key": "family.parent",      "value": "self"},
    {"subject": "Huddy", "key": "profile.name",       "value": "Huddy"},
    {"subject": "Huddy", "key": "profile.nickname",   "value": "Huddy"},
    {"subject": "Huddy", "key": "profile.birth_date", "value": "2024-03-12"},
    {"subject": "Huddy", "key": "profile.gender",     "value": "male"}
  ]')
  # profile.birth_date is private → confirm if requested by the tool result
```
