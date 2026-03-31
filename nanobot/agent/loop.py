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
from nanobot.agent.memory import FileMemoryBackend
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.agent.memory_planner import DefaultMemoryQueryPlanner
from nanobot.agent.subagent import SubagentManager
from nanobot.agent.tools.message import MessageTool
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.bus.events import InboundMessage, OutboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.core.contracts import (
    ContextAssembler,
    LLMOptions,
    MemoryBackend,
    MemoryQuery,
    MemoryQueryPlanner,
    SessionStore,
)
from nanobot.providers.base import LLMProvider
from nanobot.session.manager import JsonlSessionStore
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
        self.memory_query = memory_query or getattr(
            self.memory_query_planner, "default_query", MemoryQuery()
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

    def _set_tool_context(self, channel: str, chat_id: str, message_id: str | None = None) -> None:
        """Update context for all tools that need routing info."""
        for name in ("message", "spawn", "cron"):
            if tool := self.tools.get(name):
                if hasattr(tool, "set_context"):
                    tool.set_context(channel, chat_id, *([message_id] if name == "message" else []))

    def _plan_memory_query(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, Any]],
    ) -> MemoryQuery:
        """Plan retrieval policy for the current turn."""
        return self.memory_query_planner.plan(
            session_key=session_key,
            user_text=user_text,
            l1_history=l1_history,
        )

    async def _run_agent_loop(
        self,
        initial_messages: list[dict],
        on_progress: Callable[..., Awaitable[None]] | None = None,
    ) -> tuple[str | None, list[str], list[dict]]:
        """Run the agent iteration loop. Returns (final_content, tools_used, messages)."""
        messages = initial_messages
        iteration = 0
        final_content = None
        tools_used: list[str] = []

        while iteration < self.max_iterations:
            iteration += 1

            response = await self.provider.chat_with_retry(
                messages=messages,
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
                messages = self.context_assembler.add_assistant_message(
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
                    messages = self.context_assembler.add_tool_result(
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
                messages = self.context_assembler.add_assistant_message(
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
        if self._mcp_stack:
            try:
                await self._mcp_stack.aclose()
            except (RuntimeError, BaseExceptionGroup):
                pass  # MCP SDK cancel scope cleanup is noisy but harmless
            self._mcp_stack = None

    # ------------------------------------------------------------------
    # Core message processing
    # ------------------------------------------------------------------

    async def _process_message(
        self,
        msg: InboundMessage,
        session_key: str | None = None,
        on_progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> OutboundMessage | None:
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

        session = self.session_store.get_or_create(key)
        session_key_value = self.session_store.get_key(session)

        # Triggers fire & forget background memory archival if needed
        if not is_system:
            self.memory_coordinator.maybe_trigger(session)

        self._set_tool_context(channel, chat_id, msg.metadata.get("message_id"))

        if not is_system:
            if message_tool := self.tools.get("message"):
                if isinstance(message_tool, MessageTool):
                    message_tool.start_turn()

        history = self.session_store.get_history(session, max_messages=self.memory_window)
        memory_query = self._plan_memory_query(
            session_key=session_key_value,
            user_text=msg.content,
            l1_history=history,
        )
        external_memory = self.memory_backend.get_context_memory(
            session_key=session_key_value,
            user_text=msg.content,
            l1_history=history,
            query=memory_query,
        )

        initial_messages = self.context_assembler.build_messages(
            history=history,
            current_message=msg.content,
            media=msg.media if msg.media else None,
            channel=channel,
            chat_id=chat_id,
            external_memory=external_memory,
        )

        async def _bus_progress(content: str, *, tool_hint: bool = False) -> None:
            if is_system:
                return  # System messages operate silently

            meta = dict(msg.metadata or {})
            meta["_progress"] = True
            meta["_tool_hint"] = tool_hint
            await self.bus.publish_outbound(
                OutboundMessage(
                    channel=channel,
                    chat_id=chat_id,
                    content=content,
                    metadata=meta,
                )
            )

        final_content, _, all_msgs = await self._run_agent_loop(
            initial_messages,
            on_progress=on_progress or _bus_progress,
        )

        if final_content is None and not is_system:
            final_content = "I've completed processing but have no response to give."

        self._save_turn(session, all_msgs, 1 + len(history))
        self.session_store.save(session)

        if is_system:
            return OutboundMessage(
                channel=channel,
                chat_id=chat_id,
                content=final_content or "Background task completed.",
            )

        if (mt := self.tools.get("message")) and isinstance(mt, MessageTool) and mt._sent_in_turn:
            return None

        preview = final_content[:120] + "..." if len(final_content) > 120 else final_content
        logger.info("Response to {}:{}: {}", channel, msg.sender_id, preview)
        return OutboundMessage(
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

    async def process_direct(
        self,
        content: str,
        session_key: str = "cli:direct",
        channel: str = "cli",
        chat_id: str = "direct",
        on_progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> str:
        """Process a message directly, bypassing bus and command dispatch.

        This is a convenience entry-point for tests and simple integrations.
        For full dispatch with session locking and command routing, use
        ``AgentRunner.process_direct()`` instead.
        """
        msg = InboundMessage(channel=channel, sender_id="user", chat_id=chat_id, content=content)
        response = await self._process_message(
            msg, session_key=session_key, on_progress=on_progress
        )
        return response.content if response else ""
