"""Voice daemon: wake word → STT → nanobot Agent."""

from __future__ import annotations

import asyncio
import collections
import json
import os
import signal
import time
import wave
from datetime import datetime
from enum import Enum
from pathlib import Path

import numpy as np
from loguru import logger

from nanobot.config.loader import load_config
from nanobot.voice.macos_say_tts_client import MacOSSayTtsOptions
from nanobot.voice.openai_tts_client import OpenAITtsOptions
from nanobot.voice.stt_client import (
    DeepgramClientOptions,
    OpenAIFileClientOptions,
    build_stt_client,
)
from nanobot.voice.tts import TtsTiming, VoiceTtsClient
from nanobot.voice.tts_client import build_tts_client
from nanobot.voice.wake_word import WakeWordDetector


def _detect_local_timezone() -> str | None:
    """Best-effort IANA timezone detection for client context metadata."""
    tz = os.environ.get("TZ")
    if tz:
        return tz

    try:
        resolved = Path("/etc/localtime").resolve()
    except Exception:
        return None

    parts = resolved.parts
    if "zoneinfo" not in parts:
        return None
    zone_parts = parts[parts.index("zoneinfo") + 1 :]
    return "/".join(zone_parts) if zone_parts else None


class _State(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"


class VoiceDaemon:
    """Coordinate microphone capture, wake-word detection, STT, and agent I/O."""

    def __init__(self) -> None:
        """Load config and construct the detector and configured STT backend."""
        config = load_config()
        voice = config.voice

        self._detector = WakeWordDetector(
            keyword=voice.keyword,
            keyword_path=voice.keyword_path or None,
            threshold=voice.wake_threshold,
        )

        frame_length = self._detector.frame_length
        sample_rate = self._detector.sample_rate
        deepgram = voice.deepgram
        openai_stt = voice.openai
        openai_cfg = config.providers.openai
        deepgram_options = DeepgramClientOptions(
            api_key=deepgram.api_key,
            model=deepgram.model,
            language=deepgram.language,
            endpointing_ms=deepgram.endpointing_ms,
        )
        openai_options = OpenAIFileClientOptions(
            api_key=openai_stt.api_key or openai_cfg.api_key,
            model=openai_stt.model,
            language=openai_stt.language,
            prompt=openai_stt.prompt,
            temperature=openai_stt.temperature,
            sample_rate=sample_rate,
            speech_rms_threshold=openai_stt.speech_rms_threshold,
            speech_start_timeout_seconds=openai_stt.speech_start_timeout_seconds,
            speech_min_active_seconds=openai_stt.speech_min_active_seconds,
            speech_end_silence_seconds=openai_stt.speech_end_silence_seconds,
            speech_min_record_seconds=openai_stt.speech_min_record_seconds,
            speech_max_record_seconds=openai_stt.speech_max_record_seconds,
            adaptive_endpointing=openai_stt.adaptive_endpointing,
            short_speech_seconds=openai_stt.short_speech_seconds,
            short_end_silence_seconds=openai_stt.short_end_silence_seconds,
            medium_speech_seconds=openai_stt.medium_speech_seconds,
            long_end_silence_seconds=openai_stt.long_end_silence_seconds,
            very_long_speech_seconds=openai_stt.very_long_speech_seconds,
            very_long_end_silence_seconds=openai_stt.very_long_end_silence_seconds,
            ignore_initial_seconds=voice.lookback_seconds,
        )
        self._stt = build_stt_client(
            provider=voice.stt_provider,
            deepgram=deepgram_options,
            openai=openai_options,
        )
        self._tts: VoiceTtsClient | None = None
        if voice.tts.enabled:
            openai_tts = voice.tts.openai
            self._tts = build_tts_client(
                provider=voice.tts.provider,
                macos_say=MacOSSayTtsOptions(
                    voice=voice.tts.macos_say.voice,
                    rate=voice.tts.macos_say.rate,
                ),
                openai=OpenAITtsOptions(
                    api_key=openai_tts.api_key or openai_cfg.api_key,
                    model=openai_tts.model,
                    voice=openai_tts.voice,
                    instructions=openai_tts.instructions,
                    streaming=openai_tts.streaming,
                    response_format=openai_tts.response_format,
                    speed=openai_tts.speed,
                    volume=openai_tts.volume,
                    timeout_seconds=openai_tts.timeout_seconds,
                    cache_enabled=openai_tts.cache_enabled,
                    cache_dir=openai_tts.cache_dir,
                ),
            )
        lookback_frames = int(voice.lookback_seconds * sample_rate / frame_length)

        self._frame_length = frame_length
        self._sample_rate = sample_rate
        self._lookback: collections.deque[bytes] = collections.deque(
            maxlen=lookback_frames
        )
        self._state = _State.IDLE
        self._wake_word_label = voice.keyword_path or voice.keyword
        self._session_key = voice.session_key
        self._client_location = voice.location.strip()
        self._client_timezone = _detect_local_timezone()
        self._debug_mode = voice.debug_mode
        self._debug_audio_dir = voice.debug_audio_dir
        self._nanobot_ws_url = voice.nanobot_ws_url
        self._max_listen_seconds = voice.max_listen_seconds
        self._wake_cooldown_seconds = voice.wake_cooldown_seconds
        self._ignore_wake_until = 0.0
        self._wake_threshold = voice.wake_threshold
        self._wake_candidate_log_threshold = max(0.2, voice.wake_threshold * 0.6)
        self._last_wake_candidate_log_at = 0.0
        self._last_wake_cooldown_log_at = 0.0
        self._audio_stream = None
        self._audio_queue: asyncio.Queue[bytes | None] | None = None
        self._stop_event: asyncio.Event | None = None
        self._stopping = False
        self._agent_ws = None

    async def run(self) -> None:
        """Open the microphone and run the wake-word loop until shutdown."""
        try:
            import pyaudio
        except ImportError as exc:
            raise ImportError(
                "pyaudio is required for voice input. "
                "Install with: brew install portaudio && uv add pyaudio"
            ) from exc

        loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        self._audio_queue = asyncio.Queue(maxsize=100)
        installed_signals = self._install_signal_handlers(loop)

        pa = pyaudio.PyAudio()
        self._audio_stream = pa.open(
            rate=self._sample_rate,
            channels=1,
            format=pyaudio.paInt16,
            input=True,
            frames_per_buffer=self._frame_length,
            stream_callback=self._make_audio_callback(loop, pyaudio.paContinue),
        )
        self._audio_stream.start_stream()

        logger.info(
            "Voice daemon started — listening for wake word '{}' (session key: '{}')",
            self._wake_word_label,
            self._session_key,
        )
        self._print_wake_ready()

        try:
            await self._main_loop(loop)
        except asyncio.CancelledError:
            self._request_stop("cancelled")
            raise
        finally:
            self._request_stop("shutdown")
            for sig in installed_signals:
                try:
                    loop.remove_signal_handler(sig)
                except Exception:
                    pass
            self._close_audio_stream()
            pa.terminate()
            await self._close_voice_clients()
            await self._reset_agent_connection()
            self._audio_queue = None
            self._detector.delete()

    def _make_audio_callback(self, loop: asyncio.AbstractEventLoop, continue_flag: int):
        """Build the PyAudio callback that bridges audio frames into asyncio.

        PyAudio invokes this callback from its own audio thread, so the callback
        must stay lightweight. It schedules queue insertion onto the asyncio loop
        instead of touching asyncio primitives directly from the audio thread.
        """

        def _callback(in_data, frame_count, time_info, status_flags):
            del frame_count, time_info, status_flags
            if not self._is_stopping():
                loop.call_soon_threadsafe(self._enqueue_audio_frame, in_data)
            return (None, continue_flag)

        return _callback

    def _enqueue_audio_frame(self, data: bytes) -> None:
        """Append one raw PCM microphone frame to the daemon-wide audio queue.

        If the queue is full, the frame is dropped. Dropping is preferable to
        blocking the audio callback thread and destabilizing microphone capture.
        """
        if self._is_stopping() or self._audio_queue is None:
            return
        if self._audio_queue.full():
            return
        self._audio_queue.put_nowait(data)

    def _install_signal_handlers(
        self, loop: asyncio.AbstractEventLoop
    ) -> list[signal.Signals]:
        """Register SIGINT/SIGTERM handlers for graceful shutdown."""
        installed: list[signal.Signals] = []
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._request_stop, sig.name)
            except (NotImplementedError, RuntimeError):
                continue
            installed.append(sig)
        return installed

    def _request_stop(self, reason: str) -> None:
        """Mark the daemon as stopping and unblock any pending audio reads."""
        if self._stopping:
            return
        self._stopping = True
        logger.info("Voice daemon stopping ({})", reason)
        if self._stop_event is not None:
            self._stop_event.set()
        self._wake_audio_readers()
        self._close_audio_stream()

    def _close_audio_stream(self) -> None:
        """Stop and close the PyAudio stream if it is still open."""
        audio_stream = self._audio_stream
        if audio_stream is None:
            return
        self._audio_stream = None
        try:
            if audio_stream.is_active():
                audio_stream.stop_stream()
        except Exception:
            pass
        try:
            audio_stream.close()
        except Exception:
            pass

    async def _close_voice_clients(self) -> None:
        """Close reusable STT/TTS clients during daemon shutdown."""
        clients = [("STT", self._stt), ("TTS", self._tts)]
        for label, client in clients:
            if client is None:
                continue
            try:
                await client.close()
            except Exception:
                logger.exception("Failed to close {} voice client", label)

    def _is_stopping(self) -> bool:
        """Return whether shutdown has been requested."""
        return self._stopping or (
            self._stop_event is not None and self._stop_event.is_set()
        )

    def _wake_audio_readers(self) -> None:
        """Push a sentinel frame so coroutines waiting on audio can exit."""
        if self._audio_queue is None:
            return
        while self._audio_queue.full():
            try:
                self._audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._audio_queue.put_nowait(None)

    async def _read_audio_frame(self) -> bytes:
        """Read the next queued microphone frame.

        Each frame is a bytes object containing one PyAudio buffer of 16-bit mono
        PCM audio, not a single byte. A ``None`` sentinel means the stream is
        stopping and is converted into an exception for callers.
        """
        if self._audio_queue is None:
            raise RuntimeError("audio stream is not open")
        data = await self._audio_queue.get()
        if data is None:
            raise RuntimeError("audio stream stopped")
        return data

    def _drain_audio_queue(self) -> None:
        """Discard any queued microphone frames left over after a voice turn."""
        if self._audio_queue is None:
            return
        while True:
            try:
                self._audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                return

    def _print_wake_ready(self) -> None:
        """Print whether wake-word listening is immediately ready."""
        cooldown_remaining = max(0.0, self._ignore_wake_until - time.monotonic())
        if cooldown_remaining > 0:
            print(
                "[voice] Wake cooldown active "
                f"({cooldown_remaining:.2f}s remaining) before wake word "
                f"'{self._wake_word_label}' (session key: '{self._session_key}')"
            )
            return
        print(
            "[voice] Listening for wake word "
            f"'{self._wake_word_label}' (session key: '{self._session_key}')"
        )

    def _log_wake_cooldown(
        self,
        *,
        score: float,
        detected: bool,
        now: float,
    ) -> None:
        """Log wake-word matches that occur while debounce cooldown is active."""
        cooldown_remaining = max(0.0, self._ignore_wake_until - now)
        if detected:
            if now - self._last_wake_cooldown_log_at < 0.5:
                return
            self._last_wake_cooldown_log_at = now
            logger.info(
                "Wake word matched during cooldown — ignoring for {:.2f}s "
                "(score={:.3f}, threshold={:.3f})",
                cooldown_remaining,
                score,
                self._wake_threshold,
            )
            print(
                "[voice] Wake word ignored during cooldown "
                f"({cooldown_remaining:.2f}s remaining, score={score:.3f})"
            )
            return

        if (
            self._debug_mode
            and score >= self._wake_candidate_log_threshold
            and now - self._last_wake_cooldown_log_at >= 1.0
        ):
            self._last_wake_cooldown_log_at = now
            logger.debug(
                "Wake candidate during cooldown (score={:.3f}, threshold={:.3f}, "
                "remaining={:.2f}s)",
                score,
                self._wake_threshold,
                cooldown_remaining,
            )

    def _log_wake_candidate(self, *, score: float, now: float) -> None:
        """Debug-log near-miss wake scores while the daemon is ready."""
        if not self._debug_mode:
            return
        if score < self._wake_candidate_log_threshold:
            return
        if score >= self._wake_threshold:
            return
        if now - self._last_wake_candidate_log_at < 1.0:
            return
        self._last_wake_candidate_log_at = now
        logger.debug(
            "Wake candidate below threshold (score={:.3f}, threshold={:.3f})",
            score,
            self._wake_threshold,
        )

    async def _main_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Continuously read microphone frames and start turns on wake detection.

        The loop keeps a rolling lookback buffer so a turn can include the audio
        immediately before wake-word detection. A short cooldown starts at wake
        detection time to debounce the same wake phrase without adding an extra
        lockout after the whole turn finishes.
        """
        del loop
        while not self._is_stopping():
            try:
                pcm_bytes = await self._read_audio_frame()
            except Exception:
                if self._is_stopping():
                    break
                raise
            pcm = np.frombuffer(pcm_bytes, dtype=np.int16)
            self._lookback.append(pcm_bytes)

            if self._state is not _State.IDLE:
                continue

            now = time.monotonic()
            detected = self._detector.process(pcm)
            score = self._detector.last_score
            if now < self._ignore_wake_until:
                self._log_wake_cooldown(score=score, detected=detected, now=now)
                continue

            self._log_wake_candidate(score=score, now=now)
            if detected:
                wake_detected_at = now
                self._ignore_wake_until = wake_detected_at + self._wake_cooldown_seconds
                logger.info(
                    "Wake word detected (score={:.3f})",
                    self._detector.last_score,
                )
                print("[voice] Wake word detected — listening…")
                self._detector.reset()
                self._state = _State.LISTENING
                try:
                    await self._on_wake(wake_detected_at=wake_detected_at)
                except Exception:
                    logger.exception("Error during voice turn")
                finally:
                    self._state = _State.IDLE
                    self._drain_audio_queue()
                    if not self._is_stopping():
                        self._print_wake_ready()

    async def _on_wake(self, *, wake_detected_at: float) -> None:
        """Run one voice turn from wake detection through optional agent response.

        This method creates a per-turn audio queue for the STT backend, pre-fills
        it with lookback audio, and starts a feeder task that copies new microphone
        frames into that queue. The STT backend decides when enough audio has been
        received, either via remote streaming finalization or local silence
        detection.
        """
        audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        stop_feeding = asyncio.Event()
        captured_chunks: list[bytes] = []

        # Pre-fill lookback so one-shot commands ("Hey nanobot, do X") aren't clipped
        for chunk in self._lookback:
            audio_queue.put_nowait(chunk)
            captured_chunks.append(chunk)

        async def _feed() -> None:
            """Forward live microphone frames into the per-turn STT queue."""
            while not stop_feeding.is_set() and not self._is_stopping():
                try:
                    chunk = await self._read_audio_frame()
                except Exception:
                    if self._is_stopping() or stop_feeding.is_set():
                        return
                    raise
                await audio_queue.put(chunk)
                captured_chunks.append(chunk)

        feed_task = asyncio.create_task(_feed())
        stt_started_at = time.monotonic()
        transcribe_task = asyncio.create_task(self._stt.transcribe(audio_queue))
        wait_tasks: set[asyncio.Task] = {feed_task, transcribe_task}
        stop_task: asyncio.Task | None = None
        if self._stop_event is not None:
            stop_task = asyncio.create_task(self._stop_event.wait())
            wait_tasks.add(stop_task)

        try:
            done, _ = await asyncio.wait(
                wait_tasks,
                timeout=self._max_listen_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if transcribe_task in done:
                transcript = transcribe_task.result()
            elif feed_task in done:
                feed_task.result()
                transcript = ""
            elif stop_task is not None and stop_task in done:
                transcript = ""
            else:
                logger.warning(
                    "Voice transcription timed out after {}s",
                    self._max_listen_seconds,
                )
                print("[voice] No final transcript received — returning to wake mode.")
                transcript = ""
        finally:
            stop_feeding.set()
            if not transcribe_task.done():
                audio_queue.put_nowait(None)
                transcribe_task.cancel()
            if stop_task is not None:
                stop_task.cancel()
            feed_task.cancel()
            for task in (feed_task, transcribe_task, stop_task):
                if task is None:
                    continue
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        stt_completed_at = time.monotonic()
        self._save_debug_audio(captured_chunks, transcript)

        if not transcript:
            logger.info("Empty transcription — ignoring turn")
            self._log_voice_latency(
                wake_detected_at=wake_detected_at,
                stt_started_at=stt_started_at,
                stt_completed_at=stt_completed_at,
                agent_started_at=None,
                agent_completed_at=None,
                tts_started_at=None,
                tts_completed_at=None,
                tts_timing=None,
                user_text=transcript,
                assistant_text="",
            )
            return

        logger.info("Transcribed: {}", transcript)
        print(f"[voice] You said: {transcript}")
        self._state = _State.PROCESSING
        agent_started_at = time.monotonic()
        assistant_text = await self._send_to_agent(transcript)
        agent_completed_at = time.monotonic()
        tts_started_at = time.monotonic()
        tts_timing = await self._speak_assistant_response(assistant_text)
        tts_completed_at = time.monotonic()
        self._log_voice_latency(
            wake_detected_at=wake_detected_at,
            stt_started_at=stt_started_at,
            stt_completed_at=stt_completed_at,
            agent_started_at=agent_started_at,
            agent_completed_at=agent_completed_at,
            tts_started_at=tts_started_at,
            tts_completed_at=tts_completed_at,
            tts_timing=tts_timing,
            user_text=transcript,
            assistant_text=assistant_text,
        )

    def _save_debug_audio(self, chunks: list[bytes], transcript: str) -> None:
        """Persist captured turn audio as a wav file for STT debugging."""
        if not self._debug_audio_dir or not chunks:
            return

        raw = b"".join(chunks)
        if not raw:
            return

        try:
            audio_dir = Path(self._debug_audio_dir).expanduser()
            audio_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            session_safe = "".join(
                c if c.isalnum() or c in {"-", "_"} else "_" for c in self._session_key
            )
            path = audio_dir / f"{timestamp}-{session_safe}.wav"

            with wave.open(str(path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(self._sample_rate)
                wav.writeframes(raw)

            pcm = np.frombuffer(raw, dtype=np.int16)
            duration = len(pcm) / self._sample_rate if self._sample_rate else 0
            rms = (
                float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2))) if len(pcm) else 0
            )
            logger.info(
                "Saved voice debug audio: {} ({:.2f}s, rms={:.1f}, transcript={!r})",
                path,
                duration,
                rms,
                transcript,
            )
            print(f"[voice] Saved debug audio: {path} ({duration:.2f}s, rms={rms:.1f})")
        except Exception:
            logger.exception("Failed to save voice debug audio")

    async def _send_to_agent(self, text: str) -> str:
        """Send the transcribed user text and return the final assistant text.

        Reuses a single session-bound WebSocket across turns. The connect and
        ``session.start`` handshake only happen on the first turn (or after a
        reconnect), so subsequent turns skip the connection setup and the two
        handshake round trips before the user message is sent.
        """
        message_event = json.dumps(
            {
                "protocol_version": "1.0",
                "event_type": "user.message",
                "session_id": self._session_key,
                "payload": {
                    "text": text,
                    "channel": "voice",
                    "chat_id": self._session_key,
                },
                "metadata": self._build_client_metadata(),
            }
        )

        try:
            ws = await self._ensure_agent_connection()
        except Exception:
            logger.exception("Failed to connect to nanobot at {}", self._nanobot_ws_url)
            print(f"\n[voice] Could not reach nanobot at {self._nanobot_ws_url}")
            return ""

        # Sending may fail if the server dropped an idle connection between
        # turns. That is safe to retry because the user message hasn't been
        # delivered yet — reconnect once and resend.
        try:
            await ws.send(message_event)
        except Exception:
            logger.warning("Agent connection stale — reconnecting")
            await self._reset_agent_connection()
            try:
                ws = await self._ensure_agent_connection()
                await ws.send(message_event)
            except Exception:
                logger.exception("Failed to reach nanobot at {}", self._nanobot_ws_url)
                print(f"\n[voice] Could not reach nanobot at {self._nanobot_ws_url}")
                await self._reset_agent_connection()
                return ""

        # Once the message is sent, a mid-stream failure must not be retried —
        # resending would replay the turn on the agent side.
        try:
            return await self._stream_agent_response(ws)
        except Exception:
            logger.exception("Error streaming agent response")
            await self._reset_agent_connection()
            return ""

    async def _ensure_agent_connection(self):
        """Return a live, session-bound agent WebSocket, connecting if needed."""
        if self._agent_ws is not None:
            return self._agent_ws

        import websockets as ws_lib

        start_event = json.dumps(
            {
                "protocol_version": "1.0",
                "event_type": "session.start",
                "session_id": self._session_key,
                "payload": {},
                "metadata": {},
            }
        )

        ws = await ws_lib.connect(self._nanobot_ws_url)
        try:
            await ws.recv()  # session.ack on connect
            await ws.send(start_event)
            await ws.recv()  # session.ack (session_bound)
        except Exception:
            await self._safe_close_ws(ws)
            raise

        self._agent_ws = ws
        return ws

    async def _reset_agent_connection(self) -> None:
        """Drop and close the persistent agent WebSocket so the next turn reconnects."""
        ws = self._agent_ws
        self._agent_ws = None
        if ws is not None:
            await self._safe_close_ws(ws)

    @staticmethod
    async def _safe_close_ws(ws) -> None:
        """Close a WebSocket connection, ignoring shutdown errors."""
        try:
            await ws.close()
        except Exception:
            pass

    async def _stream_agent_response(self, ws) -> str:
        """Stream one turn's events from ``ws`` and return the assistant text."""
        assistant_text = ""
        delta_parts: list[str] = []

        async for raw in ws:
            data = json.loads(raw)
            event_type = data.get("event_type")

            if event_type == "assistant.delta":
                chunk = data.get("payload", {}).get("text", "")
                if chunk:
                    print(chunk, end="", flush=True)
                    delta_parts.append(chunk)

            elif event_type == "assistant.final":
                chunk = data.get("payload", {}).get("text", "")
                if chunk:
                    print(chunk, end="", flush=True)
                    assistant_text = chunk
                print()
                break

            elif event_type == "turn.complete":
                print()
                break

            elif event_type == "error":
                msg = data.get("payload", {}).get("message", "unknown error")
                logger.error("Agent error: {}", msg)
                print(f"\n[voice] Agent error: {msg}")
                break

        return assistant_text.strip() or "".join(delta_parts).strip()

    async def _speak_assistant_response(self, text: str) -> TtsTiming | None:
        """Speak the final assistant response when voice TTS is enabled."""
        if self._tts is None or not text.strip():
            return None

        self._state = _State.SPEAKING
        try:
            return await self._tts.speak(text)
        except Exception:
            logger.exception("Failed to speak assistant response")
            return None

    def _log_voice_latency(
        self,
        *,
        wake_detected_at: float,
        stt_started_at: float,
        stt_completed_at: float,
        agent_started_at: float | None,
        agent_completed_at: float | None,
        tts_started_at: float | None,
        tts_completed_at: float | None,
        tts_timing: TtsTiming | None,
        user_text: str,
        assistant_text: str,
    ) -> None:
        """Log a compact latency breakdown for one voice turn."""
        stt_timing = getattr(self._stt, "last_timing", {}) or {}
        stt_total = stt_completed_at - stt_started_at
        stt_capture = stt_timing.get("capture_seconds")
        stt_request = stt_timing.get("request_seconds")
        audio_seconds = stt_timing.get("audio_seconds")
        speech_span = stt_timing.get("speech_span_seconds")
        endpoint_silence = stt_timing.get("endpoint_silence_seconds")
        trailing_silence = stt_timing.get("trailing_silence_seconds")

        agent_seconds = (
            agent_completed_at - agent_started_at
            if agent_started_at is not None and agent_completed_at is not None
            else None
        )
        tts_total = (
            tts_completed_at - tts_started_at
            if tts_started_at is not None and tts_completed_at is not None
            else None
        )
        total_to_audio = (
            tts_started_at - wake_detected_at + tts_timing.first_audio_seconds
            if tts_started_at is not None and tts_timing is not None
            else None
        )
        total_turn = (
            tts_completed_at or agent_completed_at or stt_completed_at
        ) - wake_detected_at
        user_chars = self._text_char_count(user_text)
        assistant_chars = self._text_char_count(assistant_text)

        logger.info(
            "Voice latency: stt_total={} stt_capture={} stt_request={} "
            "audio={} speech_span={} endpoint_silence={} trailing_silence={} "
            "agent={} tts_total={} tts_generate={} tts_playback={} "
            "total_to_audio={} total_turn={} user_chars={} assistant_chars={}",
            self._fmt_latency(stt_total),
            self._fmt_latency(stt_capture),
            self._fmt_latency(stt_request),
            self._fmt_latency(audio_seconds),
            self._fmt_latency(speech_span),
            self._fmt_latency(endpoint_silence),
            self._fmt_latency(trailing_silence),
            self._fmt_latency(agent_seconds),
            self._fmt_latency(tts_total),
            self._fmt_latency(
                tts_timing.generate_seconds if tts_timing is not None else None
            ),
            self._fmt_latency(
                tts_timing.playback_seconds if tts_timing is not None else None
            ),
            self._fmt_latency(total_to_audio),
            self._fmt_latency(total_turn),
            user_chars,
            assistant_chars,
        )
        print(
            "[voice] Latency: "
            f"stt={self._fmt_latency(stt_total)} "
            f"(capture={self._fmt_latency(stt_capture)}, "
            f"request={self._fmt_latency(stt_request)}, "
            f"audio={self._fmt_latency(audio_seconds)}, "
            f"speech={self._fmt_latency(speech_span)}, "
            f"endpoint={self._fmt_latency(endpoint_silence)}, "
            f"trailing={self._fmt_latency(trailing_silence)}), "
            f"agent={self._fmt_latency(agent_seconds)}, "
            f"tts={self._fmt_latency(tts_total)} "
            f"(generate={self._fmt_latency(tts_timing.generate_seconds if tts_timing is not None else None)}, "
            f"playback={self._fmt_latency(tts_timing.playback_seconds if tts_timing is not None else None)}), "
            f"totalToAudio={self._fmt_latency(total_to_audio)}, "
            f"totalTurn={self._fmt_latency(total_turn)}, "
            f"userChars={user_chars}, "
            f"assistantChars={assistant_chars}"
        )

    @staticmethod
    def _fmt_latency(value: float | None) -> str:
        """Format an optional duration for concise voice latency logs."""
        if value is None:
            return "n/a"
        return f"{value:.2f}s"

    @staticmethod
    def _text_char_count(text: str) -> int:
        """Count non-whitespace characters for voice turn size metrics."""
        return sum(1 for char in text if not char.isspace())

    def _build_client_metadata(self) -> dict[str, object]:
        """Build WebUI-compatible client context metadata for the voice turn."""
        metadata: dict[str, object] = {
            "source": "voice-daemon",
            "input_mode": "voice",
            "output_mode": "audio" if self._tts is not None else "text",
            "debug_mode": self._debug_mode,
            "client_ts": datetime.now().astimezone().isoformat(),
        }
        if self._client_timezone:
            metadata["timezone"] = self._client_timezone
        if self._client_location:
            metadata["location"] = self._client_location
        return metadata


async def main() -> None:
    """CLI entrypoint used by ``python -m nanobot.voice.daemon``."""
    daemon = VoiceDaemon()
    await daemon.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[voice] Stopped.")
