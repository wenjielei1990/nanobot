"""CLI commands for nanobot."""

import asyncio
import os
import select
import signal
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Expose repo root so skills can reference bundled scripts via $NANOBOT_ROOT
os.environ.setdefault("NANOBOT_ROOT", str(Path(__file__).parent.parent.parent))

# Force UTF-8 encoding for Windows console
if sys.platform == "win32":
    if sys.stdout.encoding != "utf-8":
        os.environ["PYTHONIOENCODING"] = "utf-8"
        # Re-open stdout/stderr with UTF-8 encoding
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

import typer
from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import FileHistory
from prompt_toolkit.patch_stdout import patch_stdout
from rich.console import Console
from rich.markdown import Markdown
from rich.text import Text

from nanobot import __logo__, __version__
from nanobot.config.schema import Config
from nanobot.utils.helpers import sync_workspace_templates

app = typer.Typer(
    name="nanobot",
    help=f"{__logo__} nanobot - Personal AI Assistant",
    no_args_is_help=True,
)

console = Console()
EXIT_COMMANDS = {"exit", "quit", "/exit", "/quit", ":q"}


@dataclass
class _AgentRuntimeBundle:
    """Concrete runtime components assembled for CLI and serve entrypoints."""

    bus: Any
    provider: Any
    cron: Any
    subagents: Any
    tools: Any
    mcp_manager: Any
    agent_loop: Any
    runner: Any


# ---------------------------------------------------------------------------
# CLI input: prompt_toolkit for editing, paste, history, and display
# ---------------------------------------------------------------------------

_PROMPT_SESSION: PromptSession | None = None
_SAVED_TERM_ATTRS = None  # original termios settings, restored on exit


def _flush_pending_tty_input() -> None:
    """Drop unread keypresses typed while the model was generating output."""
    try:
        fd = sys.stdin.fileno()
        if not os.isatty(fd):
            return
    except Exception:
        return

    try:
        import termios

        termios.tcflush(fd, termios.TCIFLUSH)
        return
    except Exception:
        pass

    try:
        while True:
            ready, _, _ = select.select([fd], [], [], 0)
            if not ready:
                break
            if not os.read(fd, 4096):
                break
    except Exception:
        return


def _restore_terminal() -> None:
    """Restore terminal to its original state (echo, line buffering, etc.)."""
    if _SAVED_TERM_ATTRS is None:
        return
    try:
        import termios

        termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, _SAVED_TERM_ATTRS)
    except Exception:
        pass


def _init_prompt_session() -> None:
    """Create the prompt_toolkit session with persistent file history."""
    global _PROMPT_SESSION, _SAVED_TERM_ATTRS

    # Save terminal state so we can restore it on exit
    try:
        import termios

        _SAVED_TERM_ATTRS = termios.tcgetattr(sys.stdin.fileno())
    except Exception:
        pass

    history_file = Path.home() / ".nanobot" / "history" / "cli_history"
    history_file.parent.mkdir(parents=True, exist_ok=True)

    _PROMPT_SESSION = PromptSession(
        history=FileHistory(str(history_file)),
        enable_open_in_editor=False,
        multiline=False,  # Enter submits (single line mode)
    )


def _print_agent_response(response: str, render_markdown: bool) -> None:
    """Render assistant response with consistent terminal styling."""
    content = response or ""
    body = Markdown(content) if render_markdown else Text(content)
    console.print()
    console.print(f"[cyan]{__logo__} nanobot[/cyan]")
    console.print(body)
    console.print()


def _preview_text(text: str, limit: int = 120) -> str:
    """Return a compact one-line preview for CLI tables."""
    compact = " ".join((text or "").split())
    if len(compact) <= limit:
        return compact
    return compact[: max(limit - 1, 1)].rstrip() + "…"


def _is_exit_command(command: str) -> bool:
    """Return True when input should end interactive chat."""
    return command.lower() in EXIT_COMMANDS


async def _read_interactive_input_async() -> str:
    """Read user input using prompt_toolkit (handles paste, history, display).

    prompt_toolkit natively handles:
    - Multiline paste (bracketed paste mode)
    - History navigation (up/down arrows)
    - Clean display (no ghost characters or artifacts)
    """
    if _PROMPT_SESSION is None:
        raise RuntimeError("Call _init_prompt_session() first")
    try:
        with patch_stdout():
            return await _PROMPT_SESSION.prompt_async(
                HTML("<b fg='ansiblue'>You:</b> "),
            )
    except EOFError as exc:
        raise KeyboardInterrupt from exc


