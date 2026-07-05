"""Configuration schema using Pydantic."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel
from pydantic_settings import BaseSettings


class Base(BaseModel):
    """Base model that accepts both camelCase and snake_case keys."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class ChannelsConfig(Base):
    """Legacy progress display controls (channel runtimes removed)."""

    send_progress: bool = True  # stream agent's text progress to the channel
    send_tool_hints: bool = False  # stream tool-call hints (e.g. read_file("…"))


class AgentDefaults(Base):
    """Default agent configuration."""

    workspace: str = "~/.nanobot/workspace"
    model: str = "anthropic/claude-opus-4-5"
    provider: str = "auto"  # Provider name (e.g. "anthropic", "openrouter") or "auto" for auto-detection
    max_tokens: int = 8192
    temperature: float = 0.1
    max_tool_iterations: int = 40
    memory_window: int = 100
    reasoning_effort: str | None = (
        None  # low / medium / high — enables LLM thinking mode
    )


class PreflightConfig(Base):
    """Query preflight behavior configuration."""

    # Controls whether preflight injects long-term memory before the first LLM call:
    # - "auto": skip memory search for voice input to reduce spoken-turn latency;
    #   keep it enabled for text/web turns.
    # - "always": always search and inject memory during preflight.
    # - "never": never search memory during preflight; the agent can still call
    #   the search_memory tool later if it needs more context.
    memory_search: Literal["auto", "always", "never"] = "auto"
    # Drop scored preflight memory results below this threshold before injecting
    # them into the prompt. Results without a score are kept for compatibility
    # with backends that do not expose a comparable relevance score.
    memory_min_score: float = Field(default=0.05, ge=0.0)


class DirectLocalConfig(Base):
    """Direct-local route configuration for the dual-thinking router."""

    enabled: bool = True
    intents: list[str] = Field(
        default_factory=lambda: ["current_time", "current_date", "weekday"]
    )


class FastModelConfig(Base):
    """Fast-model route configuration (reserved; not enabled in V1)."""

    enabled: bool = False
    model: str = ""


class DualThinkingConfig(Base):
    """Dual-thinking runtime router configuration.

    Off by default. Set ``enabled=true`` to activate. ``mode`` then controls
    whether the router only records decisions (``shadow``) or may short-circuit
    execution (``enabled``).
    """

    enabled: bool = False
    mode: Literal["shadow", "enabled", "disabled"] = "shadow"
    policy: Literal["conservative", "balanced", "aggressive"] = "conservative"
    direct_local: DirectLocalConfig = Field(default_factory=DirectLocalConfig)
    fast_model: FastModelConfig = Field(default_factory=FastModelConfig)


class AgentsConfig(Base):
    """Agent configuration."""

    defaults: AgentDefaults = Field(default_factory=AgentDefaults)
    dual_thinking: DualThinkingConfig = Field(default_factory=DualThinkingConfig)


class ProviderConfig(Base):
    """LLM provider configuration."""

    api_key: str = ""
    api_base: str | None = None
    extra_headers: dict[str, str] | None = (
        None  # Custom headers (e.g. APP-Code for AiHubMix)
    )


class ProvidersConfig(Base):
    """Configuration for LLM providers."""

    custom: ProviderConfig = Field(
        default_factory=ProviderConfig
    )  # Any OpenAI-compatible endpoint
    azure_openai: ProviderConfig = Field(
        default_factory=ProviderConfig
    )  # Azure OpenAI (model = deployment name)
    anthropic: ProviderConfig = Field(default_factory=ProviderConfig)
    openai: ProviderConfig = Field(default_factory=ProviderConfig)
    openrouter: ProviderConfig = Field(default_factory=ProviderConfig)
    deepseek: ProviderConfig = Field(default_factory=ProviderConfig)
    groq: ProviderConfig = Field(default_factory=ProviderConfig)
    zhipu: ProviderConfig = Field(default_factory=ProviderConfig)
    dashscope: ProviderConfig = Field(default_factory=ProviderConfig)  # 阿里云通义千问
    vllm: ProviderConfig = Field(default_factory=ProviderConfig)
    gemini: ProviderConfig = Field(default_factory=ProviderConfig)
    moonshot: ProviderConfig = Field(default_factory=ProviderConfig)
    minimax: ProviderConfig = Field(default_factory=ProviderConfig)
    aihubmix: ProviderConfig = Field(
        default_factory=ProviderConfig
    )  # AiHubMix API gateway
    siliconflow: ProviderConfig = Field(
        default_factory=ProviderConfig
    )  # SiliconFlow (硅基流动)
    volcengine: ProviderConfig = Field(
        default_factory=ProviderConfig
    )  # VolcEngine (火山引擎)
    openai_codex: ProviderConfig = Field(
        default_factory=ProviderConfig
    )  # OpenAI Codex (OAuth)
    github_copilot: ProviderConfig = Field(
        default_factory=ProviderConfig
    )  # Github Copilot (OAuth)


