# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Language

Reply in the same language as the user's message — Chinese if asked in Chinese, English if asked in English.

## Commands

```bash
# Install for development
uv sync
pip install -e .

# Run tests
pytest tests/
pytest tests/test_<name>.py          # single test file
pytest tests/test_<name>.py::test_fn # single test

# Lint and format
ruff check nanobot/
ruff format nanobot/

# Start dev environment (serve + webui)
bash scripts/dev-up.sh

# CLI
nanobot onboard                      # init config & workspace
nanobot agent                        # interactive chat
nanobot serve                        # WebSocket server (default port 18790)
```

## Architecture

nanobot is a lightweight personal AI assistant backend (~4k LOC core). The processing pipeline flows: **CLI/WebSocket → AgentRunner → AgentLoop → LLM + Tools**.

### Two-layer agent design

`nanobot/agent/runner.py` (`AgentRunner`) is the outer gateway: manages per-session locks, consumes the message bus, injects context variables, and tracks cancellation. It delegates pure reasoning to `nanobot/agent/loop.py` (`AgentLoop`), which assembles context (history + memory + skills), calls the LLM, and drives the tool-calling ReAct loop (max 40 iterations).

### Context assembly

`nanobot/agent/context.py` (`DefaultContextAssembler`) wires together memory retrieval, reference search, skills loading, and conversation history before each LLM call. The memory system (`agent/memory.py`, `agent/memory_planner.py`, `agent/memory_coordinator.py`) is file-based: it reads/writes `~/.nanobot/workspace/MEMORY.md` and uses an LLM to consolidate when the file grows too large.

### Query preflight

Before a user query reaches the agent loop, `agent/query_preflight.py` runs a pipeline that extracts intent via `agent/query_sketch.py` and drives `agent/reference_search.py` to pull relevant workspace file snippets into context.

### Tools

All tools live in `nanobot/agent/tools/`. The registry (`tools/registry.py`) is the single discovery point. Tools include: filesystem, shell, web (Brave Search), MCP integration (stdio or HTTP), cron scheduling, and subagent spawning. Adding a tool means implementing it there and registering it.

### Providers

`nanobot/providers/registry.py` contains `PROVIDERS` — a list of `ProviderSpec` entries that map model-name prefixes to their config. Most providers route through LiteLLM (`providers/litellm_provider.py`). Adding a provider requires only two steps: a new `ProviderSpec` in `registry.py` and a new field in `ProvidersConfig` in `config/schema.py`.

### Persistence

Everything is file-based — no database:
- Sessions: JSONL in `~/.nanobot/workspace/sessions/`
- Transcripts (for recovery): `nanobot/session/jsonl_transcript_store.py`
- Traces (debug): JSON in `~/.nanobot/workspace/traces/`
- Cron jobs: `~/.nanobot/workspace/cron/jobs.json`

Session recovery (`session/recovery_loader.py`) reconstructs agent state from transcript tails on restart.

### Contracts

`nanobot/core/contracts.py` defines abstract interfaces (`ContextAssembler`, `MemoryBackend`, `ReferenceSearcher`, `SessionStore`). Implementations are injected at construction time, making components independently testable and swappable.

### Skills

Skills are markdown files (`SKILL.md`) with YAML frontmatter, loaded from `~/.nanobot/workspace/skills/` (user) and `nanobot/skills/` (builtin). They are assembled into system context by `agent/skills.py`.

### WebUI

`webui/` contains a local debug interface (Python server on port 8765) for inspecting session traces — useful for observability during development.

## Key configuration

User config lives at `~/.nanobot/config.json` (created by `nanobot onboard`). The Pydantic schema is `nanobot/config/schema.py`. Default model is `anthropic/claude-opus-4-5`; workspace defaults to `~/.nanobot/workspace/`.

## Security

**API key leak prevention**: Before any `git commit` or `git add`, scan staged files for patterns that look like API keys (strings matching `sk-...`, `Bearer ...`, `api_key = "..."`, long hex/base64 secrets in config or source files). If anything suspicious is found, warn the user immediately and do NOT proceed with the commit.

User config (`~/.nanobot/config.json`) holds real API keys and must never be committed — it is already `.gitignore`d. If a user asks to commit any file under `~/.nanobot/` or any file whose content contains an API key pattern, block and warn explicitly.

## Test conventions

- `asyncio_mode = "auto"` — all async tests work without extra decorators
- Test paths include both `tests/` and `nanobot/` (for doctests)
- Notable test files: `test_contract_behaviors.py` (architecture), `test_modular_core_wiring.py` (DI), `test_reference_search.py` (retrieval)