def version_callback(value: bool):
    if value:
        console.print(f"{__logo__} nanobot v{__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        None, "--version", "-v", callback=version_callback, is_eager=True
    ),
):
    """nanobot - Personal AI Assistant."""
    pass


# ============================================================================
# Onboard / Setup
# ============================================================================


@app.command()
def onboard():
    """Initialize nanobot configuration and workspace."""
    from nanobot.config.loader import get_config_path, load_config, save_config
    from nanobot.config.schema import Config
    from nanobot.utils.helpers import get_workspace_path

    config_path = get_config_path()

    if config_path.exists():
        console.print(f"[yellow]Config already exists at {config_path}[/yellow]")
        console.print(
            "  [bold]y[/bold] = overwrite with defaults (existing values will be lost)"
        )
        console.print(
            "  [bold]N[/bold] = refresh config, keeping existing values and adding new fields"
        )
        if typer.confirm("Overwrite?"):
            config = Config()
            save_config(config)
            console.print(f"[green]✓[/green] Config reset to defaults at {config_path}")
        else:
            config = load_config()
            save_config(config)
            console.print(
                f"[green]✓[/green] Config refreshed at {config_path} (existing values preserved)"
            )
    else:
        save_config(Config())
        console.print(f"[green]✓[/green] Created config at {config_path}")

    # Create workspace
    workspace = get_workspace_path()

    if not workspace.exists():
        workspace.mkdir(parents=True, exist_ok=True)
        console.print(f"[green]✓[/green] Created workspace at {workspace}")

    sync_workspace_templates(workspace)

    console.print(f"\n{__logo__} nanobot is ready!")
    console.print("\nNext steps:")
    console.print("  1. Add your API key to [cyan]~/.nanobot/config.json[/cyan]")
    console.print("     Get one at: https://openrouter.ai/keys")
    console.print("  2. Chat: [cyan]nanobot agent[/cyan]")
    console.print("  3. Serve WS: [cyan]nanobot serve[/cyan]")


def _make_provider(config: Config):
    """Create the appropriate LLM provider from config."""
    from nanobot.providers.azure_openai_provider import AzureOpenAIProvider
    from nanobot.providers.openai_codex_provider import OpenAICodexProvider

    model = config.agents.defaults.model
    provider_name = config.get_provider_name(model)
    p = config.get_provider(model)

    # OpenAI Codex (OAuth)
    if provider_name == "openai_codex" or model.startswith("openai-codex/"):
        return OpenAICodexProvider(default_model=model)

    # Custom: direct OpenAI-compatible endpoint, bypasses LiteLLM
    from nanobot.providers.custom_provider import CustomProvider

    if provider_name == "custom":
        return CustomProvider(
            api_key=p.api_key if p else "no-key",
            api_base=config.get_api_base(model) or "http://localhost:8000/v1",
            default_model=model,
        )

    # Azure OpenAI: direct Azure OpenAI endpoint with deployment name
    if provider_name == "azure_openai":
        if not p or not p.api_key or not p.api_base:
            console.print(
                "[red]Error: Azure OpenAI requires api_key and api_base.[/red]"
            )
            console.print(
                "Set them in ~/.nanobot/config.json under providers.azure_openai section"
            )
            console.print("Use the model field to specify the deployment name.")
            raise typer.Exit(1)

        return AzureOpenAIProvider(
            api_key=p.api_key,
            api_base=p.api_base,
            default_model=model,
        )

    from nanobot.providers.litellm_provider import LiteLLMProvider
    from nanobot.providers.registry import find_by_name

    spec = find_by_name(provider_name)
    if (
        not model.startswith("bedrock/")
        and not (p and p.api_key)
        and not (spec and spec.is_oauth)
    ):
        console.print("[red]Error: No API key configured.[/red]")
        console.print("Set one in ~/.nanobot/config.json under providers section")
        raise typer.Exit(1)

    return LiteLLMProvider(
        api_key=p.api_key if p else None,
        api_base=config.get_api_base(model),
        default_model=model,
        extra_headers=p.extra_headers if p else None,
        provider_name=provider_name,
    )


def _make_llm_options(config: Config):
    """Build shared LLM options from config defaults."""
    from nanobot.core.contracts import LLMOptions

    return LLMOptions(
        model=config.agents.defaults.model,
        temperature=config.agents.defaults.temperature,
        max_tokens=config.agents.defaults.max_tokens,
        reasoning_effort=config.agents.defaults.reasoning_effort,
    )


