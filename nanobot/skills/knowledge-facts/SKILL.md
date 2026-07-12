---
name: knowledge-facts
description: How to record durable personal/household knowledge with remember_graph - predicate keys and modeling rules for entities, addresses, residence, work, and family.
metadata: {"nanobot":{"emoji":"🧠"}}
---

# Recording knowledge

Use `remember_graph(graph_json="{...}")` when the user **explicitly states
durable knowledge** involving people, places, organizations, providers, family
members, or relationships among multiple entities. You choose the entities and
the relations/properties; the server resolves/creates nodes, validates
predicates, writes private knowledge directly, and asks for confirmation only
for secret writes.

Never call this tool for current weather/time/traffic, transient locations, or
anything you're guessing.

Preferred `remember_graph` shape:

```text
remember_graph(graph_json='{
  "entities": [
    {"ref": "child", "type": "person", "name": "Baby Example"},
    {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"}
  ],
  "set": {
    "properties": [
      {"entity_ref": "child", "key": "profile.name", "value": "Baby Example"}
    ],
    "relations": [
      {"subject_ref": "self", "relation_type": "family.child", "object_ref": "child"},
      {"subject_ref": "child", "relation_type": "healthcare.pediatrician", "object_ref": "doctor"}
    ]
  }
}')
```

Use local `ref` values only inside the graph JSON. `set.properties` writes
literal properties on an entity; `set.relations` writes entity-to-entity edges.
Do not use the old `facts[]` shape.

Use `delete.properties` / `delete.relations` only when the user explicitly asks
to remove, forget, or correct durable knowledge. Delete by key/relation type and
include a value or `object_ref` when needed to disambiguate.

For learned predicates, every `set.properties` / `set.relations` item should
use `predicate_source`:

- `existing` — the predicate is already in the catalog or came from
  `search_knowledge` / the available predicate list.
- `declared` — the predicate is declared in this same `graph_json.predicates[]`.

If a predicate already exists, mark the write as `existing`; do not redeclare it
as if it were new.

If you need to update a specific existing entity and there may be ambiguity,
call `search_knowledge` first. If it returns the intended entity, include
`entity_id` in the matching `entities[]` item:

```text
{"ref": "doctor", "type": "person", "entity_id": "731894205617438021"}
```

For updates to an existing entity, prefer this card-first flow:

1. Call `search_knowledge` with the user's name/alias.
2. If there is one intended entity, call `get_entity_card(entity_id=...)`.
3. Compare the current card with the user's requested change.
4. Call `remember_graph` with `set` and/or `delete` patch items.

For brand-new introductions where there is no likely existing entity, you may
call `remember_graph` directly.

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
| `preferences.language` | self/person | language | |
| `preferences.distance_unit` | self/person | miles / kilometers | |
| `preferences.weight_unit` | self/person | pounds / kilograms | |
| `address.street` `address.city` `address.state` `address.zip` `address.country` | **place** | the value | street/zip are private |
| `contact.phone` | person/place/organization | phone number | private, multi-value |
| `contact.email` | person/place/organization | email address | private, multi-value |
| `contact.website` | person/place/organization | website URL | multi-value |
| `contact.emergency_contact` | person | **a person** | private edge |
| `residence.place` | person | **a place** (e.g. `home`) | where they live (edge) |
| `work.organization` | person | **an organization** | employer (edge) |
| `work.place` | person | **a place** | office location (edge) |
| `work.title` | person | job title / role | |
| `healthcare.primary_care_doctor` | person | **a person** | primary care doctor (edge, private) |
| `healthcare.pediatrician` | person | **a person** | primary pediatrician (edge, private) |
| `healthcare.dentist` | person | **a person** | dentist / dental care provider (edge, private) |
| `healthcare.pharmacy` | person | **a place** | pharmacy (edge, private) |
| `family.spouse` `family.parent` `family.child` | person | **a person** | family edges; write both directions when clear |
| `relationship.friend` | person | **a person** | friend relationship |
| `relationship.coworker` | person | **a person** | coworker / colleague relationship |
| `relationship.neighbor` | person | **a person** | neighbor relationship |

Keys marked "edge" link two entities: the `value` is the **target entity's name**
(a place / person / organization), which is created if new.

If a durable relationship or role is not in the curated table, use a clear
dotted learned role key and declare it in `predicates[]` before using it.
Prefer these safe prefixes:

```text
healthcare.*    medical / care provider roles not listed above
provider.*      generic provider roles not listed above
service.*       household/service roles, e.g. service.cleaner
relationship.*  non-family person relationships not listed above
```

