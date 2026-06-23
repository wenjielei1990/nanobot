# Voice Latency Optimization

## 背景

当前 voice daemon 已经跑通：

```text
wake word -> STT -> nanobot agent -> TTS -> speaker
```

现阶段的实现是明确分段的 chained voice pipeline。它的优点是结构清晰、容易 debug、可以复用现有 text agent 和 WebSocket session；缺点是每个阶段基本串行，所以端到端延迟会累加。

早期一次实测日志中，用户问「现在天气怎么样？」的链路大约是：

```text
15:23:23.094 wake detected
15:23:26.209 STT local slice captured
15:23:27.335 OpenAI STT returned transcript
15:23:30.337 agent response completed, OpenAI TTS started
15:23:35.337 TTS audio generated, afplay playback started
```

从唤醒触发到开始播放，约 `12.24s`。

Phase 2 streaming TTS 后，用户问「现在几点钟？」的一轮实测为：

```text
17:52:39.945 wake detected
17:52:42.500 STT local slice captured
17:52:43.195 OpenAI STT returned transcript
17:52:44.581 OpenAI streaming TTS request started
17:52:45.965 first audio chunk started playback (estimated from totalToAudio)
17:52:49.509 turn completed
```

对应 latency log：

```text
stt_total=3.18s
stt_capture=2.48s
stt_request=0.70s
agent=1.38s
tts_generate=1.39s
tts_playback=3.25s
total_to_audio=6.02s
total_turn=9.56s
user_chars=6
assistant_chars=11
```

这里的 `total_to_audio` 是当前最关键的体感指标：从 wake word detected 到第一段 TTS audio chunk 开始写入本机播放器。它不是严格的 first audible word latency，因为音频 chunk 里可能有少量前置静音，也会受 PyAudio buffer 影响；但它已经足够用于比较不同实现的「开始出声」延迟。

## 延迟分解

早期 baseline：

| 阶段 | 估算耗时 | 当时行为 |
|------|----------|----------|
| 录音与本地断句 | `~3.12s` | 等用户说完，并等待 trailing silence |
| OpenAI STT | `~1.13s` | 上传完整 wav 后等待 transcription 返回 |
| Agent 响应 | `~3.00s` | 等完整文本回复结束 |
| OpenAI TTS | `~5.00s` | 等完整音频生成完 |
| 播放启动前总耗时 | `~12.24s` | 所有阶段串行相加 |

第一轮「现在几点钟」更快一些：

```text
wake -> playback start: ~9.98s
OpenAI TTS generation: ~2.88s
```

Phase 2 后的「现在几点钟」实测：

| 阶段 | 耗时 | 当前行为 |
|------|------|----------|
| 录音与本地断句 | `2.48s` | 本地 VAD 切片，等待 trailing silence |
| OpenAI STT request | `0.70s` | 上传完整 wav 后等待 transcript |
| Agent 响应 | `1.38s` | 输出 audio mode 下的短答 |
| TTS first chunk | `1.39s` | OpenAI streaming TTS 首段 PCM chunk 到达 |
| TTS playback | `3.25s` | PyAudio 播放完整回复音频 |
| 播放启动前总耗时 | `6.02s` | 从 wake detected 到 first audio chunk |
| 整轮总耗时 | `9.56s` | 从 wake detected 到播放结束 |

因此当前瓶颈不是单一模块，而是以下几个等待串在一起：

```text
录完整句话
  -> STT 完整返回
  -> agent 生成可播回复
  -> TTS 首段音频生成
  -> 开始播放
```

## 优化目标

短期目标：

- 保持现有 text agent 架构。
- 不重写 voice daemon 的整体状态机。
- 将开始播放延迟从 `10-12s` 级别压到 `5-7s` 左右。当前 `totalToAudio=6.02s`，该目标基本达成。

中长期目标：

- 支持 streaming TTS，先生成先播放。Done。
- 支持 realtime STT，减少「说完后才上传」的等待。
- 支持 agent text streaming into TTS，减少等待完整文本回复的时间。
- 需要时评估 speech-to-speech realtime architecture。