def _build_agent_runtime(
    config: Config,
    *,
    cron_store_path: Path | None = None,
) -> _AgentRuntimeBundle:
    """Assemble the default runtime stack shared by CLI and serve."""
    from nanobot.agent.context import DefaultContextAssembler
    from nanobot.agent.loop import AgentLoop
    from nanobot.agent.memory_planner import HeuristicMemoryRetrievalPlanner
    from nanobot.agent.query_preflight import QueryPreflightPipeline
    from nanobot.agent.reference_search import (
        DefaultReferenceSearcher,
        DefaultReferenceSearchPlanner,
    )
    from nanobot.agent.runner import AgentRunner
    from nanobot.agent.runtime_router import RuntimeRouter
    from nanobot.agent.subagent import SubagentManager
    from nanobot.agent.tools.factory import build_default_tools
    from nanobot.agent.tools.mcp import McpManager
    from nanobot.agent.turn_persistence import TurnPersistencePipeline
    from nanobot.bus.queue import MessageBus
    from nanobot.core.json_trace_store import JsonTraceStore
    from nanobot.cron.service import CronService

    bus = MessageBus()
    provider = _make_provider(config)
    llm_options = _make_llm_options(config)
    if not llm_options.model:
        llm_options.model = provider.get_default_model()
    context_assembler = DefaultContextAssembler(config.workspace_path)
    memstore_backend = None
    _store = None
    if config.memstore.enabled:
        from memstore.store import MemStore

        from nanobot.agent.embedding import build_embedding_fn, build_fts5_tokenizer_fn
        from nanobot.agent.memstore_memory_backend import MemstoreMemoryBackend
        from nanobot.core.turn_compression_trace_store import TurnCompressionTraceStore

        embedding_fn = build_embedding_fn(config.memstore)
        if embedding_fn is None:
            raise RuntimeError(
                "memstore is enabled but the embedding service is unavailable. "
                "Start the embedding service or set memstore.enabled = false."
            )
        _store = MemStore(
            Path(config.memstore.db_path).expanduser(),
            embedding_fn=embedding_fn,
            embedding_model=config.memstore.embedding_model,
            tokenizer_fn=build_fts5_tokenizer_fn(config.memstore),
        )
        memstore_config = config.memstore
        agent_model = llm_options.model or provider.get_default_model()
        compression_model = memstore_config.compression_model or agent_model
        memstore_backend = MemstoreMemoryBackend(
            _store,
            memstore_config,
            provider,
            compression_model,
            trace_store=TurnCompressionTraceStore(config.workspace_path),
        )
        memory_backend = memstore_backend
    else:
        raise RuntimeError(
            "memstore is required but not enabled. "
            "Set memstore.enabled = true in your config."
        )
    knowledge_backend = None
    knowledge_provider = None
    if config.knowledge.enabled:
        from nanobot.knowledge.backend import KnowledgeBackend
        from nanobot.knowledge.store import KnowledgeStore

        knowledge_store = KnowledgeStore(Path(config.knowledge.db_path).expanduser())
        knowledge_backend = KnowledgeBackend(knowledge_store)

    memory_retrieval_planner = HeuristicMemoryRetrievalPlanner()
    reference_search_planner = DefaultReferenceSearchPlanner()
    reference_searcher = DefaultReferenceSearcher(
        workspace=config.workspace_path,
        memstore=_store if memstore_backend is not None else None,
        memstore_user_id="local",
    )
    trace_store = JsonTraceStore(config.workspace_path)
    cron = CronService(cron_store_path or config.workspace_path / "cron" / "jobs.json")

    subagents = SubagentManager(
        provider=provider,
        workspace=config.workspace_path,
        bus=bus,
        llm_options=llm_options,
        brave_api_key=config.tools.web.search.api_key or None,
        web_proxy=config.tools.web.proxy or None,
        exec_config=config.tools.exec,
        restrict_to_workspace=config.tools.restrict_to_workspace,
    )

    tools = build_default_tools(
        workspace=config.workspace_path,
        bus=bus,
        subagents=subagents,
        restrict_to_workspace=config.tools.restrict_to_workspace,
        exec_config=config.tools.exec,
        brave_api_key=config.tools.web.search.api_key or None,
        web_proxy=config.tools.web.proxy or None,
        cron_service=cron,
        memory_store=_store,
        memory_user_id="local",
        knowledge_backend=knowledge_backend,
    )

    mcp_manager = McpManager(config.tools.mcp_servers, tools)
    query_preflight_pipeline = QueryPreflightPipeline(
        memory_retrieval_planner=memory_retrieval_planner,
        memory_backend=memory_backend,
        reference_search_planner=reference_search_planner,
        reference_searcher=reference_searcher,
        context_assembler=context_assembler,
        memory_window=config.agents.defaults.memory_window,
        memory_search=config.preflight.memory_search,
        memory_min_score=config.preflight.memory_min_score,
        knowledge_provider=knowledge_provider,
    )
    turn_persistence_pipeline = TurnPersistencePipeline(
        memory_backend=memory_backend,
    )
    runtime_router = RuntimeRouter(config.agents.dual_thinking)
    agent_loop = AgentLoop(
        provider=provider,
        llm_options=llm_options,
        max_iterations=config.agents.defaults.max_tool_iterations,
        context_assembler=context_assembler,
        query_preflight_pipeline=query_preflight_pipeline,
        tools=tools,
        turn_persistence_pipeline=turn_persistence_pipeline,
        runtime_router=runtime_router,
    )
    runner = AgentRunner(
        agent_loop,
        bus,
        config.channels,
        subagents,
        mcp_manager,
        trace_store=trace_store,
        memstore_backend=memstore_backend,
        workspace=config.workspace_path,
    )

    return _AgentRuntimeBundle(
        bus=bus,
        provider=provider,
        cron=cron,
        subagents=subagents,
        tools=tools,
        mcp_manager=mcp_manager,
        agent_loop=agent_loop,
        runner=runner,
    )


