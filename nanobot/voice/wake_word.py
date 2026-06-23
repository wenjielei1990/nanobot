"""OpenWakeWord-based wake word detector."""

from __future__ import annotations

import numpy as np

FRAME_LENGTH = 1280  # 80ms at 16kHz
SAMPLE_RATE = 16000

# Map short names to versioned model names
_BUILTIN_MODELS: dict[str, str] = {
    "hey_jarvis": "hey_jarvis_v0.1",
    "hey_mycroft": "hey_mycroft_v0.1",
    "hey_rhasspy": "hey_rhasspy_v0.1",
    "alexa": "alexa_v0.1",
    "timer": "timer_v0.1",
    "weather": "weather_v0.1",
}


class WakeWordDetector:
    """Wake word detector backed by OpenWakeWord (no API key required).

    Built-in keywords: hey_jarvis, alexa, hey_mycroft, hey_rhasspy.
    Custom ONNX models can be loaded via keyword_path.
    """

    def __init__(
        self,
        *,
        keyword: str = "hey_jarvis",
        keyword_path: str | None = None,
        threshold: float = 0.5,
    ) -> None:
        try:
            from openwakeword.model import Model
            from openwakeword.utils import download_models
        except ImportError as exc:
            raise ImportError(
                "openwakeword is required for wake word detection. "
                "Install with: uv add openwakeword"
            ) from exc

        if keyword_path:
            model_name = keyword_path
        else:
            # Resolve short name → versioned name, download if needed
            model_name = _BUILTIN_MODELS.get(keyword, keyword)
            download_models(model_names=[model_name])

        self._model = Model(wakeword_models=[model_name], inference_framework="tflite")
        self._key = list(self._model.models.keys())[0]
        self._threshold = threshold
        self._last_score = 0.0

    @property
    def frame_length(self) -> int:
        return FRAME_LENGTH

    @property
    def sample_rate(self) -> int:
        return SAMPLE_RATE

    @property
    def last_score(self) -> float:
        """Return the most recent wake-word confidence score."""
        return self._last_score

    def process(self, pcm: np.ndarray) -> bool:
        """Return True if wake word confidence exceeds threshold."""
        prediction = self._model.predict(pcm)
        self._last_score = float(prediction.get(self._key, 0.0))
        return self._last_score >= self._threshold

    def reset(self) -> None:
        """Clear OpenWakeWord's internal prediction and audio feature buffers."""
        self._last_score = 0.0
        self._model.reset()

    def delete(self) -> None:
        pass

    def __enter__(self) -> "WakeWordDetector":
        return self

    def __exit__(self, *_: object) -> None:
        self.delete()
