import pytest

from nanobot.agent.tools.message import MessageTool


@pytest.mark.asyncio
async def test_message_tool_returns_error_when_no_callback() -> None:
    """MessageTool reports error when send_callback is not configured."""
    tool = MessageTool()
    result = await tool.execute(content="test")
    assert result == "Error: Message sending not configured"
