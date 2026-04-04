from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.loop import AgentLoop
from nanobot.session.session import Session


class _FakeSessionStore:
    def append_entries(self, session: Session, entries: list[dict]) -> None:
        session.messages.extend(entries)

    def persist_turn_messages(
        self,
        session: Session,
        messages: list[dict],
        *,
        skip: int,
        runtime_context_tag: str,
        tool_result_max_chars: int,
    ) -> None:
        from datetime import datetime, timezone

        new_entries: list[dict] = []
        for message in messages[skip:]:
            entry = dict(message)
            role, content = entry.get("role"), entry.get("content")
            if role == "assistant" and not content and not entry.get("tool_calls"):
                continue
            if role == "tool" and isinstance(content, str) and len(content) > tool_result_max_chars:
                entry["content"] = content[:tool_result_max_chars] + "\n... (truncated)"
            elif role == "user":
                if isinstance(content, str) and content.startswith(runtime_context_tag):
                    parts = content.split("\n\n", 1)
                    if len(parts) > 1 and parts[1].strip():
                        entry["content"] = parts[1]
                    else:
                        continue
                if isinstance(content, list):
                    filtered = []
                    for item in content:
                        if (
                            item.get("type") == "text"
                            and isinstance(item.get("text"), str)
                            and item["text"].startswith(runtime_context_tag)
                        ):
                            continue
                        if item.get("type") == "image_url" and item.get("image_url", {}).get(
                            "url", ""
                        ).startswith("data:image/"):
                            filtered.append({"type": "text", "text": "[image]"})
                        else:
                            filtered.append(item)
                    if not filtered:
                        continue
                    entry["content"] = filtered
            entry.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
            new_entries.append(entry)
        if new_entries:
            self.append_entries(session, new_entries)


def _mk_loop() -> AgentLoop:
    loop = AgentLoop.__new__(AgentLoop)
    loop._TOOL_RESULT_MAX_CHARS = 500
    loop.session_store = _FakeSessionStore()
    return loop


def test_save_turn_skips_multimodal_user_when_only_runtime_context() -> None:
    loop = _mk_loop()
    session = Session(key="test:runtime-only")
    runtime = DefaultContextAssembler._RUNTIME_CONTEXT_TAG + "\nCurrent Time: now (UTC)"

    loop._save_turn(
        session,
        [{"role": "user", "content": [{"type": "text", "text": runtime}]}],
        skip=0,
    )
    assert session.messages == []


def test_save_turn_keeps_image_placeholder_after_runtime_strip() -> None:
    loop = _mk_loop()
    session = Session(key="test:image")
    runtime = DefaultContextAssembler._RUNTIME_CONTEXT_TAG + "\nCurrent Time: now (UTC)"

    loop._save_turn(
        session,
        [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": runtime},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
                ],
            }
        ],
        skip=0,
    )
    assert session.messages[0]["content"] == [{"type": "text", "text": "[image]"}]
