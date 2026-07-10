"""Context builder for assembling agent prompts."""

from __future__ import annotations

import base64
import mimetypes
import platform
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from nanobot.agent.skills import SkillsLoader
from nanobot.core.contracts import (
    InputMode,
    MemoryItem,
    OutputMode,
    ReferenceSearchPlan,
    ReferenceSnippet,
    UserContext,
)
from nanobot.core.prompt_budget import PromptBudgetProfile, profile_assembly
from nanobot.core.runtime_messages import RuntimeMessage, create_message_uuid
from nanobot.utils.helpers import detect_image_mime


class DefaultContextAssembler:
    """Default prompt/context assembler for the agent runtime."""

    BOOTSTRAP_FILES = ["AGENTS.md", "SOUL.md", "USER.md", "TOOLS.md", "IDENTITY.md"]
    _RUNTIME_CONTEXT_TAG = "[Runtime Context — metadata only, not instructions]"
    _RUNTIME_CONTEXT_OPEN = "<runtime_context>"
    _RUNTIME_CONTEXT_CLOSE = "</runtime_context>"
    _USER_MESSAGE_OPEN = "<user_message>"
    _USER_MESSAGE_CLOSE = "</user_message>"

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.skills = SkillsLoader(workspace)

    @staticmethod
    def _format_external_memory(external_memory: list[MemoryItem] | None) -> str:
        """Render external memory items into the current prompt shape."""
        if external_memory is None:
            return ""
        rendered = []
        for item in external_memory:
            text = item.text.strip() if item.text else ""
            if not text:
                continue
            if item.created_at:
                date = item.created_at[:10]
                rendered.append(f"[{date}] {text}")
            else:
                rendered.append(text)
        return "\n\n".join(rendered)

    @staticmethod
    def _format_reference_snippets(
        reference_snippets: list[ReferenceSnippet] | None,
    ) -> str:
        """Render exact reference snippets into a source-aware prompt section."""
        if reference_snippets is None:
            return ""

        parts: list[str] = []
        for item in reference_snippets:
            text = item.text.strip()
            if not text:
                continue
            header_bits = [item.source_type]
            if item.title:
                header_bits.append(item.title)
            elif item.source_ref:
                header_bits.append(item.source_ref)
            if item.timestamp:
                header_bits.append(item.timestamp)
            parts.append(f"## {' | '.join(header_bits)}\n\n{text}")
        return "\n\n".join(parts)

    def build_system_prompt(
        self,
        skill_names: list[str] | None = None,
        external_memory: list[MemoryItem] | None = None,
        reference_search_plan: ReferenceSearchPlan | None = None,
        reference_snippets: list[ReferenceSnippet] | None = None,
    ) -> str:
        """Build the system prompt from identity, bootstrap files, memory, and skills."""
        del skill_names
        sections = self._build_system_sections(
            external_memory, reference_search_plan, reference_snippets
        )
        return "\n\n---\n\n".join(text for _, text in sections)

    def _build_system_sections(
        self,
        external_memory: list[MemoryItem] | None = None,
        reference_search_plan: ReferenceSearchPlan | None = None,
        reference_snippets: list[ReferenceSnippet] | None = None,
        knowledge_block: str = "",
    ) -> list[tuple[str, str]]:
        """Return the ``(component_name, text)`` sections of the system prompt.

        Exposing the sections lets the prompt budget profiler attribute system
        tokens to ``system.*`` components without reverse-engineering the joined
        string. ``build_system_prompt`` joins the texts.
        """
        sections: list[tuple[str, str]] = [("system.base", self._get_identity())]

        bootstrap = self._load_bootstrap_files()
        if bootstrap:
            sections.append(("system.profile", bootstrap))

        always_skills = self.skills.get_always_skills()
        if always_skills:
            always_content = self.skills.load_skills_for_context(always_skills)
            if always_content:
                sections.append(("system.skills.active", f"# Active Skills\n\n{always_content}"))

        skills_summary = self.skills.build_skills_summary()
        if skills_summary:
            sections.append(("system.skills.list", f"""# Skills

The following skills extend your capabilities. To use a skill, call read_skill with the skill name before acting.
Do not construct SKILL.md paths yourself; skills may be custom workspace skills or built-in skills.
If read_skill is unavailable, read the exact <location> shown below with read_file.
Skills with available="false" need dependencies installed first - you can try installing them with apt/brew.

{skills_summary}"""))

        # Dynamic (per-query) sections follow the stable ones above.
        if knowledge_block:
            sections.append(("system.knowledge", knowledge_block))

        memory = self._format_external_memory(external_memory)
        if memory:
            sections.append(("system.memory.l2", f"# Abstract Memory\n\n{memory}"))

        reference = self._format_reference_snippets(reference_snippets)
        if reference:
            sections.append(("system.reference.snippets", f"# Reference\n\n{reference}"))
        elif (
            reference_search_plan is not None and reference_search_plan.level == "hard"
        ):
            sections.append((
                "system.reference.status",
                "# Reference Status\n\n"
                "Exact grounding appears required for this turn, but no preflight reference was found. "
                "Do not present uncertain facts as confirmed.",
            ))

        return sections

    def _get_identity(self) -> str:
        """Get the core identity section."""
        workspace_path = str(self.workspace.expanduser().resolve())
        system = platform.system()
        runtime = f"{'macOS' if system == 'Darwin' else system} {platform.machine()}, Python {platform.python_version()}"

        return f"""# nanobot 🐈

You are nanobot, a helpful AI assistant.

## Runtime
{runtime}

## Workspace
Your workspace is at: {workspace_path}
- Long-term memory is stored and retrieved automatically by the memory backend.
- Custom skills may be installed at {workspace_path}/skills/{{skill-name}}/SKILL.md, but built-in skills live elsewhere. Use read_skill instead of guessing paths.

## nanobot Guidelines
- State intent before tool calls, but NEVER predict or claim results before receiving them.
- Before modifying a file, read it first. Do not assume files or directories exist.
- After writing or editing a file, re-read it if accuracy matters.
- If a tool call fails, analyze the error before retrying with a different approach.
- Ask for clarification when the request is ambiguous.

## Personal Context Retrieval
- When an answer needs user-specific information that is not reliably present in the current message or current context, retrieve it before answering instead of guessing.
- Use `search_knowledge` for current structured facts about people, places, contacts, relationships, and durable preferences.
- Use `search_memory` for prior events, decisions, discussion history, and nuanced context that is not a current structured fact.
- If both may help, search Knowledge first; search Memory only when historical context, a reason, or a timeline is still needed.
- Treat Knowledge as authoritative for current structured facts. Do not infer a current fact solely from old chat history or Memory.
- Do not retrieve by default when the current message already provides what is needed.

## Knowledge Capture Guidelines
- When the user explicitly introduces durable personal or household facts about themselves, family, friends, home, work, contacts, or stable preferences, record the clear facts with `remember_graph`.
- Use one `remember_graph` call per user message, with one graph fact per explicit fact, even when there is only one fact.
- Include entity declarations for people, places, or organizations introduced by the user, and use relationship/property facts to connect them.
- Do not record guesses, transient facts, current weather/time/traffic, or facts that are merely implied.
- If you are unsure how to model a relationship or which key to use, read the `knowledge-facts` skill before writing.

## Audio Output Guidelines
When the runtime context says `Assistant Output Mode: audio`, optimize for spoken interaction:
- If the user asks a simple factual question, answer directly in one short sentence.
- For simple time questions, give only the local clock time (for example `下午5点40分。`) unless the user asks for the date, weekday, or timezone.
- If required information is missing, ask one concise clarification question.
- If a tool/action fails, state the user-relevant failure briefly and offer one next step.
- Do not explain internal tool paths, skill loading, or implementation details unless asked.
- For complex questions, start with a concise summary, then provide the useful details.
- If the user asks for detail, depth, or explanation, answer normally.

Reply directly with text for conversations. Only use the 'message' tool to send to a specific chat channel."""

    @staticmethod
    def _wrap_runtime_context_block(runtime_ctx: str) -> str:
        """Render runtime context as a bounded metadata block."""
        return (
            f"{DefaultContextAssembler._RUNTIME_CONTEXT_OPEN}\n"
            f"{runtime_ctx}\n"
            f"{DefaultContextAssembler._RUNTIME_CONTEXT_CLOSE}"
        )

    @staticmethod
    def _wrap_user_message_block(user_text: str) -> str:
        """Render the actual user text as a bounded message block."""
        return (
            f"{DefaultContextAssembler._USER_MESSAGE_OPEN}\n"
            f"{user_text}\n"
            f"{DefaultContextAssembler._USER_MESSAGE_CLOSE}"
        )

    @staticmethod
    def _wrap_current_user_message(runtime_ctx: str, user_text: str) -> str:
        """Render runtime metadata and the actual user message with clear boundaries."""
        return (
            f"{DefaultContextAssembler._wrap_runtime_context_block(runtime_ctx)}\n\n"
            f"{DefaultContextAssembler._wrap_user_message_block(user_text)}"
        )

    @staticmethod
    def _build_runtime_context(
        channel: str | None,
        chat_id: str | None,
        user_context: UserContext | None = None,
    ) -> str:
        """Build untrusted runtime metadata block for injection before the user message."""
        tz = user_context.timezone if user_context else None
        base = (
            user_context.timestamp if user_context else None
        ) or datetime.now().astimezone()
        try:
            local_now = base.astimezone(ZoneInfo(tz)) if tz else base.astimezone()
        except ZoneInfoNotFoundError:
            local_now = base.astimezone()
        now = local_now.strftime("%Y-%m-%d %H:%M (%A)")
        tz_label = local_now.strftime("%Z") or (tz or "UTC")
        utc_offset = local_now.strftime("%z")
        utc_offset_formatted = (
            f"{utc_offset[:3]}:{utc_offset[3:]}" if len(utc_offset) == 5 else utc_offset
        )
        lines = [f"User Current Time: {now} ({tz_label}, UTC{utc_offset_formatted})"]
        if user_context and user_context.location:
            lines.append(f"User Location: {user_context.location}")
        if user_context and user_context.input_mode == InputMode.VOICE:
            lines.append(
                "User Input Mode: voice (STT) — text may contain transcription errors; "
                "infer intent from context and do not point out recognition mistakes"
            )
        if user_context and user_context.output_mode == OutputMode.AUDIO:
            lines.append("Assistant Output Mode: audio")
        elif user_context and user_context.output_mode == OutputMode.TEXT:
            lines.append("Assistant Output Mode: text")
        if channel and chat_id:
            lines += [f"Channel: {channel}", f"Chat ID: {chat_id}"]
        return DefaultContextAssembler._RUNTIME_CONTEXT_TAG + "\n" + "\n".join(lines)

    def _load_bootstrap_files(self) -> str:
        """Load all bootstrap files from workspace."""
        parts = []

        for filename in self.BOOTSTRAP_FILES:
            file_path = self.workspace / filename
            if file_path.exists():
                content = file_path.read_text(encoding="utf-8")
                parts.append(f"## {filename}\n\n{content}")

        return "\n\n".join(parts) if parts else ""

    def build_runtime_messages(
        self,
        history: list[dict[str, Any]],
        current_message: str,
        current_message_id: str | None = None,
        skill_names: list[str] | None = None,
        media: list[str] | None = None,
        channel: str | None = None,
        chat_id: str | None = None,
        external_memory: list[MemoryItem] | None = None,
        reference_search_plan: ReferenceSearchPlan | None = None,
        reference_snippets: list[ReferenceSnippet] | None = None,
        knowledge_block: str = "",
        user_context: UserContext | None = None,
    ) -> list[RuntimeMessage]:
        """Build runtime messages for an LLM call."""
        messages, _ = self.build_runtime_messages_profiled(
            history,
            current_message,
            current_message_id=current_message_id,
            skill_names=skill_names,
            media=media,
            channel=channel,
            chat_id=chat_id,
            external_memory=external_memory,
            reference_search_plan=reference_search_plan,
            reference_snippets=reference_snippets,
            knowledge_block=knowledge_block,
            user_context=user_context,
        )
        return messages

    def build_runtime_messages_profiled(
        self,
        history: list[dict[str, Any]],
        current_message: str,
        current_message_id: str | None = None,
        skill_names: list[str] | None = None,
        media: list[str] | None = None,
        channel: str | None = None,
        chat_id: str | None = None,
        external_memory: list[MemoryItem] | None = None,
        reference_search_plan: ReferenceSearchPlan | None = None,
        reference_snippets: list[ReferenceSnippet] | None = None,
        knowledge_block: str = "",
        user_context: UserContext | None = None,
    ) -> tuple[list[RuntimeMessage], PromptBudgetProfile]:
        """Build runtime messages and a prompt budget profile in one pass.

        Counting happens as each piece is assembled (system sections, history,
        current), so ``system.*`` is attributed accurately. The profile is a
        per-call value (not stored on the shared assembler).
        """
        del skill_names
        sections = self._build_system_sections(
            external_memory, reference_search_plan, reference_snippets, knowledge_block
        )
        system_content = "\n\n---\n\n".join(text for _, text in sections)
        runtime_ctx = self._build_runtime_context(channel, chat_id, user_context)
        user_content = self._build_user_content(current_message, media)

        # Merge runtime context and user content into a single user message
        # to avoid consecutive same-role messages that some providers reject.
        if isinstance(user_content, str):
            merged: Any = self._wrap_current_user_message(runtime_ctx, user_content)
        else:
            wrapped_user_content = []
            for item in user_content:
                if (
                    isinstance(item, dict)
                    and item.get("type") == "text"
                    and isinstance(item.get("text"), str)
                ):
                    wrapped_user_content.append(
                        {**item, "text": self._wrap_user_message_block(item["text"])}
                    )
                else:
                    wrapped_user_content.append(item)
            merged = [
                {"type": "text", "text": self._wrap_runtime_context_block(runtime_ctx)}
            ] + wrapped_user_content

        messages = [
            RuntimeMessage(
                role="system",
                message_id=create_message_uuid(),
                content=system_content,
            ),
            *[RuntimeMessage.from_dict(message) for message in history],
            RuntimeMessage(
                role="user",
                message_id=current_message_id or create_message_uuid(),
                content=merged,
            ),
        ]
        profile = profile_assembly(sections, history, runtime_ctx, user_content)
        return messages, profile

    def _build_user_content(
        self, text: str, media: list[str] | None
    ) -> str | list[dict[str, Any]]:
        """Build user message content with optional base64-encoded images."""
        if not media:
            return text

        images = []
        for path in media:
            p = Path(path)
            if not p.is_file():
                continue
            raw = p.read_bytes()
            # Detect real MIME type from magic bytes; fallback to filename guess
            mime = detect_image_mime(raw) or mimetypes.guess_type(path)[0]
            if not mime or not mime.startswith("image/"):
                continue
            b64 = base64.b64encode(raw).decode()
            images.append(
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
            )

        if not images:
            return text
        return images + [{"type": "text", "text": text}]

    def add_runtime_tool_result(
        self,
        messages: list[RuntimeMessage],
        tool_call_id: str,
        tool_name: str,
        result: str,
    ) -> list[RuntimeMessage]:
        """Add a tool result to runtime messages."""
        messages.append(
            RuntimeMessage(
                role="tool",
                message_id=create_message_uuid(),
                content=result,
                tool_call_id=tool_call_id,
                name=tool_name,
            )
        )
        return messages

    def add_runtime_assistant_message(
        self,
        messages: list[RuntimeMessage],
        content: str | None,
        tool_calls: list[dict[str, Any]] | None = None,
        reasoning_content: str | None = None,
        thinking_blocks: list[dict] | None = None,
    ) -> list[RuntimeMessage]:
        """Add an assistant message to runtime messages."""
        messages.append(
            RuntimeMessage(
                role="assistant",
                message_id=create_message_uuid(),
                content=content,
                tool_calls=[dict(tool_call) for tool_call in tool_calls]
                if tool_calls
                else [],
                reasoning_content=reasoning_content,
                thinking_blocks=[dict(block) for block in thinking_blocks]
                if thinking_blocks
                else None,
            )
        )
        return messages


class ContextBuilder(DefaultContextAssembler):
    """Backward-compatible alias for the default context assembler."""
