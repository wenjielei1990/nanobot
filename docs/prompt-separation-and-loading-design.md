# Prompt Separation And Loading Design

## Goal

Separate prompt **content** from prompt **assembly logic** so that:

1. prompt iteration becomes easier
2. large prompt edits do not require editing Python source files
3. `DefaultContextAssembler` stays focused on orchestration rather than owning long static strings
4. future prompt experiments, overrides, and testing become easier


## Current Situation

Today [context.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/context.py) contains both:

1. prompt assembly logic
2. large static prompt text

Examples:

- `_get_identity()`
- fixed system sections inside `build_system_prompt()`
- static descriptive instructions around skills and runtime behavior

This has some short-term benefits:

- very simple implementation
- easy to follow in one file
- no separate loader layer

But it also creates friction:

- prompt tuning and code changes are mixed together
- long string diffs are noisy
- experimentation becomes harder
- future prompt overrides are awkward


## Core Recommendation

Split the system into two layers:

### 1. Prompt Content Layer

This layer stores mostly static text fragments in files.

Examples:

- identity text
- default system instructions
- skills intro section
- reusable section templates

### 2. Prompt Assembly Layer

This layer stays in Python and is responsible for:

- loading prompt sections
- deciding section order
- injecting dynamic values
- adding memory
- adding bootstrap files
- adding runtime context
- formatting multimodal user input

In other words:

- prompt text moves out of code
- prompt orchestration stays in `DefaultContextAssembler`


## What Should Move Out Of Code

These are strong candidates for external prompt files:

### Identity / Core Instructions

Current `_get_identity()` text is mostly static and should move first.

Suggested file:

- `nanobot/prompts/default/identity.md`

### Static Skills Section Template

The wrapper text around skill summaries can move out.

Suggested file:

- `nanobot/prompts/default/skills.md`

### Optional Default System Section Wrapper

If needed, other stable descriptive sections can live in files too.

Suggested files:

- `nanobot/prompts/default/system_intro.md`
- `nanobot/prompts/default/runtime_guidelines.md`


## What Should Stay In Code

These pieces are still better expressed in Python:

### Dynamic Runtime Context

- `_build_runtime_context(...)`

Reason:

- it depends on current time, channel, chat id
- it is generated dynamically per turn

### External Memory Formatting

- `_format_external_memory(...)`

Reason:

- this is transformation logic, not pure prompt content

### Prompt Assembly Order

- `build_system_prompt(...)`
- `build_messages(...)`

Reason:

- this is orchestration
- code is the right place to define composition rules

### Multimodal Input Construction

- `_build_user_content(...)`

Reason:

- it is media handling logic, not prompt content


## Suggested Directory Layout

Start with a very small structure:

```text
nanobot/
  prompts/
    default/
      identity.md
      skills.md
```

If later needed:

```text
nanobot/
  prompts/
    default/
      identity.md
      skills.md
      runtime_guidelines.md
```

Keep this lightweight. Do not introduce a large prompt framework yet.


## Suggested Loader Design

Introduce a very thin loader, for example:

- `nanobot/prompting/loader.py`

Possible responsibilities:

- load prompt text by section name
- cache file contents
- support default prompt pack loading

Example shape:

```python
class PromptLoader:
    def __init__(self, base_dir: Path): ...
    def load(self, name: str) -> str: ...
```

`DefaultContextAssembler` would then do something like:

1. load `identity.md`
2. load optional section templates
3. inject dynamic sections in code
4. concatenate everything into the final system prompt


## Variable Strategy

Do not begin with a heavy templating engine.

For the first phase, prefer:

- raw markdown files
- minimal Python string formatting only where needed

For example:

- mostly static files
- dynamic values inserted in code around them

Avoid immediately introducing:

- Jinja
- custom prompt DSL
- complex inheritance between prompt packs

Those may become useful later, but they are unnecessary now.

### Recommended Variable Style

Use a very small number of explicit named placeholders in prompt files.

Example:

```md
# nanobot

## Runtime
{runtime}

## Workspace
Your workspace is at: {workspace_path}
```

Then render in code with a thin helper.

Suggested shape:

```python
def render_prompt(template: str, **vars: str) -> str:
    try:
        return template.format(**vars)
    except KeyError as exc:
        raise ValueError(f"Missing prompt variable: {exc.args[0]}") from exc
```

This is preferred over:

- repeated manual `.replace(...)`
- immediate adoption of a large templating engine
- embedding control flow directly in prompt files

### Why This Works Well

- explicit variable names are easy to review
- missing variables fail loudly
- prompt files stay mostly plain markdown
- `DefaultContextAssembler` remains the owner of runtime values

### Recommended Responsibility Split

- prompt file:
  - owns static content and placeholder locations
- assembler:
  - prepares runtime values
  - decides which sections are rendered
- render helper:
  - performs substitution
  - validates that required variables exist

### Keep Variable Count Small

If a prompt section needs many variables, that is usually a signal that too much
logic is moving into the prompt file.

As a rule of thumb:

- simple stable prompt sections can use placeholders
- highly dynamic sections should stay assembled in Python

Examples of good placeholder candidates:

- `{workspace_path}`
- `{runtime}`
- `{skills_summary}`

Examples of sections that should still mostly stay in code:

- runtime context blocks
- multimodal user message construction
- memory insertion
- conditional section ordering


## Override Strategy

The long-term design should allow two levels:

### 1. Repository Default Prompt Pack

Stored with the codebase:

- `nanobot/prompts/default/...`

### 2. Optional Workspace Override

Later, allow a workspace to override one or more prompt files:

- `workspace/prompts/identity.md`
- `workspace/prompts/skills.md`

This would support:

- private assistant personalities
- research prompt experiments
- project-specific agent behavior

But this should be Phase 2, not Phase 1.


## Testing Recommendation

If prompt text moves into files, add tests at the prompt assembly boundary.

Recommended tests:

### 1. Snapshot / Golden Prompt Tests

Build the final system prompt and compare against expected structure.

This helps catch:

- missing sections
- broken loader paths
- accidental prompt regressions

### 2. Assembly Logic Tests

Keep testing:

- memory insertion
- runtime context injection
- bootstrap file inclusion
- skills summary inclusion

These should continue to test `DefaultContextAssembler`, not the prompt file contents themselves.


## Recommended Migration Plan

### Phase 1

Move the largest static prompt text out first:

1. create `nanobot/prompts/default/identity.md`
2. add a minimal `PromptLoader`
3. update `DefaultContextAssembler._get_identity()` to load from file

This gives most of the benefit with very little architectural change.

### Phase 2

Move secondary static wrappers:

1. skills wrapper text
2. other stable system sections

### Phase 3

Add optional prompt overrides and prompt-oriented tests.


## Recommended Scope Control

This should remain a prompt-organization project, not a new subsystem.

Avoid turning it into:

- prompt marketplace infrastructure
- versioned prompt orchestration framework
- generic template engine platform

The right near-term outcome is simply:

- prompt content is easier to edit
- assembler logic is easier to read
- future prompt experiments are less invasive


## Final Recommendation

The best path is:

1. move large static prompt text out of `context.py`
2. keep prompt assembly logic in `DefaultContextAssembler`
3. introduce only a thin file loader
4. defer prompt overrides and richer prompt packs until later

In short:

**separate prompt text from prompt orchestration, but keep the runtime design simple.**
