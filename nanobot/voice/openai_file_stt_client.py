"""OpenAI file-based STT client with lightweight local voice slicing."""

from __future__ import annotations

import asyncio
import io
import os
import time
import wave

import numpy as np
from loguru import logger

_OPENAI_TRANSCRIPTIONS_URL = "https://api.openai.com/v1/audio/transcriptions"


class OpenAIFileSttClient:
    """Record one local utterance and transcribe it with OpenAI.

    The wake-word daemon already owns microphone capture, so this client consumes
    raw 16-bit mono PCM chunks from an asyncio queue. Unlike the Deepgram client,
    it does not stream partial transcripts to a remote service. It first records
    until local silence detection believes the user has stopped speaking, then
    wraps the captured PCM as an in-memory wav and sends one transcription request.
    """

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        language: str,
        prompt: str,
        temperature: float,
        sample_rate: int,
        speech_rms_threshold: float,
        speech_start_timeout_seconds: float,
        speech_min_active_seconds: float,
        speech_end_silence_seconds: float,
        speech_min_record_seconds: float,
        speech_max_record_seconds: float,
        ignore_initial_seconds: float = 0.0,
    ) -> None:
        """Configure OpenAI STT and the local utterance slicing thresholds.

        ``ignore_initial_seconds`` is normally the wake-word lookback window. The
        captured audio may include the tail of the wake phrase, so the local VAD
        ignores that initial region when deciding whether command speech started.
        The bytes are still included in the upload to avoid clipping one-shot
        commands that begin immediately after the wake word.
        """
        self._api_key = api_key
        self._model = model
        self._language = language
        self._prompt = prompt
        self._temperature = temperature
        self._sample_rate = sample_rate
        self._speech_rms_threshold = speech_rms_threshold
        self._speech_start_timeout_seconds = speech_start_timeout_seconds
        self._speech_min_active_seconds = speech_min_active_seconds
        self._speech_end_silence_seconds = speech_end_silence_seconds
        self._speech_min_record_seconds = speech_min_record_seconds
        self._speech_max_record_seconds = speech_max_record_seconds
        self._ignore_initial_seconds = ignore_initial_seconds
        self.last_timing: dict[str, float] = {}

    async def transcribe(self, audio_queue: asyncio.Queue[bytes | None]) -> str:
        """Consume one voice turn from ``audio_queue`` and return final text.

        The daemon feeds raw PCM chunks and sends ``None`` only when the turn is
        cancelled or shutting down. On a normal turn this method stops itself once
        trailing silence is observed, then performs the OpenAI transcription call.
        """
        started_at = time.monotonic()
        self.last_timing = {}
        chunks = await self._record_until_silence(audio_queue)
        captured_at = time.monotonic()
        if not chunks:
            self.last_timing = {
                "capture_seconds": captured_at - started_at,
                "request_seconds": 0.0,
                "total_seconds": captured_at - started_at,
                "audio_seconds": 0.0,
            }
            return ""

        raw = b"".join(chunks)
        if not raw:
            self.last_timing = {
                "capture_seconds": captured_at - started_at,
                "request_seconds": 0.0,
                "total_seconds": captured_at - started_at,
                "audio_seconds": 0.0,
            }
            return ""

        duration = self._pcm_duration(raw)
        rms = self._pcm_rms(raw)
        logger.info(
            "OpenAI STT slice captured ({:.2f}s, rms={:.1f}, model={})",
            duration,
            rms,
            self._model,
        )
        transcript = await self._transcribe_raw_pcm(raw)
        completed_at = time.monotonic()
        self.last_timing = {
            "capture_seconds": captured_at - started_at,
            "request_seconds": completed_at - captured_at,
            "total_seconds": completed_at - started_at,
            "audio_seconds": duration,
        }
        return transcript

    async def _record_until_silence(
        self, audio_queue: asyncio.Queue[bytes | None]
    ) -> list[bytes]:
        """Collect PCM chunks until speech is followed by enough silence.

        The local detector is intentionally simple: it treats a frame as speech
        when its RMS energy crosses ``speech_rms_threshold``. Once speech has
        been seen, consecutive below-threshold frames accumulate toward
        ``speech_end_silence_seconds``. If no speech starts within
        ``speech_start_timeout_seconds``, the slice is abandoned without calling
        OpenAI. ``speech_min_active_seconds`` filters out single-frame noise
        spikes, ``speech_min_record_seconds`` prevents extremely short accidental
        slices, and ``speech_max_record_seconds`` guarantees the client
        eventually returns even in a noisy room.
        """
        chunks: list[bytes] = []
        duration = 0.0
        speech_seconds = 0.0
        silent_after_speech = 0.0
        speech_seen = False

        while duration < self._speech_max_record_seconds:
            chunk = await audio_queue.get()
            if chunk is None:
                break

            chunks.append(chunk)
            frame_seconds = self._pcm_duration(chunk)
            duration += frame_seconds

            # Do not let wake-word lookback audio decide whether command speech
            # has started, but keep it in the final audio sent to OpenAI.
            if duration <= self._ignore_initial_seconds:
                continue

            rms = self._pcm_rms(chunk)
            if rms >= self._speech_rms_threshold:
                speech_seen = True
                speech_seconds += frame_seconds
                silent_after_speech = 0.0
            elif speech_seen:
                silent_after_speech += frame_seconds
            elif (
                duration
                >= self._ignore_initial_seconds + self._speech_start_timeout_seconds
            ):
                logger.debug(
                    "OpenAI STT slice abandoned after {:.2f}s without speech",
                    duration,
                )
                return []

            # Stop only after real speech, a minimum slice length, and trailing
            # silence. This avoids uploading just wake-word tail or room noise.
            if (
                speech_seen
                and speech_seconds >= self._speech_min_active_seconds
                and duration >= self._speech_min_record_seconds
                and silent_after_speech >= self._speech_end_silence_seconds
            ):
                break

        if not speech_seen:
            logger.debug(
                "OpenAI STT slice reached {:.2f}s without crossing rms threshold {}",
                duration,
                self._speech_rms_threshold,
            )
            return []
        if speech_seconds < self._speech_min_active_seconds:
            logger.debug(
                "OpenAI STT slice ignored: only {:.2f}s active speech below {:.2f}s minimum",
                speech_seconds,
                self._speech_min_active_seconds,
            )
            return []
        return chunks

    async def _transcribe_raw_pcm(self, raw: bytes) -> str:
        """Send raw PCM as a wav file to OpenAI's transcription endpoint."""
        api_key = self._api_key or os.environ.get("OPENAI_API_KEY", "")
        if not api_key:
            raise RuntimeError(
                "OpenAI API key is required for voice STT. Set providers.openai.apiKey, "
                "voice.openai.apiKey, or OPENAI_API_KEY."
            )

        wav_bytes = self._wav_bytes(raw)
        data: dict[str, str] = {
            "model": self._model,
            "temperature": str(self._temperature),
        }
        if self._language:
            data["language"] = self._language
        if self._prompt:
            data["prompt"] = self._prompt

        files = {"file": ("voice-turn.wav", wav_bytes, "audio/wav")}

        import httpx

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                _OPENAI_TRANSCRIPTIONS_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                data=data,
                files=files,
            )
            resp.raise_for_status()

        text = resp.json().get("text", "").strip()
        logger.debug("OpenAI transcript: {}", text)
        return text

    def _wav_bytes(self, raw: bytes) -> bytes:
        """Wrap raw 16-bit mono PCM bytes in a minimal wav container."""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self._sample_rate)
            wav.writeframes(raw)
        return buf.getvalue()

    def _pcm_duration(self, raw: bytes) -> float:
        """Return the duration of 16-bit mono PCM audio in seconds."""
        if not self._sample_rate:
            return 0.0
        return len(raw) / 2 / self._sample_rate

    @staticmethod
    def _pcm_rms(raw: bytes) -> float:
        """Return RMS amplitude for one PCM chunk as a rough speech-energy proxy."""
        if not raw:
            return 0.0
        pcm = np.frombuffer(raw, dtype=np.int16)
        if len(pcm) == 0:
            return 0.0
        return float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2)))
