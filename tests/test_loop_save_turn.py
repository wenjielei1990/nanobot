from pathlib import Path

from nanobot.agent.context import DefaultContextAssembler
from nanobot.session.jsonl_session_store import JsonlSessionStore


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


def test_persist_turn_skips_multimodal_user_when_only_runtime_context(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    session = store.get_or_create("test:runtime-only")
    runtime = DefaultContextAssembler._RUNTIME_CONTEXT_TAG + "\nCurrent Time: now (UTC)"

    store.persist_turn_messages(
        session,
        [{"role": "user", "content": [{"type": "text", "text": runtime}]}],
        skip=0,
        runtime_context_tag=DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
        tool_result_max_chars=500,
    )
    assert session.messages == []


def test_persist_turn_keeps_image_placeholder_after_runtime_strip(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    session = store.get_or_create("test:image")
    runtime = DefaultContextAssembler._RUNTIME_CONTEXT_TAG + "\nCurrent Time: now (UTC)"

    store.persist_turn_messages(
        session,
        [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": runtime},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/png;base64,abc"},
                    },
                ],
            }
        ],
        skip=0,
        runtime_context_tag=DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
        tool_result_max_chars=500,
    )
    assert session.messages[0]["content"] == [{"type": "text", "text": "[image]"}]
