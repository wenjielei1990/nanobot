"""Tests for the prompt budget core: token estimation, component build,
reconciliation (unattributed residual), rollup, and assembly profiling."""

from __future__ import annotations

from nanobot.core.prompt_budget import (
    PromptBudgetComponent,
    PromptBudgetProfile,
    estimate_tokens,
    make_component,
    profile_assembly,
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
            PromptBudgetComponent(name="system.skills.list", chars=200, estimated_tokens=60),
            PromptBudgetComponent(name="system.profile.soul", chars=100, estimated_tokens=30),
            PromptBudgetComponent(name="history.l1.tool_results", chars=80, estimated_tokens=20),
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
    assert {"system.base", "system.skills.list", "current.runtime_context", "current.user"} <= set(comps)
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
    assert len(top["preview"]) <= 80