class HeartbeatConfig(Base):
    """Heartbeat service configuration."""

    enabled: bool = True
    interval_s: int = 30 * 60  # 30 minutes


class GatewayConfig(Base):
    """Gateway/server configuration."""

    host: str = "0.0.0.0"
    port: int = 18790
    heartbeat: HeartbeatConfig = Field(default_factory=HeartbeatConfig)


class WebSearchConfig(Base):
    """Web search tool configuration."""

    api_key: str = ""  # Brave Search API key
    max_results: int = 5


class WebToolsConfig(Base):
    """Web tools configuration."""

    proxy: str | None = (
        None  # HTTP/SOCKS5 proxy URL, e.g. "http://127.0.0.1:7890" or "socks5://127.0.0.1:1080"
    )
    search: WebSearchConfig = Field(default_factory=WebSearchConfig)


class ExecToolConfig(Base):
    """Shell exec tool configuration."""

    timeout: int = 60
    path_append: str = ""


class MCPServerConfig(Base):
    """MCP server connection configuration (stdio or HTTP)."""

    type: Literal["stdio", "sse", "streamableHttp"] | None = (
        None  # auto-detected if omitted
    )
    command: str = ""  # Stdio: command to run (e.g. "npx")
    args: list[str] = Field(default_factory=list)  # Stdio: command arguments
    env: dict[str, str] = Field(default_factory=dict)  # Stdio: extra env vars
    url: str = ""  # HTTP/SSE: endpoint URL
    headers: dict[str, str] = Field(default_factory=dict)  # HTTP/SSE: custom headers
    tool_timeout: int = 30  # seconds before a tool call is cancelled


class ToolsConfig(Base):
    """Tools configuration."""

    web: WebToolsConfig = Field(default_factory=WebToolsConfig)
    exec: ExecToolConfig = Field(default_factory=ExecToolConfig)
    restrict_to_workspace: bool = (
        False  # If true, restrict all tool access to workspace directory
    )
    mcp_servers: dict[str, MCPServerConfig] = Field(default_factory=dict)


class KnowledgeConfig(Base):
    """Personal knowledge store: typed entities + property/edge facts."""

    enabled: bool = True
    db_path: str = "~/.nanobot/workspace/knowledge.db"


