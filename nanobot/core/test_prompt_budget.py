"""Tests for the prompt budget core: token estimation, component build,
reconciliation (unattributed residual), rollup, and assembly profiling."""

from __future__ import annotations

from nanobot.core.prompt_budget import (
    PromptBudgetComponent,
    PromptBudgetProfile,
    estimate_tokens,
    make_component,
    profile_assembly,
    profile_provider_call,
    tool_schemas_component,
)


def _by_name(profile: PromptBudgetProfile) -> dict[str, PromptBudgetComponent]:
    return {c.name: c for c in profile.components}


def test_estimate_tokens_empty_is_zero() -> None:
    assert estimate_tokens("") == 0


def test_estimate_tokens_ascii_prose() -> None:
    # 11 ascii chars / 4 -> ceil(2.75) = 3
    assert estimate_tokens("hello world") == 3


def test_estimate_tokens_cjk_is_one_per_char() -> None:
    assert estimate_tokens("今天天气") == 4


def test_estimate_tokens_dense_kind_packs_tighter() -> None:
    # json kind uses /3 for ascii: 11 / 3 -> ceil(3.67) = 4
    assert estimate_tokens("hello world", kind="json") == 4
    assert estimate_tokens("hello world", kind="json") > estimate_tokens("hello world")


def test_estimate_tokens_mixed_cjk_and_ascii() -> None:
    assert estimate_tokens("今天 weather") == 4


def test_make_component_from_string() -> None:
    comp = make_component("current.user", "hello world")
    assert comp.name == "current.user"
    assert comp.chars == 11
    assert comp.estimated_tokens == 3
    assert comp.message_count == 1


def test_make_component_from_list_sums_pieces() -> None:
    comp = make_component("history.l1.user", ["hi", "there"])
    assert comp.chars == 7
    assert comp.estimated_tokens == 3  # ceil(2/4)=1 + ceil(5/4)=2
    assert comp.message_count == 2


def test_profile_derives_estimated_total_and_percent() -> None:
    profile = PromptBudgetProfile(
        components=[
            PromptBudgetComponent(name="a", chars=400, estimated_tokens=100),
            PromptBudgetComponent(name="b", chars=200, estimated_tokens=50),
        ]
    )
    assert profile.estimated_prompt_tokens == 150
    assert profile.components[0].percent_estimated == 100 / 150
    assert profile.components[1].percent_estimated == 50 / 150
    assert profile.unattributed_tokens is None
    assert profile.components[0].percent is None


def test_reconcile_surfaces_unattributed_residual() -> None:
    profile = PromptBudgetProfile(
        components=[
            PromptBudgetComponent(name="a", chars=400, estimated_tokens=100),
            PromptBudgetComponent(name="b", chars=200, estimated_tokens=50),
        ]
    )
    profile.reconcile_with_provider_usage(
        prompt_tokens=200, completion_tokens=30, total_tokens=230
    )
    assert profile.provider_prompt_tokens == 200
    assert profile.unattributed_tokens == 50  # 200 - (100 + 50)
    assert profile.components[0].percent == 100 / 200
    attributed = sum(c.estimated_tokens for c in profile.components)
    assert attributed + profile.unattributed_tokens == 200


def test_reconcile_handles_estimate_overshoot() -> None:
    profile = PromptBudgetProfile(
        components=[PromptBudgetComponent(name="a", chars=400, estimated_tokens=120)]
    )
    profile.reconcile_with_provider_usage(prompt_tokens=100)
    assert profile.unattributed_tokens == -20


def test_rollup_aggregates_by_path_level() -> None:
    profile = PromptBudgetProfile(
        components=[
            PromptBudgetComponent(
                name="system.skills.list", chars=200, estimated_tokens=60
            ),
            PromptBudgetComponent(
                name="system.profile.soul", chars=100, estimated_tokens=30
            ),
            PromptBudgetComponent(
                name="history.l1.tool_results", chars=80, estimated_tokens=20
            ),
        ]
    )
    levels = profile.rollup()
    assert levels["system"]["estimated_tokens"] == 90  # 60 + 30
    assert levels["system.skills"]["estimated_tokens"] == 60
    assert levels["history"]["estimated_tokens"] == 20
    assert levels["history.l1.tool_results"]["chars"] == 80  # leaf is a level too


def test_profile_assembly_system_and_current() -> None:
    profile = profile_assembly(
        system_sections=[
            ("system.base", "You are nanobot."),
            ("system.skills.list", "weather, calendar"),
        ],
        history=[],
        runtime_context="User Current Time: 2026-06-29",
        user_content="hi",
    )
    comps = _by_name(profile)
    assert {
        "system.base",
        "system.skills.list",
        "current.runtime_context",
        "current.user",
    } <= set(comps)
    assert comps["current.user"].chars == 2


