"""AgentLoop: the core cognitive engine.

This is the pure reasoning/orchestration layer. It knows how to:
1. Build context with history, memory, skills
2. Call the LLM
3. Execute tool calls in a ReAct loop
4. Return the final response

All concurrency control, task tracking, bus consumption, and command dispatch
live in ``AgentRunner`` (the outer gateway).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from loguru import logger

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.context_vars import ctx_msg_sent_in_turn
from nanobot.agent.memory import FileMemoryBackend
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.agent.memory_planner import DefaultMemoryQueryPlanner
from nanobot.agent.query_preflight import QueryPreflightPipeline
from nanobot.agent.subagent import SubagentManager
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.bus.events import InboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.core.contracts import (
    ContextAssembler,
    LLMOptions,
    MemoryBackend,
    MemoryQuery,
    MemoryQueryPlanner,
    SessionStore,
    TranscriptStore,
)
from nanobot.core.runtime_events import RuntimeEvent, RuntimeEventNormalizer
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.providers.base import LLMProvider
from nanobot.session.jsonl_session_store import JsonlSessionStore
from nanobot.session.jsonl_transcript_store import JsonlTranscriptStore
from nanobot.utils.formatting import format_tool_hint, strip_think

if TYPE_CHECKING:
    from nanobot.agent.tools.mcp import McpManager
    from nanobot.config.schema import ChannelsConfig


class AgentLoop:
    """
    The cognitive engine — a pure reasoning loop.

    It:
    1. Builds context with history, memory, skills
    2. Calls the LLM
    3. Executes tool calls
    4. Returns responses

    For concurrency, task tracking, and bus consumption, use ``AgentRunner``.
    """

    _TOOL_RESULT_MAX_CHARS = 500

    def __init__(
        self,
        bus: MessageBus,
        provider: LLMProvider,
        workspace: Path,
        llm_options: LLMOptions | None = None,
        max_iterations: int = 40,
        memory_window: int = 100,
        session_store: SessionStore | None = None,
        memory_backend: MemoryBackend | None = None,
        memory_query: MemoryQuery | None = None,
        memory_query_planner: MemoryQueryPlanner | None = None,
        context_assembler: ContextAssembler | None = None,
        transcript_store: TranscriptStore | None = None,
        query_preflight_pipeline: QueryPreflightPipeline | None = None,
        mcp_manager: "McpManager | None" = None,
        channels_config: ChannelsConfig | None = None,
        tools: ToolRegistry | None = None,
        subagents: SubagentManager | None = None,
    ):
        self.bus = bus
        self.channels_config = channels_config
        self.provider = provider
        self.workspace = workspace
        self.llm_options = llm_options or LLMOptions()
        if not self.llm_options.model:
            self.llm_options.model = provider.get_default_model()
        self.max_iterations = max_iterations
        self.memory_window = memory_window

        self.memory_backend = memory_backend or FileMemoryBackend(workspace)
        self.memory_query_planner = memory_query_planner or DefaultMemoryQueryPlanner(memory_query)
        self.context_assembler = context_assembler or DefaultContextAssembler(workspace)
        self.session_store = session_store or JsonlSessionStore(workspace)
        self.transcript_store = transcript_store or JsonlTranscriptStore(workspace)
        self.memory_query = memory_query or getattr(
            self.memory_query_planner, "default_query", MemoryQuery()
        )
        self.query_preflight_pipeline = query_preflight_pipeline or QueryPreflightPipeline(
            session_store=self.session_store,
            memory_query_planner=self.memory_query_planner,
            memory_backend=self.memory_backend,
            context_assembler=self.context_assembler,
            memory_window=self.memory_window,
        )
        self.tools = tools or ToolRegistry()
        self.subagents = subagents or SubagentManager(
            provider=provider,
            workspace=workspace,
            bus=bus,
            llm_options=self.llm_options,
        )

        self.mcp_manager = mcp_manager

        self.memory_coordinator = MemoryCoordinator(
            session_store=self.session_store,
            memory_backend=self.memory_backend,
            provider=self.provider,
            model=self.llm_options.model,
            memory_window=self.memory_window,
        )

    async def _run_agent_loop(
        self,
        initial_messages: list[RuntimeMessage],
        on_progress: Callable[..., Awaitable[None]] | None = None,
    ) -> tuple[str | None, list[str], list[RuntimeMessage]]:
        """Run the agent iteration loop. Returns (final_content, tools_used, messages)."""
        messages = initial_messages
        iteration = 0
        final_content = None
        tools_used: list[str] = []

        while iteration < self.max_iterations:
            iteration += 1

            provider_messages = MessageNormalizer.to_provider_messages(messages)

            response = await self.provider.chat_with_retry(
                messages=provider_messages,
                tools=self.tools.get_definitions(),
                model=self.llm_options.model,
                temperature=self.llm_options.temperature,
                max_tokens=self.llm_options.max_tokens,
                reasoning_effort=self.llm_options.reasoning_effort,
            )

            if response.has_tool_calls:
                if on_progress:
                    thoughts = [
                        strip_think(response.content),
                        response.reasoning_content,
                        *(
                            f"Thinking [{b.get('signature', '...')}]:\n{b.get('thought', '...')}"
                            for b in (response.thinking_blocks or [])
                            if isinstance(b, dict) and "signature" in b
                        ),
                    ]
                    combined_thoughts = "\n\n".join(filter(None, thoughts))
                    if combined_thoughts:
                        await on_progress(combined_thoughts)
                    await on_progress(format_tool_hint(response.tool_calls), tool_hint=True)

                tool_call_dicts = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                        },
                    }
                    for tc in response.tool_calls
                ]
                messages = self.context_assembler.add_runtime_assistant_message(
                    messages,
                    response.content,
                    tool_call_dicts,
                    reasoning_content=response.reasoning_content,
                    thinking_blocks=response.thinking_blocks,
                )

                for tool_call in response.tool_calls:
                    tools_used.append(tool_call.name)
                    args_str = json.dumps(tool_call.arguments, ensure_ascii=False)
                    logger.info("Tool call: {}({})", tool_call.name, args_str[:200])
                    result = await self.tools.execute(tool_call.name, tool_call.arguments)
                    messages = self.context_assembler.add_runtime_tool_result(
                        messages, tool_call.id, tool_call.name, result
                    )
            else:
                clean = strip_think(response.content)
                # Don't persist error responses to session history — they can
                # poison the context and cause permanent 400 loops (#1303).
                if response.finish_reason == "error":
                    logger.error("LLM returned error: {}", (clean or "")[:200])
                    final_content = clean or "Sorry, I encountered an error calling the AI model."
                    break
                messages = self.context_assembler.add_runtime_assistant_message(
                    messages,
                    clean,
                    reasoning_content=response.reasoning_content,
                    thinking_blocks=response.thinking_blocks,
                )
                final_content = clean
                break

        if final_content is None and iteration >= self.max_iterations:
            logger.warning("Max iterations ({}) reached", self.max_iterations)
            final_content = (
                f"I reached the maximum number of tool call iterations ({self.max_iterations}) "
                "without completing the task. You can try breaking the task into smaller steps."
            )

        return final_content, tools_used, messages

    # ------------------------------------------------------------------
    # Session management
    # ------------------------------------------------------------------

    async def reset_session(self, session_key: str) -> bool:
        """Consolidate (archive) and clear all session history."""
        return await self.memory_coordinator.reset_and_archive(session_key)

    async def close_mcp(self) -> None:
        """Close MCP connections."""
        if self.mcp_manager:
            try:
                await self.mcp_manager.close()
            except (RuntimeError, BaseExceptionGroup):
                pass  # MCP SDK cancel scope cleanup is noisy but harmless

    # ------------------------------------------------------------------
    # Core message processing
    # ------------------------------------------------------------------

    @staticmethod
    def _build_raw_user_transcript_entry(msg: InboundMessage) -> dict[str, Any]:
        """Build an exact transcript entry for the accepted inbound user message."""
        entry_content: str | list[dict[str, Any]] = msg.content
        if msg.media:
            content_blocks: list[dict[str, Any]] = []
            if msg.content:
                content_blocks.append({"type": "text", "text": msg.content})
            content_blocks.extend(
                {"type": "image_url", "image_url": {"url": item}}
                for item in msg.media
            )
            entry_content = content_blocks

        return {
            "role": "user",
            "content": entry_content,
            "timestamp": msg.timestamp.isoformat(),
        }

    def _append_transcript_entries(
        self,
        *,
        session_key: str,
        entries: list[dict[str, Any]],
    ) -> None:
        """Append exact transcript entries when present."""
        if entries:
            self.transcript_store.append_entries(session_key, entries)

    def _append_turn_transcript(
        self,
        *,
        session_key: str,
        all_messages: list[RuntimeMessage],
        history_count: int,
        include_current_user: bool,
    ) -> None:
        """Append exact turn messages to transcript from runtime output."""
        turn_messages = MessageNormalizer.to_message_dicts(all_messages)
        skip = 1 + history_count + (0 if include_current_user else 1)
        self._append_transcript_entries(
            session_key=session_key,
            entries=[dict(entry) for entry in turn_messages[skip:]],
        )

    async def _process_message(
        self,
        msg: InboundMessage,
        session_key: str | None = None,
        on_progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> RuntimeEvent | None:
        """Process a single inbound message and return the response."""
        is_system = msg.channel == "system"

        if is_system:
            channel, chat_id = (
                msg.chat_id.split(":", 1) if ":" in msg.chat_id else ("cli", msg.chat_id)
            )
            logger.info("Processing system message from {}", msg.sender_id)
        else:
            channel, chat_id = msg.channel, msg.chat_id
            preview = msg.content[:80] + "..." if len(msg.content) > 80 else msg.content
            logger.info("Processing message from {}:{}: {}", channel, msg.sender_id, preview)

        # Resolve session key for non-system overrides
        if not is_system and session_key:
            key = session_key
        else:
            key = f"{channel}:{chat_id}"

        if not is_system:
            self._append_transcript_entries(
                session_key=key,
                entries=[self._build_raw_user_transcript_entry(msg)],
            )

        session = self.session_store.get_or_create(key)
        session_key_value = self.session_store.get_key(session)

        # Triggers fire & forget background memory archival if needed
        if not is_system:
            self.memory_coordinator.maybe_trigger(session)

        # Reset per-turn tracking via ContextVar (stateless tools read this)
        if not is_system:
            ctx_msg_sent_in_turn.set(False)

        prepared_turn = self.query_preflight_pipeline.prepare(
            session=session,
            session_key=session_key_value,
            channel=channel,
            chat_id=chat_id,
            message=msg,
        )

        async def _bus_progress(content: str, *, tool_hint: bool = False) -> None:
            if is_system:
                return  # System messages operate silently

            meta = dict(msg.metadata or {})
            meta["_tool_hint"] = tool_hint
            await self.bus.publish_outbound(
                RuntimeEventNormalizer.to_outbound_message(
                    RuntimeEvent(
                        event_type="progress",
                        channel=channel,
                        chat_id=chat_id,
                        content=content,
                        metadata=meta,
                    )
                )
            )

        final_content, _, all_msgs = await self._run_agent_loop(
            prepared_turn.runtime_messages,
            on_progress=on_progress or _bus_progress,
        )

        if final_content is None and not is_system:
            final_content = "I've completed processing but have no response to give."

        self._append_turn_transcript(
            session_key=session_key_value,
            all_messages=all_msgs,
            history_count=len(prepared_turn.history),
            include_current_user=is_system,
        )
        self._save_turn(
            session,
            MessageNormalizer.to_message_dicts(all_msgs),
            1 + len(prepared_turn.history),
        )
        self.session_store.save(session)

        if is_system:
            return RuntimeEvent(
                event_type="assistant.final",
                channel=channel,
                chat_id=chat_id,
                content=final_content or "Background task completed.",
            )

        if ctx_msg_sent_in_turn.get():
            return None

        preview = final_content[:120] + "..." if len(final_content) > 120 else final_content
        logger.info("Response to {}:{}: {}", channel, msg.sender_id, preview)
        return RuntimeEvent(
            event_type="assistant.final",
            channel=channel,
            chat_id=chat_id,
            content=final_content,
            metadata=msg.metadata or {},
        )

    def _save_turn(self, session: Any, messages: list[dict], skip: int) -> None:
        """Delegate turn persistence to the configured session store."""
        self.session_store.persist_turn_messages(
            session,
            messages,
            skip=skip,
            runtime_context_tag=DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
            tool_result_max_chars=self._TOOL_RESULT_MAX_CHARS,
        )

    async def _process_direct_for_tests(
        self,
        content: str,
        session_key: str = "cli:direct",
        channel: str = "cli",
        chat_id: str = "direct",
        on_progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> str:
        """Test-only helper that bypasses runner dispatch and session locking.

        External callers should use ``AgentRunner.process_direct()`` instead so
        command routing, session locking, and routing context are applied.
        """
        msg = InboundMessage(channel=channel, sender_id="user", chat_id=chat_id, content=content)
        response = await self._process_message(
            msg, session_key=session_key, on_progress=on_progress
        )
        return response.content if response else ""
