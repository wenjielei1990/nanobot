# Configuring Embedding for Semantic Search

nanobot's memstore backend requires an embedding model for semantic (vector) search. **Embedding is mandatory when memstore is enabled** — if the embedding service is unreachable at startup, nanobot will exit with an error.

Set `memstore.embeddingProvider` in `~/.nanobot/config.json` to choose a provider.

---

## Option A — Local: Ollama (default)

Runs entirely on your machine. No API key required.

### 1. Install Ollama

```bash
# macOS
brew install ollama

# Linux
curl -fsSL https://ollama.com/install.sh | sh
```

Or download from [ollama.com](https://ollama.com/download).

### 2. Start the Ollama service

**macOS (recommended)** — background service, starts automatically on login:

```bash
brew services start ollama
```

**macOS / Linux (foreground)** — stops when the terminal closes:

```bash
ollama serve
```

### 3. Pull the embedding model

```bash
ollama pull bge-m3
```

`bge-m3` (1024-dim) is the default and works well for multilingual content. Other options:

| Model | Dimensions | Notes |
|-------|-----------|-------|
| `bge-m3` | 1024 | Default; multilingual |
| `nomic-embed-text` | 768 | Lightweight |
| `mxbai-embed-large` | 1024 | English-focused, high quality |

### 4. Config

```json
{
  "memstore": {
    "enabled": true,
    "embeddingProvider": "ollama",
    "embeddingModel": "bge-m3",
    "ollamaBaseUrl": "http://localhost:11434",
    "searchMode": "hybrid"
  }
}
```

---

## Option B — Remote: OpenAI-compatible API

Use any service that implements the OpenAI `/embeddings` endpoint — OpenAI, SiliconFlow, or any other compatible provider.

### Config

```json
{
  "memstore": {
    "enabled": true,
    "embeddingProvider": "openai_compatible",
    "embeddingModel": "text-embedding-3-small",
    "embeddingApiKey": "sk-xxx",
    "embeddingApiBase": "https://api.openai.com/v1",
    "embeddingDim": 1536,
    "searchMode": "hybrid"
  }
}
```

### Common providers

| Provider | `embeddingApiBase` | Example model | Dimensions |
|----------|-------------------|---------------|-----------|
| OpenAI | `https://api.openai.com/v1` | `text-embedding-3-small` | 1536 |
| OpenAI | `https://api.openai.com/v1` | `text-embedding-3-large` | 3072 |
| SiliconFlow | `https://api.siliconflow.cn/v1` | `BAAI/bge-m3` | 1024 |

> Make sure `embeddingDim` matches the model's actual output dimension, otherwise vector search results will be wrong.

---

## Full config reference

| Key | Default | Description |
|-----|---------|-------------|
| `memstore.enabled` | `false` | Enable the SQLite memstore backend |
| `memstore.searchMode` | `"hybrid"` | `"hybrid"` (vector + FTS5) or `"vector"` (vector only) |
| `memstore.embeddingProvider` | `"ollama"` | `"ollama"` or `"openai_compatible"` |
| `memstore.embeddingModel` | `"bge-m3"` | Model name passed to the embedding service |
| `memstore.embeddingDim` | `1024` | Output dimension — must match the model |
| `memstore.ollamaBaseUrl` | `"http://localhost:11434"` | Ollama server URL (provider: ollama) |
| `memstore.embeddingApiKey` | `""` | API key (provider: openai_compatible) |
| `memstore.embeddingApiBase` | `"https://api.openai.com/v1"` | API base URL (provider: openai_compatible) |
| `memstore.dbPath` | `"~/.nanobot/workspace/memory.db"` | SQLite database path |
