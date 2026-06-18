# Agent Eval 框架设计

## 目标

对多轮对话进行自动化评测，重点覆盖：

1. **记忆抽取** — 正确的事实是否在 `force_drain` 后被压缩进 L2？
2. **记忆召回** — agent 是否能在后续对话中正确引用之前的记忆？
3. **压缩参数敏感性** — 不同 `MemstoreConfig` 配置（`compress_trigger_turns`、`lookahead_turns`、`compress_batch_size` 等）下行为如何变化？
4. **回答质量** — agent 的最终回答语义上是否正确？（LLM-as-judge）

---

## 文件结构

```
evals/
    configs/
        default.yaml                  # 所有场景的基础 config，自动应用
    scenarios/
        memory_recall/
            eval.yaml                 # 只有对话 + 断言，无 config 内容
        lookahead_correction/
            eval.yaml                 # 只有对话 + 断言
            config.yaml               # 该场景的 config 覆盖，runner 自动发现
        multi_turn_preference/
            eval.yaml
            config.yaml
    harness.py                        # AgentHarness
    judge.py                          # LLMJudge + JudgeVerdict
    runner.py                         # async runner
    report.py                         # 报告生成
    results/                          # gitignore，运行结果写这里
```

**config 与对话彻底分离**：`eval.yaml` 只包含对话轮次和断言，不含任何 config 字段。config 有专属的文件：
- `eval.yaml`（必须）— 仅 `name`、`description`、`tags`、`layer`、`turns`、`drain_at_end`、`memory_assertions`
- `config.yaml`（可选）— 场景专属 config 覆盖，runner 自动从场景目录发现，无需在 eval.yaml 中引用

---

## Config 系统

### 继承链

```
configs/default.yaml  →  scenarios/xxx/config.yaml（若存在）  →  CLI --sweep
```

优先级从左到右递增，后面的字段覆盖前面的。Runner 自动发现场景目录下的 `config.yaml`，无需在 `eval.yaml` 中显式引用。`~/.nanobot/config.json` **不进入继承链**——eval 系统完全自包含，与用户个人配置解耦。

### API Key 只能通过环境变量注入

Config 文件中**不允许出现任何 API key**，防止密钥泄漏到 git 仓库。所有密钥通过环境变量传入：

```bash
export ANTHROPIC_API_KEY=sk-ant-...
export OPENAI_API_KEY=sk-...        # embedding 用
```

Runner 启动时若检测到所需环境变量缺失，立即报错退出，而不是静默失败。

### `configs/default.yaml`

```yaml
agent:
  model: anthropic/claude-opus-4-8
  temperature: 0.0

compression:
  model: anthropic/claude-haiku-4-5   # 默认用便宜模型做压缩

judge:
  model: anthropic/claude-haiku-4-5

memstore:
  lookahead_turns: 0
  compress_trigger_turns: 3
  compress_batch_size: 2
  compress_context_turns: 2
  l2_top_k: 10
  search_mode: hybrid
  embedding_provider: openai_compatible
  embedding_model: text-embedding-3-small
  # API key 来自环境变量 OPENAI_API_KEY
```

### 专属 config 示例（`scenarios/lookahead_correction/config.yaml`）

```yaml
# 只写需要覆盖的字段，其余继承 default.yaml
memstore:
  lookahead_turns: 1
  compress_trigger_turns: 999
  compress_batch_size: 1
```

---

## 场景格式（eval.yaml）

### 完整 Schema

```yaml
# ── 元数据 ────────────────────────────────────────────────────────────────────
name: string                  # 必填，唯一标识符
description: string           # 可选
tags: [string]                # 可选，用于 CLI 过滤
layer: 1 | 2                  # 默认 2
                              #   1 = 直接注入合成对话到 memory backend
                              #       （只运行压缩 LLM，不走 agent loop）
                              #   2 = 完整 agent loop，真实 LLM 生成回复

# ── 对话轮次 ──────────────────────────────────────────────────────────────────
turns:
  - user: string              # 用户消息（必填）
    assistant: string         # 仅 layer 1：手工构造的 assistant 回复
    expect:                   # 可选：对本轮 agent 回复做断言
      judge_criterion: string # LLM judge 判断是否满足条件
      contains: string        # 简单字符串检查（不调 LLM）
      not_contains: string    # 简单负向检查
    drain: bool               # 本轮后调用 force_drain()（默认 false）

# ── 记忆断言（所有轮次结束 + 最终 drain 后执行）─────────────────────────────
drain_at_end: bool            # 默认 true
memory_assertions:
  - query: string
    judge_criterion: string
    contains: string
    not_contains: string
```

### Layer 2 示例 — 召回质量

```yaml
name: agent_recalls_hiking_preference
description: agent 能正确召回两轮前用户说过的偏好
tags: [recall, preferences]
layer: 2

turns:
  - user: "I love hiking on weekends. My favorite trail is Mount Tam."

  - user: "I've been going there every Sunday for the past year."

  - user: "What do you know about my weekend activities?"
    expect:
      judge_criterion: "mentions hiking and Mount Tam as the user's weekend activity"

drain_at_end: true
memory_assertions:
  - query: "weekend activities"
    contains: "hiking"
  - query: "trail"
    judge_criterion: "mentions Mount Tam"
```

### Layer 1 示例 — lookahead 纠正旧事实

