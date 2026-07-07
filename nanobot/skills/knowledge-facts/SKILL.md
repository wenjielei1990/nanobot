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
- a person's name / alias ("dad", "妈妈", "Taylor Example").
- a place / organization / service provider name when the key expects that
  subject type ("Baby Example's pediatrician", "Example office", "Example Org").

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

If a durable relationship or role is not in the curated table, use a clear
dotted learned role key instead of hiding the relationship inside a compound
subject string. Prefer these safe prefixes:

```text
healthcare.*    medical / care provider roles, e.g. healthcare.pediatrician
provider.*      service/provider roles, e.g. provider.dentist
service.*       household/service roles, e.g. service.cleaner
relationship.*  general durable association roles
```

For learned role keys, the `value` should be the target entity label. Also write
the target entity's own facts separately.

## Modeling rules (important)

1. **Addresses live on a place, never on a person.** Don't write
   `address.city` with subject a person — it will be rejected.
   "Dad lives in Example City" → two fact items:
   ```text
   remember_facts(facts_json='[
     {"subject": "dad",  "key": "residence.place", "value": "home"},
     {"subject": "home", "key": "address.city",    "value": "Example City"}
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
   "September 18" / "9月18日", ask which year instead of writing
   `profile.birth_date`.
6. A short introduction often contains many facts. Extract each explicit fact
   separately, one item per fact.
7. **Do not collapse "A's B" into a single subject when B has its own facts.**
   If the user says "A's B address/phone/website is ...", write both:
   - a role/association fact from A to B
   - facts on the B entity itself

   Example shape:
   ```text
   A --role--> B
   B address.street = ...
   B contact.phone = ...
   ```

   If no curated edge exists for the role, use a learned role key with a safe
   prefix such as `healthcare.*`, `provider.*`, or `service.*`.

## Sensitive facts

Address details, phone, email, etc. are private: `remember_facts` returns result
items with `status: needs_confirmation` and a `confirmation_id`. Ask the user to
confirm, then call `confirm_fact(confirmation_id)`.

## Examples

```text
"我家在 Example City, EX 99999"
  remember_facts(facts_json='[
    {"subject": "home", "key": "address.city",  "value": "Example City"},
    {"subject": "home", "key": "address.state", "value": "EX"},
    {"subject": "home", "key": "address.zip",   "value": "99999"}
  ]')
  # address.zip is private → confirm if requested by the tool result

"以后天气用摄氏"
  remember_facts(facts_json='[
    {"subject": "self", "key": "preferences.temperature_unit", "value": "celsius"}
  ]')

"我配偶在 Example Org 上班,办公室在 Example Office"
  remember_facts(facts_json='[
    {"subject": "self",           "key": "family.spouse",     "value": "Taylor Example"},
    {"subject": "Taylor Example", "key": "work.organization", "value": "Example Org"},
    {"subject": "Taylor Example", "key": "work.place",        "value": "Example Office"}
  ]')

"我有个小宝宝，名字叫 Baby Example，生日是 2024-11-20，是个男宝宝"
  remember_facts(facts_json='[
    {"subject": "self",         "key": "family.child",       "value": "Baby Example"},
    {"subject": "Baby Example", "key": "family.parent",      "value": "self"},
    {"subject": "Baby Example", "key": "profile.name",       "value": "Baby Example"},
    {"subject": "Baby Example", "key": "profile.nickname",   "value": "Baby"},
    {"subject": "Baby Example", "key": "profile.birth_date", "value": "2024-11-20"},
    {"subject": "Baby Example", "key": "profile.gender",     "value": "male"}
  ]')
  # profile.birth_date is private → confirm if requested by the tool result

"Baby Example 的儿医地址是 123 Example Medical Plaza Suite 200, Example City, EX 99999"
  remember_facts(facts_json='[
    {"subject": "Baby Example", "key": "healthcare.pediatrician", "value": "Baby Example's pediatrician"},
    {"subject": "Baby Example's pediatrician", "key": "address.street", "value": "123 Example Medical Plaza Suite 200"},
    {"subject": "Baby Example's pediatrician", "key": "address.city",   "value": "Example City"},
    {"subject": "Baby Example's pediatrician", "key": "address.state",  "value": "EX"},
    {"subject": "Baby Example's pediatrician", "key": "address.zip",    "value": "99999"}
  ]')
  # Do not only write address.* on "Baby Example's pediatrician"; the role fact
  # keeps the link from Baby Example to that provider.
```
