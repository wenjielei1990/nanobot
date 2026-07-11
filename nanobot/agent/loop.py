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
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from loguru import logger

from nanobot.agent.context_vars import ctx_msg_sent_in_turn
from nanobot.agent.direct_local import render_direct_local_answer
from nanobot.agent.query_preflight import QueryPreflightPipeline
from nanobot.agent.runtime_router import PATH_DIRECT_LOCAL
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.core.contracts import (
    ContextAssembler,
    LLMOptions,
)
from nanobot.core.prompt_budget import PromptBudgetProfile, profile_provider_call
from nanobot.core.runtime_events import RuntimeEvent
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.providers.base import LLMProvider
from nanobot.utils.formatting import format_tool_hint, strip_think

if TYPE_CHECKING:
    from nanobot.agent.runtime_router import RouteDecision, RuntimeRouter
    from nanobot.core.trace_collector import TraceCollector


@dataclass(frozen=True)
class AgentLoopResult:
    """Result of one reasoning loop with provider state and turn output separated."""

    final_content: str | None
    tools_used: list[str]
    runtime_messages: list[RuntimeMessage]
    turn_messages: list[RuntimeMessage]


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

    def __init__(
        self,
        provider: LLMProvider,
        llm_options: LLMOptions,
        context_assembler: ContextAssembler,
        query_preflight_pipeline: QueryPreflightPipeline,
        tools: ToolRegistry,
        turn_persistence_pipeline: TurnPersistencePipeline,
        *,
        max_iterations: int = 40,
        runtime_router: "RuntimeRouter | None" = None,
    ):
        """Initialize the cognitive loop with fully-constructed runtime dependencies.

        ``AgentLoop`` intentionally does not assemble defaults on its own.
        The caller is expected to inject the provider, context/preflight
        subsystems, persistence pipeline, and tool registry that define one
        concrete runtime stack.
        """
        self.provider = provider
        self.llm_options = llm_options

        self.max_iterations = max_iterations

        self.query_preflight_pipeline = query_preflight_pipeline
        self.turn_persistence_pipeline = turn_persistence_pipeline

        self.context_assembler = context_assembler
        self.tools = tools
        self.runtime_router = runtime_router

    async def _run_agent_loop(
        self,
        initial_messages: list[RuntimeMessage],
        on_progress: Callable[..., Awaitable[None]] | None = None,
        trace_collector: "TraceCollector | None" = None,
        base_profile: PromptBudgetProfile | None = None,
    ) -> AgentLoopResult:
        """Run the internal ReAct loop until completion or iteration cap.

        ``runtime_messages`` retains the full provider conversation, including
        system and projected history. ``turn_messages`` contains only messages
        produced during this invocation and is the persistence boundary for the
        completed turn.
        """
        messages = initial_messages
        turn_messages: list[RuntimeMessage] = []
        iteration = 0
        final_content = None
        tools_used: list[str] = []
        tool_definitions = self.tools.get_definitions()
        initial_message_count = len(initial_messages)

        while iteration < self.max_iterations:
            iteration += 1

            response, provider_latency_ms = await self._call_provider(
                messages, tool_definitions
            )
            if trace_collector is not None:
                # Only the tool steps appended this turn are new for the trace;
                # the assembled prefix is already stored once in preflight.
                new_messages = MessageNormalizer.to_message_dicts(
                    messages[initial_message_count:]
                )
                prompt_budget = None
                if base_profile is not None:
                    prompt_budget = profile_provider_call(
                        base_profile,
                        tool_definitions,
                        extra_messages=new_messages,
                    )
                    usage = dict(getattr(response, "usage", None) or {})
                    usage.update(dict(getattr(response, "usage_normalized", None) or {}))
                    prompt_budget.reconcile_with_provider_usage(
                        prompt_tokens=usage.get("prompt_tokens")
                        or usage.get("input_tokens"),
                        completion_tokens=usage.get("completion_tokens")
                        or usage.get("output_tokens"),
                        total_tokens=usage.get("total_tokens"),
                    )
                self._record_provider_trace(
                    trace_collector,
                    iteration,
                    tool_definitions,
                    response,
                    provider_latency_ms,
                    new_messages,
                    prompt_budget,
                )

            if response.has_tool_calls:
                if on_progress:
                    await self._emit_thinking_progress(response, on_progress)

                messages = self._append_assistant_tool_calls(
                    messages, response, turn_messages=turn_messages
                )
                messages = await self._execute_tool_calls(
                    response.tool_calls,
                    messages,
                    turn_messages,
                    tools_used,
                    iteration,
                    trace_collector,
                )
            else:
                clean = strip_think(response.content)
                if response.finish_reason == "error":
                    logger.error("LLM returned error: {}", (clean or "")[:200])
                    final_content = (
                        clean or "Sorry, I encountered an error calling the AI model."
                    )
                    self._append_final_assistant_message(
                        messages,
                        turn_messages,
                        final_content,
                        reasoning_content=response.reasoning_content,
                        thinking_blocks=response.thinking_blocks,
                    )
                    break
                self._append_final_assistant_message(
                    messages,
                    turn_messages,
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
            self._append_final_assistant_message(
                messages, turn_messages, final_content
            )

        return AgentLoopResult(
            final_content=final_content,
            tools_used=tools_used,
            runtime_messages=messages,
            turn_messages=turn_messages,
        )

    async def _call_provider(
        self,
        messages: list[RuntimeMessage],
        tool_definitions: list[dict[str, object]],
    ) -> tuple[Any, float]:
        """Call the LLM provider and return (response, latency_ms)."""
        provider_messages = MessageNormalizer.to_provider_messages(messages)
        started = time.perf_counter()
        response = await self.provider.chat_with_retry(
            messages=provider_messages,
            tools=tool_definitions,
            model=self.llm_options.model,
            temperature=self.llm_options.temperature,
            max_tokens=self.llm_options.max_tokens,
            reasoning_effort=self.llm_options.reasoning_effort,
        )
        return response, (time.perf_counter() - started) * 1000

    def _record_provider_trace(
        self,
        trace_collector: "TraceCollector",
        iteration: int,
        tool_definitions: list[dict[str, object]],
        response: Any,
        latency_ms: float,
        new_messages: list[dict[str, Any]],
        prompt_budget: PromptBudgetProfile | None = None,
    ) -> None:
        trace_collector.record_provider_call(
            iteration=iteration,
            provider_name=self.provider.__class__.__name__,
            model=self.llm_options.model,
            max_tokens=self.llm_options.max_tokens,
            temperature=self.llm_options.temperature,
            reasoning_effort=self.llm_options.reasoning_effort,
            tool_count=len(tool_definitions),
            response=response,
            latency_ms=latency_ms,
            new_messages=new_messages,
            prompt_budget=prompt_budget.as_trace_dict() if prompt_budget else None,
        )

    @staticmethod
    async def _emit_thinking_progress(
        response: Any,
        on_progress: Callable[..., Awaitable[None]],
    ) -> None:
        """Send intermediate thinking/reasoning content to the progress callback."""
        thoughts = [
            strip_think(response.content),
            response.reasoning_content,
            *(
                f"Thinking [{b.get('signature', '...')}]:\n{b.get('thought', '...')}"
                for b in (response.thinking_blocks or [])
                if isinstance(b, dict) and "signature" in b
            ),
        ]
        combined = "\n\n".join(filter(None, thoughts))
        if combined:
            await on_progress(combined)
        await on_progress(format_tool_hint(response.tool_calls), tool_hint=True)

    def _append_assistant_tool_calls(
        self,
        messages: list[RuntimeMessage],
        response: Any,
        *,
        turn_messages: list[RuntimeMessage],
    ) -> list[RuntimeMessage]:
        """Append the assistant message with tool calls to the runtime transcript."""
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
        appended_from = len(messages)
        self.context_assembler.add_runtime_assistant_message(
            messages,
            response.content,
            tool_call_dicts,
            reasoning_content=response.reasoning_content,
            thinking_blocks=response.thinking_blocks,
        )
        turn_messages.extend(messages[appended_from:])
        return messages

    def _append_final_assistant_message(
        self,
        messages: list[RuntimeMessage],
        turn_messages: list[RuntimeMessage],
        content: str | None,
        *,
        reasoning_content: str | None = None,
        thinking_blocks: list[dict[str, Any]] | None = None,
    ) -> None:
        """Append one final assistant message to provider and turn transcripts."""
        appended_from = len(messages)
        self.context_assembler.add_runtime_assistant_message(
            messages,
            content,
            reasoning_content=reasoning_content,
            thinking_blocks=thinking_blocks,
        )
        turn_messages.extend(messages[appended_from:])

    async def _execute_tool_calls(
        self,
        tool_calls: list[Any],
        messages: list[RuntimeMessage],
        turn_messages: list[RuntimeMessage],
        tools_used: list[str],
        iteration: int,
        trace_collector: "TraceCollector | None",
    ) -> list[RuntimeMessage]:
        """Execute each tool call sequentially and append results to messages."""
        for tool_call in tool_calls:
            tools_used.append(tool_call.name)
            args_str = json.dumps(tool_call.arguments, ensure_ascii=False)
            logger.info("Tool call: {}({})", tool_call.name, args_str[:200])
            started = time.perf_counter()
            try:
                result = await self.tools.execute(tool_call.name, tool_call.arguments)
            except Exception as exc:
                if trace_collector is not None:
                    trace_collector.record_tool_step(
                        iteration=iteration,
                        tool_call=tool_call,
                        duration_ms=(time.perf_counter() - started) * 1000,
                        error=str(exc),
                    )
                raise
            if trace_collector is not None:
                trace_collector.record_tool_step(
                    iteration=iteration,
                    tool_call=tool_call,
                    duration_ms=(time.perf_counter() - started) * 1000,
                    result=result,
                )
            appended_from = len(messages)
            messages = self.context_assembler.add_runtime_tool_result(
                messages, tool_call.id, tool_call.name, result
            )
            turn_messages.extend(messages[appended_from:])
        return messages

    # ------------------------------------------------------------------
    # Core message processing
    # ------------------------------------------------------------------
    @staticmethod
    def _request_log_context(request: RuntimeRequest) -> str:
        """Build a compact request-context string for turn logs."""
        parts = [
            f"session={request.session_key}",
            f"message_id={request.message_id}",
        ]
        if request.turn_id:
            parts.append(f"turn_id={request.turn_id}")
        if request.trace_id:
            parts.append(f"trace_id={request.trace_id}")
        if request.debug_mode is not None:
            parts.append(f"debug_mode={request.debug_mode}")
        if request.media:
            parts.append(f"media={len(request.media)}")
        return ", ".join(parts)

    async def _process_message(
        self,
        request: RuntimeRequest,
        session: Any,
        on_progress: Callable[[str], Awaitable[None]] | None = None,
        trace_collector: "TraceCollector | None" = None,
    ) -> RuntimeEvent | None:
        """Process one runtime request from preflight through persistence.

        This is the main entry point for the cognitive engine. It is responsible
        for:
        1. consuming the already-loaded active session,
        2. running the query preflight pipeline,
        3. executing the LLM/tool loop, and
        4. delegating post-turn persistence to ``TurnPersistencePipeline``.

        The return value is an internal ``RuntimeEvent`` for the outer runner to
        publish, or ``None`` when a tool has already emitted the user-visible
        response for this turn and only an explicit completion signal is needed.
        """
        is_system = request.is_system
        channel, chat_id = request.channel, request.chat_id

        if is_system:
            logger.info(
                "Processing system message from {} [{}]",
                request.sender_id,
                self._request_log_context(request),
            )
        else:
            preview = (
                request.content[:80] + "..."
                if len(request.content) > 80
                else request.content
            )
            logger.info(
                "Processing message from {}:{} [{}]: {}",
                channel,
                request.sender_id,
                self._request_log_context(request),
                preview,
            )

        session_key_value = session.key

        # Reset per-turn tracking via ContextVar (stateless tools read this)
        if not is_system:
            ctx_msg_sent_in_turn.set(False)

        # Stage 0: deterministic runtime router (dual-thinking V1).
        # In ``enabled`` mode an eligible DIRECT_LOCAL turn is answered here,
        # skipping preflight/provider/tools. In ``shadow`` mode (or when not
        # eligible) the decision is only recorded and execution continues.
        if not is_system and self.runtime_router is not None:
            routing_decision = self.runtime_router.decide_stage0(request)
            if routing_decision is not None:
                direct_event = self._try_direct_local(
                    routing_decision, request, session, trace_collector
                )
                if direct_event is not None:
                    return direct_event
                if trace_collector is not None:
                    trace_collector.record_routing(routing_decision, executed=False)

        prepared_turn = self.query_preflight_pipeline.prepare(
            request=request,
            trace_collector=trace_collector,
        )

        loop_result = await self._run_agent_loop(
            prepared_turn.runtime_messages,
            on_progress=on_progress,
            trace_collector=trace_collector,
            base_profile=prepared_turn.prompt_budget,
        )
        final_content = loop_result.final_content

        if final_content is None and not is_system:
            final_content = "I've completed processing but have no response to give."

        ingest_stats = self.turn_persistence_pipeline.persist_completed_turn(
            session_key=session_key_value,
            request=request,
            turn_messages=loop_result.turn_messages,
            is_system=is_system,
            transcribed_text=prepared_turn.transcription,
        )
        if ingest_stats is not None and trace_collector is not None:
            trace_collector.record_memory_ingest(ingest_stats)

        if is_system:
            return RuntimeEvent(
                event_type="assistant.final",
                channel=channel,
                chat_id=chat_id,
                content=final_content or "Background task completed.",
            )

        if ctx_msg_sent_in_turn.get():
            logger.info(
                "Response already emitted in-turn for {}:{} [{}]",
                channel,
                request.sender_id,
                self._request_log_context(request),
            )
            return None

        preview = (
            final_content[:120] + "..." if len(final_content) > 120 else final_content
        )
        logger.info(
            "Response to {}:{} [{}]: {}",
            channel,
            request.sender_id,
            self._request_log_context(request),
            preview,
        )
        return RuntimeEvent(
            event_type="assistant.final",
            channel=channel,
            chat_id=chat_id,
            content=final_content,
            turn_id=request.turn_id,
            trace_id=request.trace_id,
            seq=request.seq,
            transcription=prepared_turn.transcription,
        )

    def _try_direct_local(
        self,
        decision: "RouteDecision",
        request: RuntimeRequest,
        session: Any,
        trace_collector: "TraceCollector | None",
    ) -> RuntimeEvent | None:
        """Answer an eligible DIRECT_LOCAL turn without the full agent loop.

        Returns the final ``assistant.final`` event when the turn was executed
        on the fast path, or ``None`` to fall through to the normal slow path
        (shadow mode, non-direct route, or unrenderable answer such as a missing
        timezone). On execution it persists the turn so the next turn's history
        and transcript-backed recovery stay consistent (design §9).
        """
        if decision.shadow or decision.path != PATH_DIRECT_LOCAL:
            return None

        answer = render_direct_local_answer(decision, request)
        if answer is None:
            return None

        self._persist_direct_local_turn(request, session, answer, trace_collector)
        if trace_collector is not None:
            trace_collector.record_routing(decision, executed=True)

        logger.info(
            "DIRECT_LOCAL answer for {}:{} [{}]: {}",
            request.channel,
            request.sender_id,
            self._request_log_context(request),
            answer,
        )
        return RuntimeEvent(
            event_type="assistant.final",
            channel=request.channel,
            chat_id=request.chat_id,
            content=answer,
            turn_id=request.turn_id,
            trace_id=request.trace_id,
            seq=request.seq,
        )

    def _persist_direct_local_turn(
        self,
        request: RuntimeRequest,
        session: Any,
        answer: str,
        trace_collector: "TraceCollector | None",
    ) -> None:
        """Persist a DIRECT_LOCAL user/assistant exchange via the shared pipeline.

        Supplies only the generated assistant output. The persistence pipeline
        combines it with the raw request to form the completed source turn.
        """
        now = datetime.now(timezone.utc).isoformat()
        turn_messages = [
            RuntimeMessage(role="assistant", content=answer, timestamp=now)
        ]
        ingest_stats = self.turn_persistence_pipeline.persist_completed_turn(
            session_key=session.key,
            request=request,
            turn_messages=turn_messages,
            is_system=False,
        )
        if ingest_stats is not None and trace_collector is not None:
            trace_collector.record_memory_ingest(ingest_stats)