## 当前状态

| 项目 | 状态 | 说明 |
|------|------|------|
| Latency breakdown log | Done | daemon 每轮打印 `stt`、`agent`、`tts`、`totalToAudio`、`totalTurn`、输入/输出字符数 |
| Audio output prompt rules | Done | 仅当 assistant output mode 是 `audio` 时启用短回复规则；语音输入但文字输出不强制短 |
| 简单时间问题短答 | Done | 例如「现在几点钟」只回答本地钟点，不主动带日期、星期、时区 |
| OpenAI TTS streaming playback | Done | `response_format=pcm`，OpenAI streaming response 直接写入 PyAudio output stream |
| TTS fallback | Done | `voice.tts.openai.streaming=false` 时回到完整音频 + `afplay` 路径 |
| Adaptive STT endpointing | Done | 短命令用更短 trailing silence，长句允许更长停顿；避免一刀切调小 `speechEndSilenceSeconds` |
| HTTP client reuse | Done | OpenAI STT/TTS client 复用长生命周期 `httpx.AsyncClient`，daemon shutdown 时统一关闭 |
| Agent text streaming into TTS | Planned | agent 产生第一句可播文本后立即开始 TTS，减少等待完整回复的时间 |
| Simple factual fast path | Optional | 对「现在几点钟」这类强确定 intent，可绕过完整 agent loop |
| OpenAI realtime STT | Future | 边录边发音频，降低 STT final latency，并为 partial transcript 打基础 |

## 优化方向

### 1. 增加 latency breakdown 日志

状态：Done

优先级：高
复杂度：低
风险：低

在每轮 voice turn 中记录以下时间点：

```text
wake_detected_at
stt_capture_started_at
stt_capture_completed_at
stt_completed_at
agent_started_at
agent_completed_at
tts_started_at
tts_audio_ready_at
tts_playback_started_at
tts_playback_completed_at
turn_completed_at
```

当前已打印类似：

```text
[voice] Latency: stt=3.18s (capture=2.48s, request=0.70s, audio=2.72s), agent=1.38s, tts=4.93s (generate=1.39s, playback=3.25s), totalToAudio=6.02s, totalTurn=9.56s, userChars=6, assistantChars=11
```

这样可以在调参数或换 provider 后直接比较效果。

### 2. 本地 STT 断句等待与 adaptive endpointing

状态：Done

优先级：高
复杂度：低
风险：中

当前 OpenAI file STT client 会本地录音，直到检测到 speech 后的静音时间超过阈值。可以尝试降低：

```json
{
  "voice": {
    "openai": {
      "speechEndSilenceSeconds": 0.5,
      "speechMinRecordSeconds": 0.8
    }
  }
}
```

预期收益：

- 可能减少 `0.5-1.0s`。

风险：

- 用户停顿稍长时，命令可能被提前截断。
- 多句命令的体验会变差。

当前不建议把 `speechEndSilenceSeconds` 直接调成激进默认值。已实现 adaptive endpointing：

- 说话跨度 `0-2.5s`：`0.5s` trailing silence 即结束。
- 说话跨度 `2.5-6s`：使用基础 `speechEndSilenceSeconds=0.9s`。
- 说话跨度 `6-12s`：`1.8s` trailing silence 才结束。
- 说话跨度 `12s+`：`3.5s` trailing silence 才结束。
- `speechMaxRecordSeconds` 默认提升到 `20s`，仍然作为硬上限。

这里的说话跨度按第一帧命令语音到最后一帧命令语音计算，不把 wake-word lookback 和 trailing silence 算进去。短命令因此可以更快结束，长问题中间停顿时也不容易被误切。

测试语句：

```text
现在几点钟
现在天气怎么样
明天下午四点提醒我去 Costco
```

### 3. 为 audio output 压缩 agent 回复

状态：Done

优先级：高
复杂度：中
风险：低

优化前 agent 仍然按 text chat 风格回答，语音场景下会偏长。例如天气查询失败时，agent 会解释较多背景。这会带来两个问题：