class MemstoreConfig(Base):
    """Configuration for the memstore-based memory backend."""

    enabled: bool = False
    db_path: str = "~/.nanobot/workspace/memory.db"

    # --- Compression ---
    # LLM used for turn compression; empty string falls back to the agent model
    compression_model: str = ""
    # trigger async compression when uncompressed turns exceed this
    compress_trigger_turns: int = 8
    # turns to compress per batch; 1 means compress every turn
    compress_batch_size: int = 2
    # previous compressed turns fed to LLM as context; also retained after trim
    compress_context_turns: int = 4
    # uncompressed turns after the target batch fed as correction context [F] labels;
    # 0 disables lookahead entirely
    lookahead_turns: int = 1
    # force-evict oldest turn and log ERROR when queue exceeds this
    queue_hard_limit: int = 64
    # existing L2 memories from this session fed to the compression LLM as context
    # so it avoids writing duplicate facts; 0 disables L2 injection during compression
    compress_l2_context_limit: int = 8
    # if True, drop memories that cite no [C_] label (not from target turns)
    compress_require_current_citation: bool = False
    # if True, drop memories with no citations at all (empty contributing_items)
    compress_require_any_citation: bool = False

    # --- Search ---
    # number of L2 memories retrieved from the vector store to inject into agent context
    # when answering a user query (get_context_memory)
    l2_top_k: int = 8
    # retrieval strategy: "hybrid" combines vector similarity with FTS5 keyword search;
    # "vector" uses vector similarity only
    search_mode: str = "hybrid"

    # Tokenizer for FTS5 indexing — improves CJK search quality
    # "jieba" uses jieba.cut_for_search; "none" falls back to FTS5 unicode61
    tokenizer: str = "jieba"

    # Embedding configuration
    embedding_model: str = "bge-m3"
    embedding_provider: str = "ollama"  # "ollama" or "openai_compatible"
    embedding_dim: int = 1024
    ollama_base_url: str = "http://localhost:11434"
    # Remote (OpenAI-compatible) embedding settings
    embedding_api_key: str = ""
    embedding_api_base: str = "https://api.openai.com/v1"

    # Misc
    # truncate tool results before storing in SourceItem
    tool_result_max_chars: int = 500

    @model_validator(mode="after")
    def _validate_queue_params(self) -> "MemstoreConfig":
        min_trigger = self.compress_batch_size + self.lookahead_turns
        if self.compress_trigger_turns < min_trigger:
            raise ValueError(
                f"compress_trigger_turns ({self.compress_trigger_turns}) must be >= "
                f"compress_batch_size + lookahead_turns ({min_trigger})"
            )
        min_hard_limit = self.compress_trigger_turns + self.compress_context_turns + 1
        if (
            self.queue_hard_limit
            <= self.compress_trigger_turns + self.compress_context_turns
        ):
            raise ValueError(
                f"queue_hard_limit ({self.queue_hard_limit}) must be > "
                f"compress_trigger_turns + compress_context_turns ({min_hard_limit - 1})"
            )
        return self


class DeepgramSttConfig(Base):
    """Deepgram streaming STT configuration."""

    api_key: str = ""
    model: str = "nova-3"
    language: str = "zh"
    endpointing_ms: int = 300  # silence duration before Deepgram finalises


class OpenAISttConfig(Base):
    """OpenAI file-based STT configuration."""

    api_key: str = ""  # optional override; falls back to providers.openai.apiKey
    model: str = "gpt-4o-mini-transcribe-2025-12-15"
    language: str = "zh"
    prompt: str = (
        "Transcribe the audio faithfully. The speaker may use Mandarin, English, "
        "or a mix of both. Do not infer, complete, or add words that are not "
        "clearly spoken. Use Simplified Chinese for Mandarin speech."
    )
    temperature: float = 0.0
    speech_rms_threshold: float = 350.0
    speech_start_timeout_seconds: float = 2.0
    speech_min_active_seconds: float = 0.25
    speech_end_silence_seconds: float = 0.9
    speech_min_record_seconds: float = 1.2
    speech_max_record_seconds: float = 20.0
    adaptive_endpointing: bool = True
    short_speech_seconds: float = 2.5
    short_end_silence_seconds: float = 0.5
    medium_speech_seconds: float = 6.0
    long_end_silence_seconds: float = 1.8
    very_long_speech_seconds: float = 12.0
    very_long_end_silence_seconds: float = 3.5


class MacOSSayTtsConfig(Base):
    """macOS say text-to-speech configuration."""

    voice: str = ""  # optional say voice name, e.g. "Tingting" or "Samantha"
    rate: int | None = None  # optional words per minute


class OpenAITtsConfig(Base):
    """OpenAI text-to-speech configuration."""

    api_key: str = ""  # optional override; falls back to providers.openai.apiKey
    model: str = "gpt-4o-mini-tts"
    voice: str = "marin"
    instructions: str = (
        "Speak naturally in Mandarin Chinese. When the text contains English words, "
        "product names, or place names, pronounce them clearly in English without "
        "over-emphasizing the language switch."
    )
    streaming: bool = True
    response_format: Literal["mp3", "opus", "aac", "flac", "wav", "pcm"] = "pcm"
    speed: float = Field(
        default=1.0,
        ge=0.25,
        le=4.0,
        description="OpenAI TTS speech speed; 1.0 is normal.",
    )
    volume: float = 1.0  # playback volume multiplier; 1.0 uses normal output volume
    timeout_seconds: float = 60.0
    # Cache synthesized audio for deterministic time answers (streaming/pcm only),
    # so a repeated answer plays from a local file instead of re-calling TTS.
    cache_enabled: bool = True
    cache_dir: str = ""  # empty -> ~/.nanobot/voice-cache