For learned role keys, use `set.relations` with `object_ref` for the target
entity ref. Also write the target entity's own properties separately. If a
learned relationship is reciprocal, declare the needed predicate(s) and write
both directions explicitly; the backend only repairs curated family inverse
edges.

## Modeling rules (important)

1. **Addresses live on a place, never on a person.** Don't write
   `address.city` with subject a person — it will be rejected.
   "Dad lives in Example City" → one relation plus one place property:
   ```text
   remember_graph(graph_json='{
     "entities": [
       {"ref": "dad", "type": "person", "name": "Example Parent"},
       {"ref": "home", "type": "place", "name": "Home"}
     ],
     "set": {
       "properties": [
         {"entity_ref": "home", "key": "address.city", "value": "Example City"}
       ],
       "relations": [
         {"subject_ref": "dad", "relation_type": "residence.place", "object_ref": "home"}
       ]
     }
   }')
   ```
2. **Work** splits into employer and location:
   `work.organization` (the company) and `work.place` (the office).
   If the user names a new employer, write `work.organization` first, then
   profile properties on that organization if needed.
3. **Family** is person-to-person: `family.spouse` / `family.parent` /
   `family.child` between people.
   When the inverse relationship is clear, write both directions explicitly:
   - `self --family.child--> child`
   - `child --family.parent--> self`
   - `self --family.spouse--> spouse`
   - `spouse --family.spouse--> self`

   The backend has a narrow repair fallback for curated family predicates if one
   inverse edge is missing, but do not rely on that for learned predicates.
   Family member attributes live on the target person entity. Do **not** invent
   compound keys like `family.child.name`, `family.spouse.nickname`,
   `family.parent.birth_date`, or `relationship.friend.gender`.
4. **Pediatrician** is a person edge. If the user gives a doctor name and an
   address, write:
   ```text
   child --healthcare.pediatrician--> doctor
   doctor --work.place--> clinic/place
   clinic/place address.* = ...
   ```
   Do not put address fields on the child or the doctor person.
5. A **full address** is several fields → several `set.properties` items on the
   place entity (street, city, state, zip).
6. **Birth dates require a full year** (`YYYY-MM-DD`). If the user only says
   "September 18" / "9月18日", ask which year instead of writing
   `profile.birth_date`.
7. A short introduction often contains many durable properties and relations.
   Extract each explicit item separately, one property/relation per item.
8. **Do not collapse "A's B" into a single subject when B has its own properties.**
   If the user says "A's B address/phone/website is ...", write both:
   - a role/association relation from A to B
   - properties on the B entity itself

   Example shape:
   ```text
   A --role--> B
   B address.street = ...
   B contact.phone = ...
   ```

   If no curated edge exists for the role, use a learned role key with a safe
   prefix such as `healthcare.*`, `provider.*`, or `service.*`.

## Sensitive writes

Address details, phone, email, birthdays, and healthcare relationships are
private: `remember_graph` writes them directly, but default reads/debug views
hide them unless `include_sensitive=true`.

Only secret values require a second confirmation step: SSNs, credit card
numbers, bank account/routing numbers, passports, driver's licenses, passwords,
API keys, recovery codes, and similar credentials. For those, `remember_graph`
returns result items with `status: needs_confirmation` and a `confirmation_id`.
Ask the user to confirm, then call `confirm_knowledge_write(confirmation_id)`.

## Examples