- agent 生成时间更长。
- TTS 输入更长，生成和播放都更慢。

已经按 assistant output mode 注入系统约束，而不是只看 user input mode。也就是说：

- 用户语音输入 + assistant audio 输出：启用 spoken interaction 规则。
- 用户语音输入 + assistant text 输出：保持普通文字回答风格。

当前规则：

```text
For voice turns, optimize for spoken interaction:
- If the user asks a simple factual question, answer directly in one short sentence.
- For simple time questions, give only the local clock time unless the user asks for date, weekday, or timezone.
- If required information is missing, ask one concise clarification question.
- If a tool/action fails, state the user-relevant failure briefly and offer one next step.
- Do not explain internal tool paths, skill loading, or implementation details unless asked.
- For complex questions, start with a concise summary, then provide the useful details.
- If the user asks for detail, depth, or explanation, answer normally.
```

预期收益：

- agent 阶段减少 `1-3s`。
- TTS 生成和播放时长同步减少。

实现位置：

- voice daemon 发送 `output_mode=audio` 或 `output_mode=text`。
- transport 转成 runtime metadata `client_output_mode`。
- context assembly 根据 `Assistant Output Mode: audio` 注入规则。

### 4. OpenAI TTS 改成 streaming playback

状态：Done

优先级：最高
复杂度：中到高
风险：中

旧版 `OpenAITtsClient` 的行为是：

```text
POST /v1/audio/speech
  -> 等完整 response body
  -> 写临时 wav 文件
  -> afplay 播放
```

这导致「TTS 完整生成完」之前完全没有声音。第二轮实测中 TTS 生成约 `5s`。

Phase 2 的目标行为：

```text
POST /v1/audio/speech streaming
  -> 收到 audio chunk
  -> 立即送入播放器
  -> 边生成边播放
```

可选实现：

1. 使用 PCM response format，然后用 PyAudio output stream 播放 chunks。
2. 使用 ffplay 或其它播放器从 stdin 播放流。
3. 如果继续用 `afplay`，通常需要完整文件，无法真正做到边下边播。

当前实现采用 `pcm + PyAudio`：

```text
OpenAI streaming response -> PCM chunks -> PyAudio output stream
```

预期收益：

- 首包音频出来后即可播放。
- 可能将 TTS 对「开始播放」的贡献从 `3-5s` 降到 `0.5-1.5s`。

注意点：

- 需要确认 OpenAI TTS PCM 的 sample rate、sample width、channel layout。
- 需要处理中途 Ctrl-C，确保 output stream 干净关闭。
- 播放期间仍需要保持 daemon 处于 `SPEAKING` 状态，并在播放结束后 drain microphone queue。

OpenAI 文档说明 TTS 的 `pcm` 输出是 raw 24kHz、16-bit signed little-endian samples；nanobot 的 streaming TTS 因此固定用 `response_format=pcm`，并把 chunk 直接写入 PyAudio output stream。`voice.tts.openai.streaming=false` 会回到文件播放 fallback；如果配置里仍是 `responseFormat=pcm`，fallback 会自动用 `wav`，因为 `afplay` 不能可靠播放没有 header 的 raw PCM。

### 5. 复用 HTTP client

状态：Done

优先级：中
复杂度：低到中
风险：低

OpenAI file STT 和 OpenAI TTS client 复用各自的长生命周期 `httpx.AsyncClient`。HTTP client 在第一次真实请求时 lazy 创建，后续轮次复用同一个 connection pool，并在 daemon shutdown 时通过 `close()` / `aclose()` 关闭。

预期收益：

- 减少 DNS、TCP、TLS、HTTP connection setup 开销。
- 对短回复场景可能省下数百毫秒。
- 实现风险低，适合下一步先做。

已处理：

- daemon `finally` 会关闭 STT/TTS clients。
- `close()` 幂等，重复调用不会重复关闭同一个 client。
- client 仍随 daemon 启动配置创建；当前没有 runtime config reload，所以不会出现运行中切换 API key 的问题。