class VoiceTtsConfig(Base):
    """Voice daemon text-to-speech configuration."""

    enabled: bool = False
    provider: Literal["macos_say", "openai"] = "macos_say"
    macos_say: MacOSSayTtsConfig = Field(default_factory=MacOSSayTtsConfig)
    openai: OpenAITtsConfig = Field(default_factory=OpenAITtsConfig)


class VoiceConfig(Base):
    """Voice daemon configuration (OpenWakeWord + pluggable STT)."""

    stt_provider: Literal["deepgram", "openai"] = "deepgram"
    keyword: str = "hey_jarvis"  # built-in OpenWakeWord model name
    keyword_path: str = ""  # custom .onnx model path (overrides keyword)
    wake_threshold: float = 0.5  # detection confidence threshold [0.0, 1.0]
    wake_cooldown_seconds: float = 3.0  # debounce repeated hits from one wake phrase
    deepgram: DeepgramSttConfig = Field(default_factory=DeepgramSttConfig)
    openai: OpenAISttConfig = Field(default_factory=OpenAISttConfig)
    tts: VoiceTtsConfig = Field(default_factory=VoiceTtsConfig)
    lookback_seconds: float = 0.5  # pre-wake audio buffer for one-shot commands
    max_listen_seconds: float = 15.0  # max STT wait after wake word
    # Used as the voice source's chat_id; the "voice:" channel prefix is added
    # automatically, so this should not include it (source_id becomes voice:<key>).
    session_key: str = "main"
    location: str = ""  # optional client location, e.g. "San Jose, CA"
    debug_mode: bool = True
    debug_audio_dir: str = ""  # optional directory for saving STT input wavs
    nanobot_ws_url: str = "ws://127.0.0.1:18790"

    @model_validator(mode="before")
    @classmethod
    def _migrate_flat_stt_keys(cls, data: object) -> object:
        """Accept older flat voice STT config keys."""
        if not isinstance(data, dict):
            return data

        migrated = dict(data)
        cls._move_legacy_keys(
            migrated,
            target_key="deepgram",
            key_map={
                "deepgram_api_key": "api_key",
                "deepgramApiKey": "api_key",
                "deepgram_model": "model",
                "deepgramModel": "model",
                "deepgram_language": "language",
                "deepgramLanguage": "language",
                "endpointing_ms": "endpointing_ms",
                "endpointingMs": "endpointing_ms",
            },
        )
        cls._move_legacy_keys(
            migrated,
            target_key="openai",
            key_map={
                "openai_stt_api_key": "api_key",
                "openaiSttApiKey": "api_key",
                "openai_stt_model": "model",
                "openaiSttModel": "model",
                "openai_stt_language": "language",
                "openaiSttLanguage": "language",
                "openai_stt_prompt": "prompt",
                "openaiSttPrompt": "prompt",
                "openai_stt_temperature": "temperature",
                "openaiSttTemperature": "temperature",
                "speech_rms_threshold": "speech_rms_threshold",
                "speechRmsThreshold": "speech_rms_threshold",
                "speech_start_timeout_seconds": "speech_start_timeout_seconds",
                "speechStartTimeoutSeconds": "speech_start_timeout_seconds",
                "speech_min_active_seconds": "speech_min_active_seconds",
                "speechMinActiveSeconds": "speech_min_active_seconds",
                "speech_end_silence_seconds": "speech_end_silence_seconds",
                "speechEndSilenceSeconds": "speech_end_silence_seconds",
                "speech_min_record_seconds": "speech_min_record_seconds",
                "speechMinRecordSeconds": "speech_min_record_seconds",
                "speech_max_record_seconds": "speech_max_record_seconds",
                "speechMaxRecordSeconds": "speech_max_record_seconds",
                "adaptive_endpointing": "adaptive_endpointing",
                "adaptiveEndpointing": "adaptive_endpointing",
                "short_speech_seconds": "short_speech_seconds",
                "shortSpeechSeconds": "short_speech_seconds",
                "short_end_silence_seconds": "short_end_silence_seconds",
                "shortEndSilenceSeconds": "short_end_silence_seconds",
                "medium_speech_seconds": "medium_speech_seconds",
                "mediumSpeechSeconds": "medium_speech_seconds",
                "long_end_silence_seconds": "long_end_silence_seconds",
                "longEndSilenceSeconds": "long_end_silence_seconds",
                "very_long_speech_seconds": "very_long_speech_seconds",
                "veryLongSpeechSeconds": "very_long_speech_seconds",
                "very_long_end_silence_seconds": "very_long_end_silence_seconds",
                "veryLongEndSilenceSeconds": "very_long_end_silence_seconds",
            },
        )
        return migrated

    @staticmethod
    def _move_legacy_keys(
        data: dict[str, object],
        *,
        target_key: str,
        key_map: dict[str, str],
    ) -> None:
        target = data.get(target_key)
        if isinstance(target, dict):
            nested = dict(target)
        else:
            nested = {}

        for legacy_key, nested_key in key_map.items():
            if legacy_key not in data:
                continue
            nested_alias = to_camel(nested_key)
            if nested_key not in nested and nested_alias not in nested:
                nested[nested_key] = data[legacy_key]

        if nested:
            data[target_key] = nested