```yaml
name: lookahead_discards_revised_fact
description: lookahead_turns=1 时，下一轮纠正的事实不应被写入记忆
tags: [memory, lookahead, compression]
layer: 1

turns:
  - user: "I love cilantro."
    assistant: "Got it, noted."

  - user: "Actually I hate cilantro, I was wrong."
    assistant: "Understood, I've updated that."

drain_at_end: true
memory_assertions:
  - query: "cilantro preference"
    contains: "hate"
    not_contains: "love"
```

---

## 核心组件

### `AgentHarness`

在隔离的临时 workspace 中封装完整的真实 agent 栈。

```
harness.send(text)          → 走完整 AgentLoop，返回 response 文本（layer 2）
harness.ingest_turn(msgs)   → 直接向 MemstoreMemoryBackend 注入消息（layer 1）
harness.drain()             → force_drain=True，阻塞直到所有 turn 压缩完成
harness.search_memory(q)    → store.search_memory()，返回排序后的 L2 结果
harness.list_memories()     → store.list_memory_items()，返回本 session 所有 L2 item
harness.close()             → 优雅关闭
```

### `LLMJudge`

返回 `JudgeVerdict(passed: bool, score: float, reason: str)`。

```
你是一个评测者。判断以下回复是否满足给定条件。
第一行：YES 或 NO。第二行：简短解释。

回复：{response}
条件：{criterion}
```

### `ScenarioRunner`

读取 eval.yaml（只含对话和断言），自动发现同目录下的 `config.yaml`，合并 config（`default.yaml` → `config.yaml` → sweep 覆盖），逐轮驱动 `AgentHarness`，收集结果，增量写入 JSONL。

断言执行优先级：
1. `contains` / `not_contains` — 字符串检查，不调 LLM
2. `judge_criterion` — LLM judge 调用

---

## 运行方式

```bash
# 设置环境变量（必须）
export ANTHROPIC_API_KEY=sk-ant-...
export OPENAI_API_KEY=sk-...

# 跑所有场景
python -m evals.runner

# 跑单个场景目录
python -m evals.runner --scenario scenarios/memory_recall

# 按 tag 过滤
python -m evals.runner --tag lookahead

# 参数 sweep（在指定 config 基础上叠加覆盖）
python -m evals.runner --scenario scenarios/lookahead_correction \
    --sweep config.memstore.lookahead_turns=0,1,2

python -m evals.runner --scenario scenarios/memory_recall \
    --sweep config.agent.model=anthropic/claude-haiku-4-5,anthropic/claude-opus-4-8

# 限制并发（默认 3）
python -m evals.runner --concurrency 1

# 查看报告
python -m evals.report results/2026-06-17T14-30.jsonl
```

---

## 结果格式（JSONL）

每个场景（或每个 sweep 变体）一行 JSON，增量写入——中途失败不丢已有结果。

```json
{
  "name": "lookahead_discards_revised_fact",
  "layer": 1,
  "tags": ["memory", "lookahead"],
  "config": {"memstore": {"lookahead_turns": 1}},
  "passed": true,
  "score": 1.0,
  "turn_results": [
    {"turn": 3, "response": "...", "criterion": "...", "passed": true, "reason": "..."}
  ],
  "memory_results": [
    {"query": "cilantro preference", "passed": true, "check": "contains:hate"}
  ],
  "duration_s": 4.2,
  "error": null
}
```

### 报告输出

```
场景                                  层级  通过    分数   耗时
lookahead_discards_revised_fact         1    ✓     1.00   4.2s
agent_recalls_hiking_preference         2    ✓     1.00  12.3s
basic_fact_extraction (sweep x3)        1   2/3    0.67   9.1s
  lookahead_turns=0                          ✗     0.00
  lookahead_turns=1                          ✓     1.00
  lookahead_turns=2                          ✓     1.00
```

---

## 设计决策

| 问题 | 决策 | 原因 |
|------|------|------|
| 场景格式 | YAML 声明式 | 不需要写 Python 即可添加场景 |
| Config 与场景彻底分离 | eval.yaml 零 config 内容 | 对话和配置各自独立演化；eval.yaml 只描述"测什么"，config.yaml 描述"怎么跑" |
| Config 继承 | default.yaml → config.yaml → sweep | Runner 自动发现，无需在 eval.yaml 中引用；层层覆盖，只写需要改的字段 |
| `~/.nanobot/config.json` 进入继承链？ | 否 | 用户私有文件，eval 系统应完全自包含 |
| API key 存放 | 仅环境变量 | 防止密钥泄漏进 git 仓库 |
| 压缩用真实 LLM？ | 是 | mock 无法评测抽取质量 |
| agent 回复用真实 LLM？ | 是（仅 layer 2）| layer 1 完全跳过 agent loop |
| `contains` 检查 | 不调 LLM | 速度快、零成本，适合明确断言 |
| `judge_criterion` | LLM judge | 语义正确性，能处理同义改写 |
| Embedding | OpenAI `text-embedding-3-small` | 无需本地 Ollama 服务，稳定可靠 |
| DB 隔离 | 每个场景独立 tmp 目录 | 场景间互不污染 |
| drain 策略 | `force_drain=True` | 让压缩同步完成，便于断言 |
| 结果格式 | JSONL | 支持增量写入，易于解析 |
