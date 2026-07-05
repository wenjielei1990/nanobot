from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from nanobot.cli.commands import _build_agent_runtime


def _make_config(tmp_path: Path):
    defaults = SimpleNamespace(
        model="test-model",
        temperature=0.2,
        max_tokens=512,
        reasoning_effort="medium",
        max_tool_iterations=7,
        memory_window=42,
        workspace=str(tmp_path),
    )
    web_search = SimpleNamespace(api_key="brave-key")
    web = SimpleNamespace(search=web_search, proxy="http://proxy")
    tools = SimpleNamespace(
        web=web,
        exec=SimpleNamespace(),
        restrict_to_workspace=True,
        mcp_servers={"demo": {"command": "echo"}},
    )
    dual_thinking = SimpleNamespace(
        enabled=False,
        mode="shadow",
        direct_local=SimpleNamespace(enabled=True, intents=["current_time"]),
        fast_model=SimpleNamespace(enabled=False, model=""),
    )
    return SimpleNamespace(
        workspace_path=tmp_path,
        agents=SimpleNamespace(defaults=defaults, dual_thinking=dual_thinking),
        preflight=SimpleNamespace(memory_search="auto", memory_min_score=0.05),
        tools=tools,
        channels=SimpleNamespace(),
        memstore=SimpleNamespace(
            enabled=True,
            db_path="/tmp/test-nanobot.db",
            embedding_provider="ollama",
            ollama_base_url="http://localhost:11434",
            embedding_model="bge-m3",
            compression_model="",
            tokenizer="jieba",
        ),
        knowledge=SimpleNamespace(enabled=False, db_path="/tmp/test-knowledge.db"),
    )


def test_build_agent_runtime_wires_shared_components(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    provider = MagicMock(name="provider")
    bus = MagicMock(name="bus")
    cron = MagicMock(name="cron")
    trace_store = MagicMock(name="trace_store")
    context_assembler = MagicMock(name="context_assembler")
    memory_backend = MagicMock(name="memory_backend")
    memory_retrieval_planner = MagicMock(name="memory_retrieval_planner")
    reference_search_planner = MagicMock(name="reference_search_planner")
    reference_searcher = MagicMock(name="reference_searcher")
    query_preflight_pipeline = MagicMock(name="query_preflight_pipeline")
    subagents = MagicMock(name="subagents")
    tools = MagicMock(name="tools")
    mcp_manager = MagicMock(name="mcp_manager")
    agent_loop = MagicMock(name="agent_loop")
    runner = MagicMock(name="runner")

    with (
        patch("nanobot.cli.commands._make_provider", return_value=provider),
        patch("nanobot.bus.queue.MessageBus", return_value=bus),
        patch("nanobot.core.json_trace_store.JsonTraceStore", return_value=trace_store),
        patch("nanobot.cron.service.CronService", return_value=cron),
        patch(
            "nanobot.agent.context.DefaultContextAssembler",
            return_value=context_assembler,
        ),
        patch("nanobot.agent.embedding.build_embedding_fn", return_value=MagicMock()),
        patch("memstore.store.MemStore"),
        patch(
            "nanobot.agent.memstore_memory_backend.MemstoreMemoryBackend",
            return_value=memory_backend,
        ),
        patch(
            "nanobot.agent.memory_planner.HeuristicMemoryRetrievalPlanner",
            return_value=memory_retrieval_planner,
        ),
        patch(
            "nanobot.agent.reference_search.DefaultReferenceSearchPlanner",
            return_value=reference_search_planner,
        ),
        patch(
            "nanobot.agent.reference_search.DefaultReferenceSearcher",
            return_value=reference_searcher,
        ),
        patch(
            "nanobot.agent.query_preflight.QueryPreflightPipeline",
            return_value=query_preflight_pipeline,
        ) as mock_preflight,
        patch(
            "nanobot.agent.subagent.SubagentManager", return_value=subagents
        ) as mock_subagents,
        patch(
            "nanobot.agent.tools.factory.build_default_tools", return_value=tools
        ) as mock_tools,
        patch(
            "nanobot.agent.tools.mcp.McpManager", return_value=mcp_manager
        ) as mock_mcp,
        patch("nanobot.agent.loop.AgentLoop", return_value=agent_loop) as mock_loop,
        patch("nanobot.agent.runner.AgentRunner", return_value=runner) as mock_runner,
    ):
        bundle = _build_agent_runtime(
            config, cron_store_path=tmp_path / "cron" / "jobs.json"
        )

    assert bundle.bus is bus
    assert bundle.provider is provider
    assert bundle.cron is cron
    assert bundle.subagents is subagents
    assert bundle.tools is tools
    assert bundle.mcp_manager is mcp_manager
    assert bundle.agent_loop is agent_loop
    assert bundle.runner is runner

    subagent_kwargs = mock_subagents.call_args.kwargs
    assert subagent_kwargs["provider"] is provider
    assert subagent_kwargs["bus"] is bus
    assert subagent_kwargs["workspace"] == tmp_path

    tool_kwargs = mock_tools.call_args.kwargs
    assert tool_kwargs["bus"] is bus
    assert tool_kwargs["subagents"] is subagents
    assert tool_kwargs["cron_service"] is cron

    mock_mcp.assert_called_once_with(config.tools.mcp_servers, tools)

    preflight_kwargs = mock_preflight.call_args.kwargs
    loop_kwargs = mock_loop.call_args.kwargs
    assert loop_kwargs["provider"] is provider
    assert loop_kwargs["context_assembler"] is context_assembler
    assert loop_kwargs["query_preflight_pipeline"] is query_preflight_pipeline
    assert loop_kwargs["tools"] is tools
    assert loop_kwargs["max_iterations"] == config.agents.defaults.max_tool_iterations
    assert loop_kwargs["llm_options"].model == config.agents.defaults.model
    assert preflight_kwargs["reference_search_planner"] is reference_search_planner
    assert preflight_kwargs["reference_searcher"] is reference_searcher
    assert preflight_kwargs["memory_search"] == "auto"
    assert preflight_kwargs["memory_min_score"] == 0.05

    mock_runner.assert_called_once_with(
        agent_loop,
        bus,
        config.channels,
        subagents,
        mcp_manager,
        trace_store=trace_store,
        memstore_backend=memory_backend,
        workspace=config.workspace_path,
    )
