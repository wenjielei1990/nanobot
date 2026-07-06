"""Factory for assembling the default agent toolset."""

from pathlib import Path
from typing import TYPE_CHECKING

from nanobot.agent.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from memstore.protocol import MemStoreProtocol

    from nanobot.agent.subagent import SubagentManager
    from nanobot.bus.queue import MessageBus
    from nanobot.config.schema import ExecToolConfig
    from nanobot.cron.service import CronService
    from nanobot.knowledge.backend import KnowledgeBackend


def build_default_tools(
    *,
    workspace: Path,
    bus: "MessageBus",
    subagents: "SubagentManager | None" = None,
    restrict_to_workspace: bool = False,
    exec_config: "ExecToolConfig | None" = None,
    brave_api_key: str | None = None,
    web_proxy: str | None = None,
    cron_service: "CronService | None" = None,
    memory_store: "MemStoreProtocol | None" = None,
    memory_user_id: str = "local",
    knowledge_backend: "KnowledgeBackend | None" = None,
) -> ToolRegistry:
    """Build and configure the default set of tools for the agent."""
    from nanobot.agent.tools.cron import CronTool
    from nanobot.agent.tools.filesystem import (
        EditFileTool,
        ListDirTool,
        ReadFileTool,
        WriteFileTool,
    )
    from nanobot.agent.tools.message import MessageTool
    from nanobot.agent.tools.shell import ExecTool
    from nanobot.agent.tools.skill import ReadSkillTool
    from nanobot.agent.tools.spawn import SpawnTool
    from nanobot.agent.tools.web import WebFetchTool, WebSearchTool
    from nanobot.config.schema import ExecToolConfig

    if exec_config is None:
        exec_config = ExecToolConfig()

    registry = ToolRegistry()
    allowed_dir = workspace if restrict_to_workspace else None

    # Filesystem tools
    for cls in (ReadFileTool, WriteFileTool, EditFileTool, ListDirTool):
        registry.register(cls(workspace=workspace, allowed_dir=allowed_dir))

    # Skill loader
    registry.register(ReadSkillTool(workspace=workspace))

    # Shell tool
    registry.register(
        ExecTool(
            working_dir=str(workspace),
            timeout=exec_config.timeout,
            restrict_to_workspace=restrict_to_workspace,
            path_append=exec_config.path_append,
        )
    )

    # Web tools
    registry.register(WebSearchTool(api_key=brave_api_key, proxy=web_proxy))
    registry.register(WebFetchTool(proxy=web_proxy))

    # Messaging
    registry.register(MessageTool(send_callback=bus.publish_outbound))

    # Optional subagent & cron tools
    if subagents is not None:
        registry.register(SpawnTool(manager=subagents))

    if cron_service is not None:
        registry.register(CronTool(cron_service))

    if memory_store is not None:
        from nanobot.agent.tools.memory import SearchMemoryTool

        registry.register(SearchMemoryTool(memory_store, memory_user_id))

    if knowledge_backend is not None:
        from nanobot.agent.tools.knowledge import (
            ConfirmFactTool,
            RememberFactsTool,
            SearchKnowledgeTool,
        )

        # remember_facts is the only write tool the agent sees (a single fact is a
        # one-item list); the backend still keeps a singular remember_fact.
        registry.register(RememberFactsTool(knowledge_backend))
        registry.register(ConfirmFactTool(knowledge_backend))
        registry.register(SearchKnowledgeTool(knowledge_backend))

    return registry
