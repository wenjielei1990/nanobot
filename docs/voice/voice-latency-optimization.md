# Voice Latency Optimization

## 背景

当前 voice daemon 已经跑通：

```text
wake word -> STT -> nanobot agent -> TTS -> speaker
```

现阶段的实现是明确分段的 chained voice pipeline。它的优点是结构清晰、容易 debug、可以复用现有 text agent 和 WebSocket session；缺点是每个阶段基本串行，所以端到端延迟会累加。

一次实测日志中，用户问「现在天气怎么样？」的链路大约是：

```text
15:23:23.094 wake detected
15:23:26.209 STT local slice captured
15:23:27.335 OpenAI STT returned transcript
15:23:30.337 agent response completed, OpenAI TTS started
15:23:35.337 TTS audio generated, afplay playback started
```

从唤醒触发到开始播放，约 `12.24s`。

## 当前延迟分解

| 阶段 | 估算耗时 | 当前行为 |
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

因此当前瓶颈不是单一模块，而是以下几个等待串在一起：

```text
录完整句话
  -> STT 完整返回
  -> agent 完整回复
  -> TTS 完整生成
  -> 才开始播放
```

## 优化目标

短期目标：

- 保持现有 text agent 架构。
- 不重写 voice daemon 的整体状态机。
- 将开始播放延迟从 `10-12s` 级别压到 `5-7s` 左右。

中长期目标：

- 支持 streaming TTS，先生成先播放。
- 支持 realtime STT，减少「说完后才上传」的等待。
- 需要时评估 speech-to-speech realtime architecture。

## 优化方向

### 1. 增加 latency breakdown 日志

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

最终打印类似：

```text
[voice] latency: capture=3.12s stt=1.13s agent=3.00s tts_generate=5.00s total_to_audio=12.24s total_turn=...
```

这样可以在调参数或换 provider 后直接比较效果。

### 2. 调短本地 STT 断句等待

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

建议先只在简单命令场景测试，例如：

```text
现在几点钟
现在天气怎么样
明天下午四点提醒我去 Costco
```

### 3. 为 voice channel 压缩 agent 回复

优先级：高
复杂度：中
风险：低

当前 agent 仍然按 text chat 风格回答，语音场景下会偏长。例如天气查询失败时，agent 会解释较多背景。这会带来两个问题：

- agent 生成时间更长。
- TTS 输入更长，生成和播放都更慢。

建议给 voice input 加一层系统约束：

```text
For voice turns, answer in 1 short sentence by default.
Do not explain internal tool availability unless necessary.
For failures, state the failure briefly and ask one concise follow-up question.
```

预期收益：

- agent 阶段减少 `1-3s`。
- TTS 生成和播放时长同步减少。

实现位置可以考虑：

- 在 voice daemon 发送 WebSocket message 时加 metadata，例如 `input_mode=voice` 已经存在。
- 在 agent context assembly 或 prompt assembly 中根据 `input_mode=voice` 注入简短回复规则。

### 4. OpenAI TTS 改成 streaming playback

优先级：最高
复杂度：中到高
风险：中

当前 `OpenAITtsClient` 的行为是：

```text
POST /v1/audio/speech
  -> 等完整 response body
  -> 写临时 wav 文件
  -> afplay 播放
```

这导致「TTS 完整生成完」之前完全没有声音。第二轮实测中 TTS 生成约 `5s`。

目标行为：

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

推荐方向是 `pcm + PyAudio`：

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

### 5. OpenAI STT 改成 realtime transcription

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

### 6. Speech-to-speech realtime architecture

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

### Phase 1：可观测性和低风险调参

1. 增加 latency breakdown log。
2. 调短 `speechEndSilenceSeconds` 和 `speechMinRecordSeconds`。
3. 给 voice channel 加简短回复规则。

目标：

- 明确每轮瓶颈。
- 在不改架构的情况下减少 `1-4s`。

### Phase 2：Streaming TTS

1. 给 `VoiceTtsClient` 增加 streaming playback implementation，接口仍保持 `speak(text) -> None`。
2. `OpenAITtsClient` 改为 streaming request。
3. 使用 PyAudio output stream 或 stdin-capable player 播放 chunks。
4. 增加 TTS first-audio latency log。

目标：

- 显著降低「agent 文字结束」到「听到声音」的等待。

### Phase 3：Realtime STT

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
      "speechEndSilenceSeconds": 0.7,
      "speechMinRecordSeconds": 1.0,
      "speechMaxRecordSeconds": 8.0
    },
    "tts": {
      "enabled": true,
      "provider": "openai",
      "openai": {
        "model": "gpt-4o-mini-tts",
        "voice": "marin",
        "responseFormat": "wav",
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

## Debug checklist

每次优化后记录以下内容：

```text
utterance:
wake score:
debug wav:
transcript:
agent response length:
capture latency:
stt latency:
agent latency:
tts first-audio latency:
tts full playback latency:
total to first audio:
total turn time:
```

建议用固定语句测试：

```text
现在几点钟
现在天气怎么样
明天下午四点提醒我去 Costco
帮我发一封 email 给 Wenjie
```

## 结论

当前 `10-12s` 的延迟主要来自串行 pipeline，而不是单点故障。最值得优先做的是：

1. latency breakdown log
2. voice 回复压缩
3. OpenAI TTS streaming playback

这三项不需要推翻现有 agent 架构，但能覆盖当前最明显的等待时间。