def test_profile_assembly_history_roles() -> None:
    history = [
        {"role": "user", "content": "weather?", "message_id": "h1"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "exec", "arguments": "{}"}}],
        },
        {"role": "tool", "content": "sunny 66", "message_id": "h2"},
        {"role": "assistant", "content": "It's sunny."},
    ]
    comps = _by_name(profile_assembly([], history, "ctx", "thanks"))
    assert {
        "history.l1.user",
        "history.l1.tool_calls",
        "history.l1.tool_results",
        "history.l1.assistant",
    } <= set(comps)
    assert comps["history.l1.user"].message_count == 1


def test_profile_assembly_counts_media() -> None:
    user_content = [
        {"type": "text", "text": "look"},
        {"type": "image_url", "image_url": {"url": "..."}},
    ]
    comps = _by_name(profile_assembly([], [], "ctx", user_content))
    assert comps["current.media"].message_count == 1
    assert comps["current.user"].chars == len("look")


def test_profile_assembly_top_messages_reference_ids() -> None:
    history = [{"role": "tool", "content": "X" * 300, "message_id": "big"}]
    profile = profile_assembly([("system.base", "s")], history, "ctx", "hi", top_n=1)
    top = profile.top_messages[0]
    assert top["component"] == "history.l1.tool_results"
    assert top["message_id"] == "big"
    assert top["chars"] == 300
    assert top["text"] == "X" * 300
    assert len(top["preview"]) <= 80


def test_tool_schemas_component_estimates_as_dense_json() -> None:
    comp = tool_schemas_component(
        [
            {"type": "function", "function": {"name": "exec", "parameters": {}}},
            {"type": "function", "function": {"name": "search", "parameters": {}}},
        ]
    )
    assert comp.name == "tool_schemas"
    assert comp.message_count == 2
    assert comp.chars > 0
    assert comp.estimated_tokens > 0
    tools = comp.metadata["tools"]
    assert {tool["name"] for tool in tools} == {"search", "exec"}
    assert all(tool["chars"] > 0 for tool in tools)
    assert all(tool["estimated_tokens"] > 0 for tool in tools)


def test_tool_schemas_component_empty_is_zero() -> None:
    comp = tool_schemas_component([])
    assert comp.chars == 0
    assert comp.estimated_tokens == 0
    assert comp.message_count == 0


def test_profile_provider_call_adds_tool_schemas_without_mutating_base() -> None:
    base = profile_assembly([("system.base", "You are nanobot.")], [], "ctx", "hi")
    base_total = base.estimated_prompt_tokens
    tools = [{"type": "function", "function": {"name": "exec", "parameters": {}}}]

    full = profile_provider_call(base, tools)

    names = {c.name for c in full.components}
    assert "tool_schemas" in names
    assert "system.base" in names
    assert full.estimated_prompt_tokens > base_total
    # base profile is untouched (no tool_schemas, total unchanged).
    assert base.estimated_prompt_tokens == base_total
    assert "tool_schemas" not in {c.name for c in base.components}


def test_profile_provider_call_counts_current_turn_tool_messages() -> None:
    base = profile_assembly([("system.base", "You are nanobot.")], [], "ctx", "hi")
    tools = [{"type": "function", "function": {"name": "exec", "parameters": {}}}]

    full = profile_provider_call(
        base,
        tools,
        extra_messages=[
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "exec", "arguments": '{"command":"pwd"}'},
                    }
                ],
            },
            {
                "role": "tool",
                "content": "/tmp/project",
                "tool_call_id": "call-1",
                "name": "exec",
            },
        ],
    )

    comps = _by_name(full)
    assert comps["current.tool_calls"].estimated_tokens > 0
    assert comps["current.tool_results"].chars == len("/tmp/project")


def test_as_trace_dict_serializes_reconciled_profile() -> None:
    profile = PromptBudgetProfile(
        components=[
            PromptBudgetComponent(name="system.base", chars=400, estimated_tokens=100),
            PromptBudgetComponent(
                name="tool_schemas",
                chars=300,
                estimated_tokens=80,
                metadata={"tools": [{"name": "exec", "estimated_tokens": 80}]},
            ),
        ]
    )
    profile.reconcile_with_provider_usage(
        prompt_tokens=220, completion_tokens=15, total_tokens=235
    )
    payload = profile.as_trace_dict()

    assert payload["estimated_prompt_tokens"] == 180
    assert payload["provider_prompt_tokens"] == 220
    assert payload["unattributed_tokens"] == 40
    assert {c["name"] for c in payload["components"]} == {"system.base", "tool_schemas"}
    tool_component = next(
        component
        for component in payload["components"]
        if component["name"] == "tool_schemas"
    )
    assert tool_component["metadata"]["tools"][0]["name"] == "exec"
    assert payload["rollup"]["system"]["estimated_tokens"] == 100
