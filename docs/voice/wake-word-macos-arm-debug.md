# Wake Word Detection on macOS ARM — Debug Notes

## 症状

使用 openwakeword 的 `hey_jarvis_v0.1` 模型做实时唤醒词检测，所有输入音频的分数始终在 `1e-05` 量级，无论说多少次 "Hey Jarvis" 都无法触发。

---

## 排查过程

### 1. 音频输入问题

初始 rms 接近 0，排查发现两个原因：

- **macOS 麦克风权限**：Terminal 需要在 系统设置 → 隐私与安全性 → 麦克风 中授权。
- **PyAudio 默认设备选错**：调试过程中曾出现 rms=0 的情况，是 DJI MIC MINI 无线连接未配对导致，重新配对后直接以 16kHz 打开即可正常工作，无需下采样。

### 2. 排除 pipeline 各阶段

解决音频输入后分数依然为零，逐层验证：

| 阶段 | 验证方法 | 结论 |
|------|----------|------|
| mel spectrogram 模型 | 检查输出值域（静音=-100，语音=30~100 dB） | ✅ 正常 |
| embedding 模型 | 对比静音/噪音的 embedding L2 距离（≈59） | ✅ 有响应 |
| 唤醒词 ONNX 模型 | 用随机 embedding 直接调用，得分 0.0005~0.998 | ✅ 模型本身正常 |
| 真实音频 embedding → 唤醒词模型 | 所有切片得分恒为 `1.5e-05` | ❌ 偏差 |

关键观察：真实音频经 embedding 后所有 16-frame 窗口得分完全一致，与音频内容无关，表明 embedding 落在了模型的"死区"。

### 3. 根本原因

openwakeword 的 mel + embedding pipeline 支持两种推理后端：

- **TFLite**（原生训练后端）
- **ONNX**（备用，有精度补偿）

代码中的补偿 transform：

```python
# openwakeword/utils.py
melspec_transform = lambda x: x/10 + 2
```

注释明确说明这是为了让 ONNX 输出近似 TFLite 的数值分布，但补偿不完整。唤醒词分类器是用 TFLite embedding 训练的，ONNX 产出的 embedding 有系统性偏差，导致所有音频的得分趋近于零。

对比实验：

```
ONNX  inference → max score: 0.000015
TFLite inference → max score: 0.998501
```

---

## 解决方案

### 当前方案：Python 3.12 + tensorflow-macos 独立环境

`tflite-runtime` 不支持 macOS ARM64，但 `tensorflow-macos` 支持 Python 3.12 并内置 TFLite interpreter。

nanobot 主服务可以继续使用项目自己的 `.venv` 和较新的依赖版本；voice daemon 单独使用 Python 3.12 venv。不要在 voice venv 里执行 `pip install -e .` 或 `uv pip install -e .`，否则主项目依赖可能把 `numpy` 升到 2.x。voice daemon 运行时通过 `PYTHONPATH` 指向当前源码树即可。

**创建环境：**

```bash
uv python install 3.12
uv venv --python 3.12 ~/.nanobot/voice-venv

uv pip install --python ~/.nanobot/voice-venv/bin/python \
    "tensorflow-macos>=2.13" \
    "openwakeword>=0.6.0" \
    "pyaudio>=0.2.14" \
    "numpy>=1.26,<2" \
    "loguru>=0.7.3,<1.0.0" \
    "pydantic>=2.12.0,<3.0.0" \
    "pydantic-settings>=2.12.0,<3.0.0" \
    "httpx>=0.28.0,<1.0.0" \
    "websockets>=16.0,<17.0"
```

**创建 tflite_runtime 兼容垫片**（openwakeword 通过此路径 import TFLite）：

```bash
SITE=$(~/.nanobot/voice-venv/bin/python -c "import site; print(site.getsitepackages()[0])")
mkdir -p "$SITE/tflite_runtime"
echo "" > "$SITE/tflite_runtime/__init__.py"
cat > "$SITE/tflite_runtime/interpreter.py" << 'EOF'
from tensorflow.lite.python.interpreter import Interpreter
from tensorflow.lite.python.interpreter import load_delegate
EOF
```

**下载模型文件**：

```bash
~/.nanobot/voice-venv/bin/python -c \
    "import openwakeword; openwakeword.utils.download_models()"
```

**实时检测脚本：**

```python
import numpy as np
import pyaudio
from openwakeword.model import Model

RATE = 16000
FRAME = 1280

model = Model(wakeword_models=["hey_jarvis_v0.1"], inference_framework="tflite")
key = list(model.models.keys())[0]

pa = pyaudio.PyAudio()
stream = pa.open(rate=RATE, channels=1, format=pyaudio.paInt16,
                 input=True, frames_per_buffer=FRAME)

while True:
    data = stream.read(FRAME, exception_on_overflow=False)
    pcm = np.frombuffer(data, dtype=np.int16)
    score = float(model.predict(pcm).get(key, 0.0))
    if score >= 0.5:
        print(f"DETECTED: {score:.3f}")
```