# ============================================================================
# Gateway / Server
# ============================================================================


@app.command()
def gateway(
    host: str = typer.Option("127.0.0.1", "--host", help="WebSocket host"),
    port: int = typer.Option(18791, "--port", "-p", help="WebSocket port"),
    workspace: str | None = typer.Option(
        None, "--workspace", "-w", help="Workspace directory"
    ),
    config: str | None = typer.Option(None, "--config", "-c", help="Config file path"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose output"),
):
    """Deprecated alias for `serve`."""
    console.print(
        "[yellow]`nanobot gateway` is deprecated; using `nanobot serve`.[/yellow]"
    )
    serve(
        host=host,
        port=port,
        workspace=workspace,
        config=config,
        verbose=verbose,
    )


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="WebSocket host"),
    port: int = typer.Option(18791, "--port", "-p", help="WebSocket port"),
    workspace: str | None = typer.Option(
        None, "--workspace", "-w", help="Workspace directory"
    ),
    config: str | None = typer.Option(None, "--config", "-c", help="Config file path"),
    verbose: bool = typer.Option(False, "--verbose", help="Verbose output"),
):
    """Start WebSocket server for local/debug transport integration."""
    from nanobot.agent.context_vars import ctx_msg_sent_in_turn
    from nanobot.agent.tools.cron import CronTool
    from nanobot.bus.events import OutboundMessage
    from nanobot.config.loader import load_config
    from nanobot.cron.types import CronJob
    from nanobot.transport.ws_gateway import WebSocketGateway

    if verbose:
        import logging

        logging.basicConfig(level=logging.DEBUG)

    config_path = Path(config) if config else None
    cfg = load_config(config_path)
    if workspace:
        cfg.agents.defaults.workspace = workspace

    console.print(f"{__logo__} Starting WebSocket server at ws://{host}:{port}...")
    sync_workspace_templates(cfg.workspace_path)

    runtime = _build_agent_runtime(
        cfg,
        cron_store_path=cfg.workspace_path / "cron" / "jobs.json",
    )
    bus = runtime.bus
    cron = runtime.cron
    agent_loop = runtime.agent_loop
    runner = runtime.runner
    mcp_manager = runtime.mcp_manager

    async def on_cron_job(job: CronJob) -> str | None:
        reminder_note = (
            "[Scheduled Task] Timer finished.\n\n"
            f"Task '{job.name}' has been triggered.\n"
            f"Scheduled instruction: {job.payload.message}"
        )

        cron_tool = agent_loop.tools.get("cron")
        cron_token = None
        if isinstance(cron_tool, CronTool):
            cron_token = cron_tool.set_cron_context(True)
        try:
            response = await runner.process_direct(
                reminder_note,
                session_key=f"cron:{job.id}",
                channel=job.payload.channel or "ws",
                chat_id=job.payload.to or "direct",
            )
        finally:
            if isinstance(cron_tool, CronTool) and cron_token is not None:
                cron_tool.reset_cron_context(cron_token)

        if ctx_msg_sent_in_turn.get():
            return response

        if job.payload.deliver and job.payload.to and response:
            await bus.publish_outbound(
                OutboundMessage(
                    channel=job.payload.channel or "ws",
                    chat_id=job.payload.to,
                    content=response,
                )
            )
        return response

    cron.on_job = on_cron_job
    ws_gateway = WebSocketGateway(bus=bus, host=host, port=port, trace_source=runner)

    async def run():
        loop = asyncio.get_running_loop()
        shutdown = asyncio.Event()

        def _on_shutdown_signal():
            if shutdown.is_set():
                return
            from loguru import logger as _logger

            _logger.info("Shutdown signal received, initiating graceful shutdown…")
            runner.stop()
            shutdown.set()

        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, _on_shutdown_signal)

        try:
            await cron.start()
            await ws_gateway.start()
            runner_task = asyncio.create_task(runner.run())
            shutdown_task = asyncio.create_task(shutdown.wait())

            done, _ = await asyncio.wait(
                [runner_task, shutdown_task],
                return_when=asyncio.FIRST_COMPLETED,
            )

            if runner_task in done:
                shutdown_task.cancel()
                exc = runner_task.exception()
                if exc:
                    from loguru import logger as _logger

                    _logger.error("runner.run() exited with error: {}", exc)
                    raise exc
            else:
                runner_task.cancel()
                try:
                    await runner_task
                except asyncio.CancelledError:
                    pass
        finally:
            from loguru import logger as _logger

            _logger.info("Stopping cron service…")
            cron.stop()
            _logger.info("Closing agent runner (flush checkpoints, close memory)…")
            await runner.close()
            _logger.info("Closing MCP connections…")
            await mcp_manager.close()
            _logger.info("Stopping WebSocket gateway…")
            await ws_gateway.stop()
            _logger.info("Graceful shutdown complete.")

    asyncio.run(run())