后续观察：

- 看 `stt_request` 和 `tts_generate` 是否稳定下降。

### 6. Agent text streaming into TTS

状态：Planned

优先级：高
复杂度：中到高
风险：中

当前 voice daemon 等 agent 完整文本结束后才调用 TTS：

```text
agent full text -> OpenAI TTS streaming -> speaker
```

下一步可以在 agent 产生第一句可播文本时就开始 TTS：

```text
agent text deltas -> sentence boundary -> TTS streaming -> speaker
```

预期收益：

- 把部分 `agent` 时间和 `tts_generate` 时间重叠。
- 简单问题可能更快开始出声。
- 复杂回答可以先播一句摘要或第一句，然后继续播后续句子。

风险：

- 需要定义 sentence boundary 和 chunking 策略。
- TTS 多次请求可能带来声音连续性问题。
- 如果 agent 后续 tool call 改变答案，需要避免播出过早、不准确的内容。

建议先只对 final assistant text delta 做保守实现：等第一句完整、且没有未完成 tool call 时才开始播。

### 7. Simple factual fast path

状态：Optional

优先级：中
复杂度：中
风险：中

对极少数强确定 intent，可以在 STT 后绕过完整 agent loop。例如：

```text
现在几点钟
现在日期
今天星期几
```

预期收益：

- 直接省掉 `agent` 阶段，当前「现在几点钟」实测约可省 `1.38s`。
- 对非常常见的语音命令体感明显。

风险：

- assistant 行为会分散到 voice daemon 或 router 层，长期维护成本变高。
- intent 覆盖边界容易膨胀。
- 复杂工具调用不适合 fast path。

建议只在指标证明值得时做，并且限制在非常少的 deterministic intent。

### 8. OpenAI STT 改成 realtime transcription

状态：Future

优先级：中
复杂度：高
风险：中

当前 OpenAI STT 是 file-based：

```text
本地录音完成 -> 包成 wav -> 上传 -> 等结果
```

Realtime transcription 可以在用户说话时持续发送 audio，并接收 transcript deltas。这样可以减少「说完后才开始 STT」的等待。

目标行为：

```text
wake detected
  -> audio chunks stream to realtime transcription
  -> partial transcript available while user is speaking
  -> final transcript triggers agent
```

预期收益：

- STT 阶段整体延迟更低。
- 可以在 UI 或 debug log 中看到 partial transcript。

风险：

- 需要维护 WebSocket realtime session。
- 需要处理 turn detection 和本地 wake word/listening state 的边界。
- 如果后续还要支持 barge-in，复杂度会进一步上升。

### 9. Speech-to-speech realtime architecture

状态：Future / Long-term

优先级：长期
复杂度：高
风险：高

如果目标是接近 Siri/ChatGPT Voice 的交互体验，最终可能需要考虑 realtime speech-to-speech，而不是显式串联：

```text
STT -> text agent -> TTS
```

speech-to-speech 的优势：

- 更低 first-audio latency。
- 更自然的 turn-taking。
- 更容易支持 interrupt/barge-in。

但它和当前 nanobot 的 text agent 架构差异较大，需要重新设计：

- 如何复用现有 tools。
- 如何保留 session transcript。
- 如何让 realtime model 调用 nanobot tools。
- 如何处理 memory、reference search、approval 和 debug trace。

短期不建议直接切换。

## 推荐实施顺序

### Phase 1：可观测性和低风险 prompt 优化

状态：Done

1. 增加 latency breakdown log。
2. 给 audio output 加 spoken interaction 规则。
3. 给简单时间问题加短答规则。

已完成结果：

- 每轮 voice turn 会打印 latency breakdown。
- audio 输出下，简单事实问题会更短。
- 「现在几点钟」已经从全日期/时区回答收敛为本地钟点。

### Phase 2：Streaming TTS

状态：Done

1. 给 `VoiceTtsClient` 增加 streaming playback implementation，接口仍保持 `speak(text) -> TtsTiming`。
2. `OpenAITtsClient` 改为 streaming request。
3. 使用 PyAudio output stream 播放 OpenAI PCM chunks。
4. 增加 TTS first-audio latency log。

