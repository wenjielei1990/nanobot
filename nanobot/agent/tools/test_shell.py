"""Tests for ExecTool output formatting — failures must be unmistakable."""

from __future__ import annotations

from nanobot.agent.tools.shell import ExecTool


async def test_failed_command_leads_with_failure_marker() -> None:
    result = await ExecTool().execute(command="echo oops >&2; exit 2")
    # The failure banner is the first thing the agent reads, and survives truncation.
    assert result.startswith("COMMAND FAILED")
    assert "exit code 2" in result
    assert "oops" in result


async def test_failed_command_with_only_stdout_still_flagged() -> None:
    result = await ExecTool().execute(command="echo Unknown option; exit 64")
    assert result.startswith("COMMAND FAILED")
    assert "exit code 64" in result
    assert "Unknown option" in result


async def test_successful_command_has_no_failure_marker() -> None:
    result = await ExecTool().execute(command="echo hello")
    assert "COMMAND FAILED" not in result
    assert "hello" in result


async def test_successful_command_with_no_output() -> None:
    result = await ExecTool().execute(command="exit 0")
    assert result == "(command succeeded with no output)"