# ============================================================================
# Agent Commands
# ============================================================================


@app.command()
def agent(
    session_id: str = typer.Option("cli:direct", "--session", "-s", help="Session ID"),
    markdown: bool = typer.Option(
        True, "--markdown/--no-markdown", help="Render assistant output as Markdown"
    ),
    logs: bool = typer.Option(
        False, "--logs/--no-logs", help="Show nanobot runtime logs during chat"
    ),
):
    """Interact with the agent directly."""
    from loguru import logger

    from nanobot.config.loader import get_data_dir, load_config

    config = load_config()
    sync_workspace_templates(config.workspace_path)

    if logs:
        logger.enable("nanobot")
    else:
        logger.disable("nanobot")

    runtime = _build_agent_runtime(
        config,
        cron_store_path=get_data_dir() / "cron" / "jobs.json",
    )
    bus = runtime.bus
    runner = runtime.runner
    mcp_manager = runtime.mcp_manager

    # Show spinner when logs are off (no output to miss); skip when logs are on
    def _thinking_ctx():
        if logs:
            from contextlib import nullcontext

            return nullcontext()
        # Animated spinner is safe to use with prompt_toolkit input handling
        return console.status("[dim]nanobot is thinking...[/dim]", spinner="dots")

    # Interactive mode — route through bus like other channels
    from nanobot.bus.events import InboundMessage

    _init_prompt_session()
    console.print(
        f"{__logo__} Interactive mode (type [bold]exit[/bold] or [bold]Ctrl+C[/bold] to quit)\n"
    )

    if ":" in session_id:
        cli_channel, cli_chat_id = session_id.split(":", 1)
    else:
        cli_channel, cli_chat_id = "cli", session_id

    def _handle_signal(signum, frame):
        sig_name = signal.Signals(signum).name
        _restore_terminal()
        console.print(f"\nReceived {sig_name}, goodbye!")
        sys.exit(0)

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    # SIGHUP is not available on Windows
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, _handle_signal)
    # Ignore SIGPIPE to prevent silent process termination when writing to closed pipes
    # SIGPIPE is not available on Windows
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_IGN)

    async def run_interactive():
        bus_task = asyncio.create_task(runner.run())
        turn_done = asyncio.Event()
        turn_done.set()
        turn_response: list[str] = []

        async def _consume_outbound():
            from nanobot.core.runtime_events import RuntimeEventNormalizer

            while True:
                try:
                    msg = await asyncio.wait_for(
                        bus.consume_outbound(), timeout=1.0
                    )
                    runtime_event = RuntimeEventNormalizer.from_outbound_message(
                        msg
                    )
                    if runtime_event.event_type == "progress":
                        is_tool_hint = runtime_event.tool_hint
                        ch = runner.channels_config
                        if ch and is_tool_hint and not ch.send_tool_hints:
                            pass
                        elif ch and not is_tool_hint and not ch.send_progress:
                            pass
                        else:
                            console.print(f"  [dim]↳ {runtime_event.content}[/dim]")
                    elif runtime_event.event_type == "turn.complete":
                        if not turn_done.is_set():
                            turn_done.set()
                    elif not turn_done.is_set():
                        if runtime_event.content:
                            turn_response.append(runtime_event.content)
                        turn_done.set()
                    elif runtime_event.content:
                        console.print()
                        _print_agent_response(
                            runtime_event.content, render_markdown=markdown
                        )
                except asyncio.TimeoutError:
                    continue
                except asyncio.CancelledError:
                    break

        outbound_task = asyncio.create_task(_consume_outbound())

        try:
            while True:
                try:
                    _flush_pending_tty_input()
                    user_input = await _read_interactive_input_async()
                    command = user_input.strip()
                    if not command:
                        continue

                    if _is_exit_command(command):
                        _restore_terminal()
                        console.print("\nGoodbye!")
                        break

                    turn_done.clear()
                    turn_response.clear()

                    await bus.publish_inbound(
                        InboundMessage(
                            channel=cli_channel,
                            sender_id="user",
                            chat_id=cli_chat_id,
                            content=user_input,
                        )
                    )

                    with _thinking_ctx():
                        await turn_done.wait()

                    if turn_response:
                        _print_agent_response(
                            turn_response[0], render_markdown=markdown
                        )
                except KeyboardInterrupt:
                    _restore_terminal()
                    console.print("\nGoodbye!")
                    break
                except EOFError:
                    _restore_terminal()
                    console.print("\nGoodbye!")
                    break
        finally:
            await runner.close()
            outbound_task.cancel()
            await asyncio.gather(bus_task, outbound_task, return_exceptions=True)
            await mcp_manager.close()

    asyncio.run(run_interactive())


