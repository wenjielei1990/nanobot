# 语音功能总览

## 目标

让 nanobot 支持自然语音交互——用户可以说话，agent 可以回应，最终实现一个随时待命、能识别家庭成员、对话连续自然的语音 AI 助手。

> 底层流式架构的详细设计见 `docs/voice-native-design.md`（已有完整草稿）。本文作为总览，覆盖所有语音方向并补充 wake word、说话人识别、无 session 模式等新方向。

---

## 功能路线图

### 阶段一：基础语音对话（短期）

语音输入优先，文字输出，再加语音输出。核心链路：

```
麦克风 → VAD → ASR → AgentRunner → LLM（流式）→ TTS → 扬声器
```

**"Early think, late commit" 原则**（来自 voice-native-design.md）：
- 收到 `asr.partial` → 开始草稿推理、只做只读预取，不提交工具
- 收到 `asr.final`（或稳定性阈值达到）→ 提交最终回复和工具调用
- 不可逆操作（删除文件、发消息等）必须等 final transcript，并需用户确认

**Turn 状态机**：
```
IDLE → LISTENING → TRANSCRIBING → THINKING_DRAFT → COMMITTING → RESPONDING
                                                                    ↓
                                                              INTERRUPTED
```

**传输协议**（WebSocket voice events）：

| 方向 | 事件 | 说明 |
|---|---|---|
| 入 | `audio.chunk` | 音频帧，PCM16 / Opus |
| 入 | `audio.end` | 用户说完 |
| 入 | `interrupt` | 用户打断 |
| 出 | `asr.partial` | 中间转写，带 stability(0-1) |
| 出 | `asr.final` | 最终转写，带 confidence(0-1) |
| 出 | `assistant.delta` | LLM 流式输出 |
| 出 | `tts.chunk` | 音频输出帧（阶段二） |

**音频格式**：PCM16，16kHz，单声道，20-40ms chunk（v1）；后续可升级 Opus 节省带宽。

**性能目标**：
- ASR partial 延迟 < 300ms
- 用户说完到首个 token < 800ms
- 端到端 E2E（短请求）< 2.0s
- 打断响应时间 < 300ms

---

### 阶段二：语音唤醒 Wake Word（中期）

**目标**：类似 "Hi Alexa"，本地检测，触发 always-on 模式。

