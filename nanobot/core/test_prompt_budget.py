"""Tests for the prompt budget core model: token estimation, component build,
and reconciliation with real provider usage (unattributed residual)."""

from __future__ import annotations

from nanobot.core.prompt_budget import (
    PromptBudgetComponent,
    PromptBudgetProfile,
    estimate_tokens,
    make_component,
)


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
    # "今天 weather": 2 cjk + 8 ascii (space + 7) -> 2 + ceil(8/4) ... computed together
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
    # Not reconciled yet.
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

    # Components keep their estimates; the gap is surfaced, not smeared.
    assert profile.provider_prompt_tokens == 200
    assert profile.unattributed_tokens == 50  # 200 - (100 + 50)
    assert profile.components[0].percent == 100 / 200
    assert profile.components[1].percent == 50 / 200
    # components + unattributed reconstruct the real total.
    attributed = sum(c.estimated_tokens for c in profile.components)
    assert attributed + profile.unattributed_tokens == 200


def test_reconcile_handles_estimate_overshoot() -> None:
    # If the heuristic overshot, unattributed goes negative (still consistent).
    profile = PromptBudgetProfile(
        components=[PromptBudgetComponent(name="a", chars=400, estimated_tokens=120)]
    )
    profile.reconcile_with_provider_usage(prompt_tokens=100)
    assert profile.unattributed_tokens == -20