# ============================================================================
# Status Commands
# ============================================================================


@app.command()
def status():
    """Show nanobot status."""
    from nanobot.config.loader import get_config_path, load_config

    config_path = get_config_path()
    config = load_config()
    workspace = config.workspace_path

    console.print(f"{__logo__} nanobot Status\n")

    console.print(
        f"Config: {config_path} {'[green]✓[/green]' if config_path.exists() else '[red]✗[/red]'}"
    )
    console.print(
        f"Workspace: {workspace} {'[green]✓[/green]' if workspace.exists() else '[red]✗[/red]'}"
    )

    if config_path.exists():
        from nanobot.providers.registry import PROVIDERS

        console.print(f"Model: {config.agents.defaults.model}")

        # Check API keys from registry
        for spec in PROVIDERS:
            p = getattr(config.providers, spec.name, None)
            if p is None:
                continue
            if spec.is_oauth:
                console.print(f"{spec.label}: [green]✓ (OAuth)[/green]")
            elif spec.is_local:
                # Local deployments show api_base instead of api_key
                if p.api_base:
                    console.print(f"{spec.label}: [green]✓ {p.api_base}[/green]")
                else:
                    console.print(f"{spec.label}: [dim]not set[/dim]")
            else:
                has_key = bool(p.api_key)
                console.print(
                    f"{spec.label}: {'[green]✓[/green]' if has_key else '[dim]not set[/dim]'}"
                )


# ============================================================================
# OAuth Login
# ============================================================================

provider_app = typer.Typer(help="Manage providers")
app.add_typer(provider_app, name="provider")

knowledge_app = typer.Typer(help="Manage knowledge store")
app.add_typer(knowledge_app, name="knowledge")