class Config(BaseSettings):
    """Root configuration for nanobot."""

    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    providers: ProvidersConfig = Field(default_factory=ProvidersConfig)
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    preflight: PreflightConfig = Field(default_factory=PreflightConfig)
    memstore: MemstoreConfig = Field(default_factory=MemstoreConfig)
    knowledge: KnowledgeConfig = Field(default_factory=KnowledgeConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)

    @property
    def workspace_path(self) -> Path:
        """Get expanded workspace path."""
        return Path(self.agents.defaults.workspace).expanduser()

    def _match_provider(
        self, model: str | None = None
    ) -> tuple["ProviderConfig | None", str | None]:
        """Match provider config and its registry name. Returns (config, spec_name)."""
        from nanobot.providers.registry import PROVIDERS

        forced = self.agents.defaults.provider
        if forced != "auto":
            p = getattr(self.providers, forced, None)
            return (p, forced) if p else (None, None)

        model_lower = (model or self.agents.defaults.model).lower()
        model_normalized = model_lower.replace("-", "_")
        model_prefix = model_lower.split("/", 1)[0] if "/" in model_lower else ""
        normalized_prefix = model_prefix.replace("-", "_")

        def _kw_matches(kw: str) -> bool:
            kw = kw.lower()
            return kw in model_lower or kw.replace("-", "_") in model_normalized

        # Explicit provider prefix wins — prevents `github-copilot/...codex` matching openai_codex.
        for spec in PROVIDERS:
            p = getattr(self.providers, spec.name, None)
            if p and model_prefix and normalized_prefix == spec.name:
                if spec.is_oauth or p.api_key:
                    return p, spec.name

        # Match by keyword (order follows PROVIDERS registry)
        for spec in PROVIDERS:
            p = getattr(self.providers, spec.name, None)
            if p and any(_kw_matches(kw) for kw in spec.keywords):
                if spec.is_oauth or p.api_key:
                    return p, spec.name

        # Fallback: gateways first, then others (follows registry order)
        # OAuth providers are NOT valid fallbacks — they require explicit model selection
        for spec in PROVIDERS:
            if spec.is_oauth:
                continue
            p = getattr(self.providers, spec.name, None)
            if p and p.api_key:
                return p, spec.name
        return None, None

    def get_provider(self, model: str | None = None) -> ProviderConfig | None:
        """Get matched provider config (api_key, api_base, extra_headers). Falls back to first available."""
        p, _ = self._match_provider(model)
        return p

    def get_provider_name(self, model: str | None = None) -> str | None:
        """Get the registry name of the matched provider (e.g. "deepseek", "openrouter")."""
        _, name = self._match_provider(model)
        return name

    def get_api_key(self, model: str | None = None) -> str | None:
        """Get API key for the given model. Falls back to first available key."""
        p = self.get_provider(model)
        return p.api_key if p else None

    def get_api_base(self, model: str | None = None) -> str | None:
        """Get API base URL for the given model. Applies default URLs for known gateways."""
        from nanobot.providers.registry import find_by_name

        p, name = self._match_provider(model)
        if p and p.api_base:
            return p.api_base
        # Only gateways get a default api_base here. Standard providers
        # (like Moonshot) set their base URL via env vars in _setup_env
        # to avoid polluting the global litellm.api_base.
        if name:
            spec = find_by_name(name)
            if spec and spec.is_gateway and spec.default_api_base:
                return spec.default_api_base
        return None

    model_config = ConfigDict(env_prefix="NANOBOT_", env_nested_delimiter="__")