- **Always-on**：程序常驻，麦克风持续监听，只有检测到唤醒词才启动处理链路
- **本地优先**：音频不上云，保护隐私，延迟更低
- 候选方案：
  - [openWakeWord](https://github.com/dscripka/openWakeWord) — 开源，MIT，支持自定义词训练，Python
  - [Porcupine (Picovoice)](https://picovoice.ai/products/porcupine/) — 商业，精度高，有免费 tier
- 唤醒后给音效反馈（chime），告知用户 agent 已就绪
- 唤醒词可自定义（"Hey Nanobot"、"小纳" 等）

---

### 阶段三：说话人识别 Speaker ID（中期）

**目标**：根据声纹识别家庭成员，传入 `user_id`，实现个性化体验和隐私隔离。

- **本地优先**：声纹数据不出设备
- 候选方案：
  - [resemblyzer](https://github.com/resemble-ai/Resemblyzer) — 轻量，声纹向量，适合家庭少量用户场景
  - [pyannote-audio](https://github.com/pyannote/pyannote-audio) — 开源，说话人分离 + 识别，精度更高
- 工作流：
  1. **注册**：每位家庭成员录几句话，保存声纹向量到本地
  2. **识别**：每次说话时提取声纹，与注册库比对，超过阈值则认定身份
  3. **fallback**：识别失败时使用 default 用户，或询问 "请问是谁在说话？"
- `user_id` 传入 AgentRunner，加载对应用户的记忆、偏好、隐私数据

---

### 阶段四：连续对话 / 无 Session 模式（长期）

**目标**：去掉显式 session 切换，像和人说话一样自然连续。

**Session 分段规则**（已有设计，来自 voice-native-design.md）：
- 长时间静音超时（如 2-5 分钟）
- 用户显式切换（"新话题"、"换个问题"）
- 语义漂移（与当前 context 相似度低）
- 任务完成边界

在此基础上，两种长期策略：

#### 策略 A：语义话题切换检测（渐进式）
- 每轮对话后，LLM 判断是否与当前话题显著不同
- 检测到切换则在内部软切 context，对用户无感
- 结合上述分段规则，持续优化切换阈值

#### 策略 B：单一永久 Session（激进式）
- 所有对话在同一个 session，agent 自己管理长期记忆
- 依赖 memory 系统做压缩和检索（已有基础）
- 更像人，但对 memory 质量要求更高

**语音专属 Memory 分层**（来自 voice-native-design.md）：
1. L1 当前 session 近期 turns（最优先）
2. L2 同 session 历史 segments 的压缩摘要
3. L3 长期向量检索（仅在 L1+L2 不足时）

**存储策略**：
- `asr.partial` 只用于实时 UX 和草稿推理，不持久化为记忆
- `asr.final` 可进入 turn 持久化和 memory pipeline
- segment 关闭后，可写 segment-level summary 到 warm memory

---

## 其他重要方向

### 低延迟流式管道

端到端三段全流式，性能目标见阶段一。关键设计点：
- STT 边说边转，不等说完
- 第一个 LLM token 出来即启动 TTS
- TTS 边合成边播放

### 打断处理（Barge-in）

- agent 说话时用户随时开口打断
- 检测到 `interrupt` 事件立即停止 TTS，标记当前 turn 为 INTERRUPTED，重新进入监听
- 缺少 barge-in 支持会让对话感觉非常机械

### VAD（语音活动检测）

- 区分真正说话 vs 停顿/环境噪音
- 候选：[silero-vad](https://github.com/snakers4/silero-vad) — 本地，轻量，精度高

### STT 选型

| 方案 | 优点 | 缺点 |
|---|---|---|
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper)（本地） | 离线、隐私、支持中英混合 | 延迟略高，需要 GPU/CPU 资源 |
| OpenAI Whisper API | 精度高，快速落地 | 有成本、网络依赖 |
| Deepgram（云端流式） | 延迟最低，支持流式 partial | 有成本、网络依赖 |

推荐：v1 用云端 ASR 快速落地（保留 adapter 抽象），后续换入本地模型。

### TTS 选型

| 方案 | 优点 | 缺点 |
|---|---|---|
| [Piper](https://github.com/rhasspy/piper)（本地） | 离线、快速、中英文均有 | 音质略逊于云端 |
| OpenAI TTS | 音质自然 | 有成本、网络依赖 |
| ElevenLabs | 最自然，可克隆声音 | 成本高、延迟较大 |

### 中英混合（Code-switching）

- 家庭环境中中英文混说很常见
- Whisper 天然支持，但需要验证 code-switching 场景下的准确率
- TTS 需要支持混合语言朗读

### 安全与可靠性

- partial transcript 不触发高风险工具（删除、发消息、支付等）
- 不可逆操作需等 final transcript + 用户确认
- ASR / TTS 超时 → 降级为纯文字模式（feature flag 控制）
- 工具调用使用幂等性 key，防止断线重连后重复执行

### Observability（每 turn 记录）

- `trace_id`、`session_id`、`turn_id`
- 音频输入时长
- ASR partial / final 时间点
- 首个 assistant token 时间
- 最终回复时间
- 打断次数
- 各阶段错误码

---

## 技术栈总结

| 组件 | 本地方案 | 云端方案 |
|---|---|---|
| 唤醒词 | openWakeWord / Porcupine | — |
| VAD | silero-vad | — |
| STT | faster-whisper | OpenAI Whisper API / Deepgram |
| TTS | Piper | OpenAI TTS / ElevenLabs |
| 说话人识别 | resemblyzer / pyannote | — |
| LLM | — | Anthropic Claude（已有） |
| 传输 | WebSocket（已有） | — |

---

## 分阶段交付计划

| Phase | 内容 |
|---|---|
| Phase 0 | WebSocket 协议扩展：voice event 类型、schema 验证、stub handlers |
| Phase 1 | 语音输入：音频采集 → ASR → AgentRunner，输出仍为文字 |
| Phase 2 | 语音输出：TTS 流式播放，打断处理 |
| Phase 3 | 唤醒词检测，always-on 模式 |
| Phase 4 | 说话人识别，user_id 注入 |
| Phase 5 | 无 session / 语义连续对话 |

回滚：feature flag 一键关闭语音路径，回退到纯文字模式。

---

## 开放问题

| 问题 | 待定 |
|---|---|
| STT v1 用云端还是本地？ | — |
| 唤醒词选哪个？自定义还是预设？ | — |
| TTS 音色偏好？中文声音选哪个？ | — |
| 说话人注册 UI 怎么做？命令行还是 webui？ | — |
| 无 session 模式：语义切换检测 vs 单一永久 session？ | — |
| always-on 模式的隐私告知方式？ | — |
| 本地 ASR 所需最低硬件配置？ | — |
