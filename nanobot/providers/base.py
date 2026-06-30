"""Base LLM provider interface."""

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class ToolCallRequest:
    """A tool call request from the LLM."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    """Response from an LLM provider."""

    content: str | None
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: dict[str, Any] = field(default_factory=dict)
    usage_normalized: dict[str, Any] = field(default_factory=dict)
    reasoning_content: str | None = None  # Kimi, DeepSeek-R1 etc.
    thinking_blocks: list[dict] | None = None  # Anthropic extended thinking

    @property
    def has_tool_calls(self) -> bool:
        """Check if response contains tool calls."""
        return len(self.tool_calls) > 0


_USAGE_ATTRS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "input_tokens",
    "output_tokens",
    "prompt_token_count",
    "candidates_token_count",
    "total_token_count",
    "promptTokenCount",
    "candidatesTokenCount",
    "totalTokenCount",
    "prompt_tokens_details",
    "completion_tokens_details",
    "promptTokensDetails",
    "completionTokensDetails",
    "cached_tokens",
    "cachedContentTokenCount",
    "cached_content_token_count",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "cacheReadInputTokens",
    "cacheCreationInputTokens",
    "usageMetadata",
    "usage_metadata",
)


def _json_safe(value: Any, *, _seen: set[int] | None = None) -> Any:
    """Convert provider SDK objects into JSON-safe structures."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if _seen is None:
        _seen = set()
    value_id = id(value)
    if value_id in _seen:
        return str(value)
    _seen.add(value_id)

    if isinstance(value, Mapping):
        return {str(k): _json_safe(v, _seen=_seen) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [_json_safe(item, _seen=_seen) for item in value]

    for method_name in ("model_dump", "dict", "to_dict"):
        method = getattr(value, method_name, None)
        if not callable(method):
            continue
        try:
            try:
                dumped = method(mode="json")
            except TypeError:
                dumped = method()
            return _json_safe(dumped, _seen=_seen)
        except Exception:
            continue

    attrs = getattr(value, "__dict__", None)
    if isinstance(attrs, dict):
        return {
            str(k): _json_safe(v, _seen=_seen)
            for k, v in attrs.items()
            if not str(k).startswith("_")
        }
    return str(value)


def usage_to_dict(usage: Any) -> dict[str, Any]:
    """Preserve a provider usage object as fully as possible."""
    if usage is None:
        return {}
    data = _json_safe(usage)
    if not isinstance(data, dict):
        data = {}

    # Some SDK usage objects expose fields as properties instead of __dict__ keys.
    for attr in _USAGE_ATTRS:
        if attr in data:
            continue
        try:
            value = getattr(usage, attr)
        except Exception:
            continue
        if value is not None:
            data[attr] = _json_safe(value)
    return data


def _get_path(data: Mapping[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = data
    for part in path:
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current


def _first_int(data: Mapping[str, Any], *paths: tuple[str, ...]) -> int | None:
    for path in paths:
        value = _get_path(data, path)
        if value is None:
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def normalize_usage(usage: Mapping[str, Any]) -> dict[str, Any]:
    """Extract common token/cache counters across providers."""
    if not usage:
        return {}

    prompt_tokens = _first_int(
        usage,
        ("prompt_tokens",),
        ("input_tokens",),
        ("prompt_token_count",),
        ("promptTokenCount",),
        ("usage_metadata", "prompt_token_count"),
        ("usageMetadata", "promptTokenCount"),
    )
    completion_tokens = _first_int(
        usage,
        ("completion_tokens",),
        ("output_tokens",),
        ("candidates_token_count",),
        ("candidatesTokenCount",),
        ("usage_metadata", "candidates_token_count"),
        ("usageMetadata", "candidatesTokenCount"),
    )
    total_tokens = _first_int(
        usage,
        ("total_tokens",),
        ("total_token_count",),
        ("totalTokenCount",),
        ("usage_metadata", "total_token_count"),
        ("usageMetadata", "totalTokenCount"),
    )
    cache_read_tokens = _first_int(
        usage,
        ("cache_read_input_tokens",),
        ("cacheReadInputTokens",),
    )
    cache_creation_tokens = _first_int(
        usage,
        ("cache_creation_input_tokens",),
        ("cacheCreationInputTokens",),
    )
    cached_tokens = _first_int(
        usage,
        ("cached_tokens",),
        ("prompt_tokens_details", "cached_tokens"),
        ("promptTokensDetails", "cachedTokens"),
        ("cached_content_token_count",),
        ("cachedContentTokenCount",),
        ("usage_metadata", "cached_content_token_count"),
        ("usageMetadata", "cachedContentTokenCount"),
    )
    if cached_tokens is None and cache_read_tokens is not None:
        cached_tokens = cache_read_tokens

    normalized: dict[str, Any] = {}
    if prompt_tokens is not None:
        normalized["prompt_tokens"] = prompt_tokens
    if completion_tokens is not None:
        normalized["completion_tokens"] = completion_tokens
    if total_tokens is not None:
        normalized["total_tokens"] = total_tokens
    if cached_tokens is not None:
        normalized["cached_tokens"] = cached_tokens
    if cache_read_tokens is not None:
        normalized["cache_read_input_tokens"] = cache_read_tokens
    if cache_creation_tokens is not None:
        normalized["cache_creation_input_tokens"] = cache_creation_tokens
    if prompt_tokens is not None and cached_tokens is not None:
        normalized["uncached_prompt_tokens"] = max(prompt_tokens - cached_tokens, 0)
        normalized["cache_hit_ratio"] = (
            cached_tokens / prompt_tokens if prompt_tokens > 0 else 0.0
        )
    return normalized


class LLMProvider(ABC):
    """
    Abstract base class for LLM providers.

    Implementations should handle the specifics of each provider's API
    while maintaining a consistent interface.
    """

    _CHAT_RETRY_DELAYS = (1, 2, 4)
    _TRANSIENT_ERROR_MARKERS = (
        "429",
        "rate limit",
        "500",
        "502",
        "503",
        "504",
        "overloaded",
        "timeout",
        "timed out",
        "connection",
        "server error",
        "temporarily unavailable",
    )

    def __init__(self, api_key: str | None = None, api_base: str | None = None):
        self.api_key = api_key
        self.api_base = api_base

    @staticmethod
    def _sanitize_empty_content(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Replace empty text content that causes provider 400 errors.

        Empty content can appear when MCP tools return nothing. Most providers
        reject empty-string content or empty text blocks in list content.
        """
        result: list[dict[str, Any]] = []
        for msg in messages:
            content = msg.get("content")

            if isinstance(content, str) and not content:
                clean = dict(msg)
                clean["content"] = (
                    None
                    if (msg.get("role") == "assistant" and msg.get("tool_calls"))
                    else "(empty)"
                )
                result.append(clean)
                continue

            if isinstance(content, list):
                filtered = [
                    item
                    for item in content
                    if not (
                        isinstance(item, dict)
                        and item.get("type") in ("text", "input_text", "output_text")
                        and not item.get("text")
                    )
                ]
                if len(filtered) != len(content):
                    clean = dict(msg)
                    if filtered:
                        clean["content"] = filtered
                    elif msg.get("role") == "assistant" and msg.get("tool_calls"):
                        clean["content"] = None
                    else:
                        clean["content"] = "(empty)"
                    result.append(clean)
                    continue

            if isinstance(content, dict):
                clean = dict(msg)
                clean["content"] = [content]
                result.append(clean)
                continue

            result.append(msg)
        return result

    @staticmethod
    def _sanitize_request_messages(
        messages: list[dict[str, Any]],
        allowed_keys: frozenset[str],
    ) -> list[dict[str, Any]]:
        """Keep only provider-safe message keys and normalize assistant content."""
        sanitized = []
        for msg in messages:
            clean = {k: v for k, v in msg.items() if k in allowed_keys}
            if clean.get("role") == "assistant" and "content" not in clean:
                clean["content"] = None
            sanitized.append(clean)
        return sanitized

    @abstractmethod
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        """
        Send a chat completion request.

        Args:
            messages: List of message dicts with 'role' and 'content'.
            tools: Optional list of tool definitions.
            model: Model identifier (provider-specific).
            max_tokens: Maximum tokens in response.
            temperature: Sampling temperature.

        Returns:
            LLMResponse with content and/or tool calls.
        """
        pass

    @classmethod
    def _is_transient_error(cls, content: str | None) -> bool:
        err = (content or "").lower()
        return any(marker in err for marker in cls._TRANSIENT_ERROR_MARKERS)

    async def chat_with_retry(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        """Call chat() with retry on transient provider failures."""
        for attempt, delay in enumerate(self._CHAT_RETRY_DELAYS, start=1):
            try:
                response = await self.chat(
                    messages=messages,
                    tools=tools,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    reasoning_effort=reasoning_effort,
                    **kwargs,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                response = LLMResponse(
                    content=f"Error calling LLM: {exc}",
                    finish_reason="error",
                )

            if response.finish_reason != "error":
                return response
            if not self._is_transient_error(response.content):
                return response

            logger.warning(
                "LLM transient error (attempt {}/{}), retrying in {}s: {}",
                attempt,
                len(self._CHAT_RETRY_DELAYS),
                delay,
                (response.content or "")[:120].lower(),
            )
            await asyncio.sleep(delay)

        try:
            return await self.chat(
                messages=messages,
                tools=tools,
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
                reasoning_effort=reasoning_effort,
                **kwargs,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return LLMResponse(
                content=f"Error calling LLM: {exc}",
                finish_reason="error",
            )

    @abstractmethod
    def get_default_model(self) -> str:
        """Get the default model for this provider."""
        pass