@knowledge_app.command("refresh-cards")
def knowledge_refresh_cards(
    config: str | None = typer.Option(None, "--config", "-c", help="Config file path"),
    db_path: str | None = typer.Option(
        None,
        "--db",
        help="Knowledge DB path. Defaults to config.knowledge.dbPath.",
    ),
    entity_id: str | None = typer.Option(
        None,
        "--entity-id",
        help="Refresh one entity instead of scanning all active entities.",
    ),
    limit: int = typer.Option(200, "--limit", help="Maximum entities to scan."),
    summary_max_chars: int = typer.Option(
        800,
        "--summary-max-chars",
        help="Maximum generated summary length.",
    ),
    write: bool = typer.Option(
        False,
        "--write",
        help="Persist generated descriptions and summaries. Default is dry-run.",
    ),
):
    """Refresh generated entity descriptions and summaries."""
    from rich.table import Table

    from nanobot.config.loader import load_config
    from nanobot.knowledge.card_generator import EntityCardGenerator
    from nanobot.knowledge.store import KnowledgeStore

    cfg = load_config(Path(config).expanduser() if config else None)
    if not cfg.knowledge.enabled and db_path is None:
        console.print("[yellow]Knowledge store is disabled in config.[/yellow]")
        raise typer.Exit(1)

    path = Path(db_path or cfg.knowledge.db_path).expanduser()
    if not path.exists():
        console.print(f"[yellow]Knowledge DB does not exist: {path}[/yellow]")
        raise typer.Exit(1)

    store = KnowledgeStore(path)
    try:
        generator = EntityCardGenerator(
            store,
            summary_max_chars=summary_max_chars,
        )
        results = generator.refresh_all(
            write=write,
            entity_id=entity_id,
            limit=limit,
        )
    finally:
        store.close()

    changed = [result for result in results if result.changed]
    mode = "write" if write else "dry-run"
    console.print(
        f"[cyan]Knowledge card refresh[/cyan] ({mode}): "
        f"scanned {len(results)}, changed {len(changed)}"
    )
    if not changed:
        return

    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("Entity")
    table.add_column("Description")
    table.add_column("Summary")
    table.add_column("Status")
    for result in changed:
        table.add_row(
            result.canonical_name or result.entity_id,
            result.description_after,
            _preview_text(result.summary_after, 120),
            "written" if result.written else "pending",
        )
    console.print(table)


@knowledge_app.command("migrate-entity-ids")
def knowledge_migrate_entity_ids(
    config: str | None = typer.Option(None, "--config", "-c", help="Config file path"),
    db_path: str | None = typer.Option(
        None,
        "--db",
        help="Knowledge DB path. Defaults to config.knowledge.dbPath.",
    ),
    apply: bool = typer.Option(
        False,
        "--apply",
        help="Apply the migration. Default is a read-only dry-run.",
    ),
    no_backup: bool = typer.Option(
        False,
        "--no-backup",
        help="Skip the pre-migration SQLite backup when applying.",
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        help="Show every planned entity ID rewrite.",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Print machine-readable JSON.",
    ),
):
    """Migrate legacy typed entity IDs to opaque decimal strings."""
    import json

    from rich.table import Table

    from nanobot.config.loader import load_config
    from nanobot.maintenance.knowledge_entity_id_migration import (
        migrate_knowledge_entity_ids,
    )

    cfg = load_config(Path(config).expanduser() if config else None)
    if not cfg.knowledge.enabled and db_path is None:
        console.print("[yellow]Knowledge store is disabled in config.[/yellow]")
        raise typer.Exit(1)

    path = Path(db_path or cfg.knowledge.db_path).expanduser()
    if not path.exists():
        console.print(f"[yellow]Knowledge DB does not exist: {path}[/yellow]")
        raise typer.Exit(1)

    result = migrate_knowledge_entity_ids(
        path,
        apply=apply,
        backup=not no_backup,
    )
    if json_output:
        console.print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return

    mode = "dry-run" if result.dry_run else "applied"
    console.print(
        f"[cyan]Knowledge entity ID migration[/cyan] ({mode}): "
        f"scanned {result.scanned}, planned {result.planned_count}, "
        f"migrated {result.migrated}"
    )
    if result.backup_path:
        console.print(f"Backup: {result.backup_path}")
    if verbose and result.planned_updates:
        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("Old ID")
        table.add_column("New ID")
        table.add_column("Type")
        table.add_column("Name")
        for update in result.planned_updates:
            table.add_row(
                update.old_entity_id,
                update.new_entity_id,
                update.entity_type,
                update.canonical_name,
            )
        console.print(table)
    if result.dry_run and result.planned_count:
        console.print(
            "[yellow]Stop nanobot, then re-run with --apply to update the database.[/yellow]"
        )


