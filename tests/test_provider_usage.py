from types import SimpleNamespace

from nanobot.providers.base import normalize_usage, usage_to_dict
from nanobot.providers.litellm_provider import LiteLLMProvider


def test_usage_to_dict_preserves_openai_cached_tokens() -> None:
    class Usage:
        prompt_tokens = 100
        completion_tokens = 12
        total_tokens = 112
        prompt_tokens_details = {"cached_tokens": 64}

    usage = usage_to_dict(Usage())

    assert usage["prompt_tokens"] == 100
    assert usage["prompt_tokens_details"] == {"cached_tokens": 64}
    assert normalize_usage(usage) == {
        "prompt_tokens": 100,
        "completion_tokens": 12,
        "total_tokens": 112,
        "cached_tokens": 64,
        "uncached_prompt_tokens": 36,
        "cache_hit_ratio": 0.64,
    }


def test_normalize_usage_reads_gemini_cached_content_tokens() -> None:
    usage = {
        "usageMetadata": {
            "promptTokenCount": 1000,
            "candidatesTokenCount": 40,
            "totalTokenCount": 1040,
            "cachedContentTokenCount": 750,
        }
    }

    assert normalize_usage(usage) == {
        "prompt_tokens": 1000,
        "completion_tokens": 40,
        "total_tokens": 1040,
        "cached_tokens": 750,
        "uncached_prompt_tokens": 250,
        "cache_hit_ratio": 0.75,
    }


def test_normalize_usage_reads_anthropic_cache_tokens() -> None:
    usage = {
        "input_tokens": 900,
        "output_tokens": 80,
        "cache_read_input_tokens": 600,
        "cache_creation_input_tokens": 200,
    }

    assert normalize_usage(usage) == {
        "prompt_tokens": 900,
        "completion_tokens": 80,
        "cached_tokens": 600,
        "cache_read_input_tokens": 600,
        "cache_creation_input_tokens": 200,
        "uncached_prompt_tokens": 300,
        "cache_hit_ratio": 600 / 900,
    }


def test_litellm_parse_response_handles_empty_choices() -> None:
    provider = LiteLLMProvider(default_model="gemini/gemini-2.5-flash")
    response = SimpleNamespace(
        choices=[],
        usage=SimpleNamespace(prompt_tokens=314, completion_tokens=0, total_tokens=314),
    )

    parsed = provider._parse_response(response)

    assert parsed.finish_reason == "error"
    assert parsed.content == "Error calling LLM: provider returned no choices"
    assert parsed.usage["prompt_tokens"] == 314
    assert parsed.usage_normalized["prompt_tokens"] == 314
