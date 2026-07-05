---
name: knowledge-facts
description: How to record durable personal/household facts with remember_fact — the predicate keys and the modeling rules for addresses, residence, work, and family.
metadata: {"nanobot":{"emoji":"🧠"}}
---

# Recording facts (remember_fact)

Use `remember_fact(subject, key, value)` only when the user **explicitly states a
durable fact** (a home, a preference, a family member, a contact). Never call it
for current weather/time/traffic, transient locations, or anything you're guessing.
The server normalizes and validates; you just pick a good `subject` and `key`.

## Subject

- `self` — the current user ("I / my ..."). Resolves to their person entity.
- `home` — the household home (a place).
- a person's name / alias ("dad", "妈妈", "Alice").

## Keys (prefer these dotted keys)

| Key | On (subject) | Value | Notes |
|---|---|---|---|
| `profile.name` | person | the name | |
| `profile.birth_date` | person | YYYY-MM-DD | private |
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
   "Dad lives in Santa Clara" → two facts:
   - `remember_fact("dad", "residence.place", "home")`  (dad → the place)
   - `remember_fact("home", "address.city", "Santa Clara")`  (the place's city)
2. **Work** splits into employer and location:
   `work.organization` (the company) and `work.place` (the office).
3. **Family** is person-to-person: `family.spouse` / `family.parent` /
   `family.child` between people.
4. A **full address** is several fields → several calls (street, city, state, zip).

## Sensitive facts

Address details, phone, email, etc. are private: `remember_fact` returns a
confirmation request with a `confirmation_id`. Ask the user to confirm, then call
`confirm_fact(confirmation_id)`.

## Examples

```text
"我家在 Santa Clara, CA 95051"
  remember_fact("home", "address.city",  "Santa Clara")
  remember_fact("home", "address.state", "CA")
  remember_fact("home", "address.zip",   "95051")   # private → confirm

"以后天气用摄氏"
  remember_fact("self", "preferences.temperature_unit", "celsius")

"我老婆在 Apple 上班,办公室在 Cupertino"
  remember_fact("self", "family.spouse", "Alice")            # or her name
  remember_fact("Alice", "work.organization", "Apple")
  remember_fact("Alice", "work.place", "Cupertino office")
```