**运行 nanobot voice daemon：**

先启动主服务。如果使用仓库里的 dev 脚本，WebSocket server 是 `127.0.0.1:18791`：

```bash
bash scripts/dev-up.sh
```

然后配置 `~/.nanobot/config.json`。

如果使用 OpenAI STT，由 voice daemon 本地做切片后把完整 wav 发给 `/audio/transcriptions`：

```json
{
  "providers": {
    "openai": {
      "apiKey": "YOUR_OPENAI_KEY"
    }
  },
  "voice": {
    "sttProvider": "openai",
    "nanobotWsUrl": "ws://127.0.0.1:18791",
    "sessionKey": "voice:main",
    "location": "YOUR_CITY, YOUR_REGION",
    "wakeCooldownSeconds": 3.0,
    "lookbackSeconds": 0.2,
    "tts": {
      "enabled": false,
      "provider": "openai",
      "macosSay": {
        "voice": "",
        "rate": null
      },
      "openai": {
        "model": "gpt-4o-mini-tts",
        "voice": "marin",
        "instructions": "Speak naturally in Mandarin Chinese. When the text contains English words, product names, or place names, pronounce them clearly in English without over-emphasizing the language switch.",
        "streaming": true,
        "responseFormat": "pcm",
        "volume": 1.0
      }
    },
    "openai": {
      "model": "gpt-4o-mini-transcribe-2025-12-15",
      "language": "zh",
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
    }
  }
}
```

voice daemon 每轮会自动带上 `client_ts`、本机 timezone 和 `input_mode=voice`。如果希望 agent 知道稳定地点，配置 `voice.location`。OpenAI STT 默认启用 adaptive endpointing：短命令允许较短停顿结束，长句允许更长停顿，避免一刀切调小 `speechEndSilenceSeconds` 后误截断。

如果要让 agent 回复通过本机扬声器播出来，把 `voice.tts.enabled` 改成 `true`。`provider: "openai"` 默认会调用 OpenAI TTS streaming，把 raw PCM 音频 chunk 直接送进 PyAudio 输出流，所以不用等完整音频生成完才开始播放；`voice.tts.openai.volume` 可以单独控制 nanobot 播放音量，不会改系统音量。如果某台机器 streaming 播放有问题，可以把 `voice.tts.openai.streaming` 设成 `false`，并使用 `wav` 这类 `afplay` 可播放的 `responseFormat`。`provider: "macos_say"` 仍然可以使用本机 macOS `say`。

如果继续使用 Deepgram streaming STT：

```json
{
  "voice": {
    "sttProvider": "deepgram",
    "nanobotWsUrl": "ws://127.0.0.1:18791",
    "sessionKey": "voice:main",
    "location": "YOUR_CITY, YOUR_REGION",
    "lookbackSeconds": 0.5,
    "deepgram": {
      "apiKey": "YOUR_DEEPGRAM_KEY",
      "model": "nova-3",
      "language": "zh",
      "endpointingMs": 300
    }
  }
}
```

实测中，`Hi Jarvis` + 中文命令这类输入用 `language=multi` 反而容易把中文误判成其他语言；如果命令主体是中文，优先使用 `"voice.deepgram.language": "zh"`。只有命令内容本身经常中英混说时，再尝试 `"multi"`。

最后从仓库根目录启动 voice daemon：

```bash
cd /path/to/nanobot
PYTHONPATH="$PWD" ~/.nanobot/voice-venv/bin/python -m nanobot.voice.daemon
```

如果使用 `nanobot serve --port 18790` 而不是 `scripts/dev-up.sh`，则把 `nanobotWsUrl` 改成 `ws://127.0.0.1:18790`。

### 长期方案

**方案 A：独立 voice daemon**
主项目（Python 3.13）启动一个 Python 3.12 子进程跑 voice daemon，通过 socket 或 pipe 通信，检测到唤醒词时发送事件。

**方案 B：训练原生 ONNX 分类器**
收集正样本（自己说唤醒词的录音），用 ONNX embedding pipeline 提取 96 维特征，重训最后一层分类器并导出为 ONNX。这样分类器和 embedding 后端对齐，可以在 Python 3.13 下直接使用。

---

## 环境信息

- macOS ARM64 (Apple Silicon)
- Python 3.13（主项目），Python 3.12（voice 环境）
- openwakeword 0.x，tensorflow-macos 2.16.2
- 麦克风：DJI MIC MINI（原生 48kHz，需下采样）