已完成结果：

- 显著降低「agent 文字结束」到「听到声音」的等待。
- 早期 TTS 需要等完整音频生成，天气轮约 `5s` 才开始播放。
- streaming 后，时间查询轮 `tts_generate=1.39s`，`totalToAudio=6.02s`。

### Phase 3：低风险继续优化

状态：Done

1. 复用 OpenAI STT/TTS HTTP client。
2. 继续观测 `stt_request` 和 `tts_generate` 是否下降。
3. 继续观测 adaptive endpointing 的 `speechSpan`、`endpointSilence` 和 `trailingSilence`。

目标：

- 用较小改动减少连接开销。
- 保持录音切片稳定，不牺牲停顿体验。

### Phase 4：Agent text streaming into TTS

状态：Planned

1. 从 agent streaming delta 中提取第一句可播文本。
2. 第一句稳定后启动 TTS streaming。
3. 后续文本按句子继续排队播放。

目标：

- 重叠 `agent` 和 `tts_generate` 时间。
- 降低 `totalToAudio`，尤其是复杂问题的开始出声时间。

### Phase 5：Realtime STT

状态：Future

1. 新增 `OpenAIRealtimeSttClient`。
2. 保留 current `OpenAIFileSttClient` 作为稳定 fallback。
3. 配置切换：

```json
{
  "voice": {
    "sttProvider": "openai_realtime"
  }
}
```

目标：

- 降低 STT final latency。
- 为后续 partial transcript 和 barge-in 打基础。

## 当前建议默认参数

保守版：

```json
{
  "voice": {
    "openai": {
      "speechStartTimeoutSeconds": 2.0,
      "speechMinActiveSeconds": 0.25,
      "speechEndSilenceSeconds": 0.9,
      "speechMinRecordSeconds": 1.2,
      "speechMaxRecordSeconds": 20.0,
      "adaptiveEndpointing": true,
      "shortSpeechSeconds": 2.5,
      "shortEndSilenceSeconds": 0.5,
      "mediumSpeechSeconds": 6.0,
      "longEndSilenceSeconds": 1.8,
      "veryLongSpeechSeconds": 12.0,
      "veryLongEndSilenceSeconds": 3.5
    },
    "tts": {
      "enabled": true,
      "provider": "openai",
      "openai": {
        "model": "gpt-4o-mini-tts",
        "voice": "marin",
        "streaming": true,
        "responseFormat": "pcm",
        "volume": 1.0
      }
    }
  }
}
```

激进版：

```json
{
  "voice": {
    "openai": {
      "speechEndSilenceSeconds": 0.5,
      "speechMinRecordSeconds": 0.8
    }
  }
}
```

激进版只建议短时间 A/B test，不建议直接作为默认配置。

## Debug checklist

每次优化后记录以下内容：

```text
utterance:
wake score:
debug wav:
transcript:
agent response length:
stt total latency:
stt capture latency:
stt request latency:
speech span:
endpoint silence threshold:
actual trailing silence:
agent latency:
tts first chunk latency:
tts playback latency:
total to first audio chunk:
total turn time:
user chars:
assistant chars:
```

建议用固定语句测试：

```text
现在几点钟
现在天气怎么样
明天下午四点提醒我去 Costco
帮我发一封 email 给 Wenjie
```

## 结论

早期 `10-12s` 的延迟主要来自串行 pipeline，而不是单点故障。已经完成的主要优化是：

1. latency breakdown log
2. audio output 回复压缩
3. OpenAI TTS streaming playback
4. adaptive STT endpointing
5. HTTP client reuse

最新实测中，`totalToAudio` 已经降到约 `6s`。接下来最值得做的是：

1. agent text streaming into TTS
2. OpenAI realtime STT
3. speech-to-speech realtime architecture

其中 agent text streaming into TTS 可能带来更明显的体感收益，但需要更谨慎地处理 tool call、句子边界和播放队列。