```text
"我家在 Example City, EX 99999"
  remember_graph(graph_json='{
    "entities": [
      {"ref": "home", "type": "place", "name": "Home"}
    ],
    "set": {
      "properties": [
        {"entity_ref": "home", "key": "address.city", "value": "Example City"},
        {"entity_ref": "home", "key": "address.state", "value": "EX"},
        {"entity_ref": "home", "key": "address.zip", "value": "99999"}
      ]
    }
  }')
  # address.zip is private and writes directly; it is hidden from default reads.

"以后天气用摄氏"
  remember_graph(graph_json='{
    "entities": [],
    "set": {
      "properties": [
        {"entity_ref": "self", "key": "preferences.temperature_unit", "value": "celsius"}
      ]
    }
  }')

"我配偶在 Example Org 上班,办公室在 Example Office"
  remember_graph(graph_json='{
    "entities": [
      {"ref": "spouse", "type": "person", "name": "Taylor Example"},
      {"ref": "org", "type": "organization", "name": "Example Org"},
      {"ref": "office", "type": "place", "name": "Example Office"}
    ],
    "set": {
      "relations": [
        {"subject_ref": "self", "relation_type": "family.spouse", "object_ref": "spouse"},
        {"subject_ref": "spouse", "relation_type": "family.spouse", "object_ref": "self"},
        {"subject_ref": "spouse", "relation_type": "work.organization", "object_ref": "org"},
        {"subject_ref": "spouse", "relation_type": "work.place", "object_ref": "office"}
      ]
    }
  }')

"我有个小宝宝，名字叫 Baby Example，生日是 2024-11-20，是个男宝宝"
  remember_graph(graph_json='{
    "entities": [
      {"ref": "child", "type": "person", "name": "Baby Example", "aliases": ["Baby"]}
    ],
    "set": {
      "properties": [
        {"entity_ref": "child", "key": "profile.name", "value": "Baby Example"},
        {"entity_ref": "child", "key": "profile.nickname", "value": "Baby"},
        {"entity_ref": "child", "key": "profile.birth_date", "value": "2024-11-20"},
        {"entity_ref": "child", "key": "profile.gender", "value": "male"}
      ],
      "relations": [
        {"subject_ref": "self", "relation_type": "family.child", "object_ref": "child"},
        {"subject_ref": "child", "relation_type": "family.parent", "object_ref": "self"}
      ]
    }
  }')
  # profile.birth_date is private and writes directly; it is hidden from default reads.

"Baby Example 的儿医叫 Dr. Jordan Example, 诊所在 123 Example Medical Plaza Suite 200, Example City, EX 99999"
  remember_graph(graph_json='{
    "entities": [
      {"ref": "child", "type": "person", "name": "Baby Example"},
      {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"},
      {"ref": "clinic", "type": "place", "name": "Example Medical Plaza"}
    ],
    "set": {
      "properties": [
        {"entity_ref": "doctor", "key": "profile.name", "value": "Dr. Jordan Example"},
        {"entity_ref": "clinic", "key": "address.street", "value": "123 Example Medical Plaza Suite 200"},
        {"entity_ref": "clinic", "key": "address.city", "value": "Example City"},
        {"entity_ref": "clinic", "key": "address.state", "value": "EX"},
        {"entity_ref": "clinic", "key": "address.zip", "value": "99999"}
      ],
      "relations": [
        {"subject_ref": "child", "relation_type": "healthcare.pediatrician", "object_ref": "doctor"},
        {"subject_ref": "doctor", "relation_type": "work.place", "object_ref": "clinic"}
      ]
    }
  }')
  # The edge keeps the link from Baby Example to the doctor. Address fields live
  # on the clinic/place reached via the doctor's work.place.

"Example Person 的牙医是 Dr. Dental Example"
  remember_graph(graph_json='{
    "entities": [
      {"ref": "person", "type": "person", "name": "Example Person"},
      {"ref": "dentist", "type": "person", "name": "Dr. Dental Example"}
    ],
    "set": {
      "relations": [
        {"subject_ref": "person", "relation_type": "healthcare.dentist", "object_ref": "dentist"}
      ]
    }
  }')

"Example Person 的清洁服务联系人是 Jordan Cleaner"
  remember_graph(graph_json='{
    "predicates": [
      {
        "predicate": "service.cleaner",
        "value_type": "entity_ref",
        "cardinality": "single_edge",
        "sensitivity": "private",
        "subject_types": ["person"],
        "object_type": "person",
        "description": "A person's house cleaner or cleaning service contact."
      }
    ],
    "entities": [
      {"ref": "person", "type": "person", "name": "Example Person"},
      {"ref": "cleaner", "type": "person", "name": "Jordan Cleaner"}
    ],
    "set": {
      "relations": [
        {
          "subject_ref": "person",
          "relation_type": "service.cleaner",
          "predicate_source": "declared",
          "object_ref": "cleaner"
        }
      ]
    }
  }')

"忘记 Baby Example 的小名 Baby"
  remember_graph(graph_json='{
    "entities": [
      {"ref": "child", "type": "person", "name": "Baby Example"}
    ],
    "delete": {
      "properties": [
        {"entity_ref": "child", "key": "profile.nickname", "value": "Baby"}
      ]
    }
  }')

"Dr. Jordan Example 不再是 Baby Example 的儿医"
  remember_graph(graph_json='{
    "entities": [
      {"ref": "child", "type": "person", "name": "Baby Example"},
      {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"}
    ],
    "delete": {
      "relations": [
        {"subject_ref": "child", "relation_type": "healthcare.pediatrician", "object_ref": "doctor"}
      ]
    }
  }')
```
