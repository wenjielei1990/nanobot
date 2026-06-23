"""Deepgram streaming STT client."""

from __future__ import annotations

import asyncio
import json
import time
from urllib.parse import urlencode

import websockets
from loguru import logger

_DEEPGRAM_WS_URL = "wss://api.deepgram.com/v1/listen"


class DeepgramStreamingClient:
    """Stream PCM audio to Deepgram and return the final transcription."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "nova-3",
        language: str = "zh",
        endpointing_ms: int = 800,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._language = language
        self._endpointing_ms = endpointing_ms
        self.last_timing: dict[str, float] = {}

    def _url(self) -> str:
        params = {
            "model": self._model,
            "language": self._language,
            "punctuate": "true",
            "smart_format": "true",
            "interim_results": "true",
            "endpointing": str(self._endpointing_ms),
            "encoding": "linear16",
            "sample_rate": "16000",
            "channels": "1",
        }
        return f"{_DEEPGRAM_WS_URL}?{urlencode(params)}"

    async def transcribe(self, audio_queue: asyncio.Queue[bytes | None]) -> str:
        """Stream audio from queue and return the speech_final transcript.

        Caller puts raw PCM bytes chunks into audio_queue.
        Put None to signal end of stream early; otherwise the connection
        closes when speech_final is received.
        """
        started_at = time.monotonic()
        self.last_timing = {}
        headers = {"Authorization": f"Token {self._api_key}"}
        transcript = ""

        async with websockets.connect(self._url(), additional_headers=headers) as ws:

            async def _send() -> None:
                while True:
                    chunk = await audio_queue.get()
                    if chunk is None:
                        try:
                            await ws.send(json.dumps({"type": "CloseStream"}))
                        except Exception:
                            pass
                        return
                    await ws.send(chunk)

            send_task = asyncio.create_task(_send())
            try:
                async for raw in ws:
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        continue

                    if data.get("type") != "Results":
                        continue

                    alternatives = data.get("channel", {}).get("alternatives", [])
                    if not alternatives:
                        continue

                    text = alternatives[0].get("transcript", "").strip()
                    if text:
                        logger.debug(
                            "Deepgram transcript: final={} speech_final={} text={}",
                            data.get("is_final"),
                            data.get("speech_final"),
                            text,
                        )
                    if data.get("speech_final") and text:
                        transcript = text
                        break
            finally:
                send_task.cancel()
                try:
                    await send_task
                except asyncio.CancelledError:
                    pass

        completed_at = time.monotonic()
        self.last_timing = {
            "capture_seconds": completed_at - started_at,
            "request_seconds": 0.0,
            "total_seconds": completed_at - started_at,
            "audio_seconds": 0.0,
        }
        return transcript

    async def close(self) -> None:
        """Release long-lived resources held by this client."""
        return None