@knowledge_app.command("doctor")
def knowledge_doctor(
    config: str | None = typer.Option(None, "--config", "-c", help="Config file path"),
    db_path: str | None = typer.Option(
        None,
        "--db",
        help="Knowledge DB path. Defaults to config.knowledge.dbPath.",
    ),
    kind: list[str] | None = typer.Option(
        None,
        "--kind",
        help="Only show one issue kind. Can be passed multiple times.",
    ),
    include_info: bool = typer.Option(
        False,
        "--include-info",
        help="Include informational checks such as missing generated summaries.",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Print machine-readable JSON.",
    ),
):
    """Run read-only knowledge store health checks."""
    import json

    from rich.table import Table

    from nanobot.config.loader import load_config
    from nanobot.knowledge.doctor import KnowledgeDoctor
    from nanobot.knowledge.store import KnowledgeStore

    cfg = load_config(Path(config).expanduser() if config else None)
    if not cfg.knowledge.enabled and db_path is None:
        console.print("[yellow]Knowledge store is disabled in config.[/yellow]")
        raise typer.Exit(1)

    path = Path(db_path or cfg.knowledge.db_path).expanduser()
    if not path.exists():
        console.print(f"[yellow]Knowledge DB does not exist: {path}[/yellow]")
        raise typer.Exit(1)

    store = KnowledgeStore(path)
    try:
        report = KnowledgeDoctor(store).run(
            include_info=include_info,
            kinds=set(kind or []),
        )
    finally:
        store.close()

    if json_output:
        console.print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return

    summary = report.summary
    console.print(
        "[cyan]Knowledge Doctor[/cyan]: "
        f"{summary['total']} issue(s), "
        f"{summary['error']} error, "
        f"{summary['warning']} warning, "
        f"{summary['info']} info"
    )
    if not report.issues:
        console.print("[green]No knowledge health issues found.[/green]")
        return

    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("Severity")
    table.add_column("Kind")
    table.add_column("Summary")
    table.add_column("Entities")
    table.add_column("Facts")
    table.add_column("Suggestion")
    for issue in report.issues:
        suggestion = issue.suggestions[0].summary if issue.suggestions else ""
        table.add_row(
            issue.severity,
            issue.kind,
            _preview_text(issue.summary, 120),
            "\n".join(issue.entity_ids[:4]),
            "\n".join(issue.fact_ids[:4]),
            _preview_text(suggestion, 100),
        )
    console.print(table)


_LOGIN_HANDLERS: dict[str, callable] = {}


def _register_login(name: str):
    def decorator(fn):
        _LOGIN_HANDLERS[name] = fn
        return fn

    return decorator


@provider_app.command("login")
def provider_login(
    provider: str = typer.Argument(
        ..., help="OAuth provider (e.g. 'openai-codex', 'github-copilot')"
    ),
):
    """Authenticate with an OAuth provider."""
    from nanobot.providers.registry import PROVIDERS

    key = provider.replace("-", "_")
    spec = next((s for s in PROVIDERS if s.name == key and s.is_oauth), None)
    if not spec:
        names = ", ".join(s.name.replace("_", "-") for s in PROVIDERS if s.is_oauth)
        console.print(
            f"[red]Unknown OAuth provider: {provider}[/red]  Supported: {names}"
        )
        raise typer.Exit(1)

    handler = _LOGIN_HANDLERS.get(spec.name)
    if not handler:
        console.print(f"[red]Login not implemented for {spec.label}[/red]")
        raise typer.Exit(1)

    console.print(f"{__logo__} OAuth Login - {spec.label}\n")
    handler()


@_register_login("openai_codex")
def _login_openai_codex() -> None:
    try:
        from oauth_cli_kit import get_token, login_oauth_interactive

        token = None
        try:
            token = get_token()
        except Exception:
            pass
        if not (token and token.access):
            console.print("[cyan]Starting interactive OAuth login...[/cyan]\n")
            token = login_oauth_interactive(
                print_fn=lambda s: console.print(s),
                prompt_fn=lambda s: typer.prompt(s),
            )
        if not (token and token.access):
            console.print("[red]✗ Authentication failed[/red]")
            raise typer.Exit(1)
        console.print(
            f"[green]✓ Authenticated with OpenAI Codex[/green]  [dim]{token.account_id}[/dim]"
        )
    except ImportError:
        console.print(
            "[red]oauth_cli_kit not installed. Run: pip install oauth-cli-kit[/red]"
        )
        raise typer.Exit(1)


@_register_login("github_copilot")
def _login_github_copilot() -> None:
    import asyncio

    console.print("[cyan]Starting GitHub Copilot device flow...[/cyan]\n")

    async def _trigger():
        from litellm import acompletion

        await acompletion(
            model="github_copilot/gpt-4o",
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=1,
        )

    try:
        asyncio.run(_trigger())
        console.print("[green]✓ Authenticated with GitHub Copilot[/green]")
    except Exception as e:
        console.print(f"[red]Authentication error: {e}[/red]")
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
