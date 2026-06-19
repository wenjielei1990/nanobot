# 语音输入设计

## 目标

在 WebUI（port 8765）的 composer 区域加麦克风按钮，用户录音后自动转写，文字填入输入框，用户确认后发送给 agent。不做独立 CLI 命令。

**v1 不做**：TTS 语音输出、唤醒词、说话人识别、VAD 切分、流式转写。

---

## 用户交互流程

```
1. 点击 🎙 按钮
   → 按钮变红 + pulse 动画，提示"录音中"

2. 用户说话（浏览器 MediaRecorder 录音）

3. 再次点击按钮（停止）
   → 按钮变 spinner，提示"转写中…"

4. 音频 POST 到 /voice/transcribe
   → webui_server 调用 STT，返回 {text: "..."}

5. 转写文字填入 composer 输入框
   → 用户 review 后手动点 Send
```

转写结果不自动发送，先落到输入框供用户编辑确认。

---

## 架构

```
浏览器
┌─────────────────────────────────────────────┐
│  composer                                   │
│  ┌──────────────────────────────────────┐   │
│  │  textarea                            │   │
│  └──────────────────────────────────────┘   │
│  [Attach image]  [🎙]  [Send]               │
└──────────────────────┬──────────────────────┘
                       │ POST /debug/transcribe
                       │ Content-Type: audio/webm
                       ▼
        webui_server.py (port 8765)
┌─────────────────────────────────────────────┐
│  POST /debug/transcribe                     │
│  → 写临时文件                                │
│  POST /voice/transcribe                     │
│  → nanobot.voice.stt.transcribe()           │
│  → {"text": "转写结果"}                     │
└─────────────────────────────────────────────┘
```

---

## 前端变更

### index.html

在 `composer-actions` 加麦克风按钮（Attach image 和 Send 之间）：

```html
<button id="voice-btn" class="button button-subtle icon-button"
        type="button" title="Voice input" aria-label="Voice input">
  <!-- 麦克风 SVG 图标 -->
</button>
```

### app.js — VoiceRecorder 状态机

```
IDLE ──点击──→ RECORDING（MediaRecorder 启动，采集音频）
RECORDING ──点击──→ TRANSCRIBING（停止录音，POST 音频）
TRANSCRIBING ──响应──→ IDLE（文字填入 textarea）
任意状态 ──出错──→ IDLE（toast 提示）
```

使用浏览器原生 `MediaRecorder` API，无需第三方库：

```javascript
const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
const recorder = new MediaRecorder(stream);
// 收集 chunks → 停止时合成 Blob → POST 到 /debug/transcribe
```

录音上限：60 秒（超时自动停止）。

### styles.css

```css
#voice-btn.recording  { background: #ef4444; color: white; }  /* 录音中：红色 */
#voice-btn.transcribing { opacity: 0.5; pointer-events: none; } /* 转写中：禁用 */
```

---

## 后端变更（webui_server.py）

新增 `POST /voice/transcribe`：

- 接收音频 body（`audio/webm`、`audio/mp4`、`audio/wav` 等）
- 写入临时文件，转写完成后删除
- 调用 `nanobot.voice.stt.transcribe()`
- 返回 `{"text": "转写结果"}`

大小限制：25MB（对齐 OpenAI Whisper API）。

---

## STT 后端（nanobot/voice/stt.py）

### openai（默认）

- `POST https://api.openai.com/v1/audio/transcriptions`，model `whisper-1`
- API key 读 `config.providers.openai.api_key` 或环境变量 `OPENAI_API_KEY`
- 支持 webm / mp4 / wav / mp3 等格式，25MB 上限

### local

- 使用 `faster-whisper`（需用户 `pip install faster-whisper`）
- 完全离线，无 API 费用
- 默认模型 `base`，可升级到 `large-v3`

STT provider 通过 nanobot config 配置，webui_server 启动时读取。

---

## 错误处理

| 场景 | 前端表现 |
|---|---|
| 用户拒绝麦克风权限 | toast："麦克风权限被拒绝" |
| 录音内容为空 | toast："未录到音频" |
| 转写 API 失败 | toast：错误详情，输入框不变 |
| 音频无内容 / 静音 | toast："未识别到内容" |
| 超过 60 秒 | 自动停止并转写 |

---

## 文件变更清单

| 文件 | 变更 |
|---|---|
| `webui/index.html` | 新增麦克风按钮 |
| `webui/app.js` | 新增 VoiceRecorder 逻辑 |
| `webui/styles.css` | 新增按钮状态样式 |
| `nanobot/webui_server.py` | 新增 `POST /debug/transcribe` |
| `nanobot/voice/__init__.py` | 新建（空） |
| `nanobot/voice/stt.py` | 新建，STT 抽象 + openai/local 两种实现 |

---

## 依赖

| 依赖 | 用途 | 是否必须 |
|---|---|---|
| `httpx` | OpenAI Whisper API 调用 | openai 后端必须（已有） |
| `faster-whisper` | 本地 STT | local 后端必须，按需安装 |

浏览器端无额外依赖，`MediaRecorder` 是 Web 标准 API。

---

## 设计决策

| 问题 | 决策 |
|---|---|
| 默认 STT provider | **openai**（用 config 里的 openai api key） |
| 语言选择 | **v1 自动检测**，不做 UI 下拉；适用于普通话为主、夹杂英文的场景 |
| 录音上限 | **60 秒**，暂时够用 |
