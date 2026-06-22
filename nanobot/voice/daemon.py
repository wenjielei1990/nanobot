"""Voice daemon: wake word → STT → nanobot Agent."""

from __future__ import annotations

import asyncio
import collections
import json
import signal
import time
import wave
from datetime import datetime
from enum import Enum
from pathlib import Path

import numpy as np
from loguru import logger

from nanobot.config.loader import load_config
from nanobot.voice.stt_client import build_stt_client
from nanobot.voice.wake_word import WakeWordDetector


class _State(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"


class VoiceDaemon:
    """OpenWakeWord wake word → STT → nanobot WebSocket."""

    def __init__(self) -> None:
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
        self._stt = build_stt_client(
            provider=voice.stt_provider,
            deepgram_api_key=deepgram.api_key,
            deepgram_model=deepgram.model,
            deepgram_language=deepgram.language,
            deepgram_endpointing_ms=deepgram.endpointing_ms,
            openai_api_key=openai_stt.api_key or openai_cfg.api_key,
            openai_model=openai_stt.model,
            openai_language=openai_stt.language,
            openai_prompt=openai_stt.prompt,
            openai_temperature=openai_stt.temperature,
            sample_rate=sample_rate,
            speech_rms_threshold=openai_stt.speech_rms_threshold,
            speech_start_timeout_seconds=openai_stt.speech_start_timeout_seconds,
            speech_min_active_seconds=openai_stt.speech_min_active_seconds,
            speech_end_silence_seconds=openai_stt.speech_end_silence_seconds,
            speech_min_record_seconds=openai_stt.speech_min_record_seconds,
            speech_max_record_seconds=openai_stt.speech_max_record_seconds,
            ignore_initial_seconds=voice.lookback_seconds,
        )
        lookback_frames = int(voice.lookback_seconds * sample_rate / frame_length)

        self._frame_length = frame_length
        self._sample_rate = sample_rate
        self._lookback: collections.deque[bytes] = collections.deque(
            maxlen=lookback_frames
        )
        self._state = _State.IDLE
        self._session_key = voice.session_key
        self._debug_mode = voice.debug_mode
        self._debug_audio_dir = voice.debug_audio_dir
        self._nanobot_ws_url = voice.nanobot_ws_url
        self._max_listen_seconds = voice.max_listen_seconds
        self._wake_cooldown_seconds = voice.wake_cooldown_seconds
        self._ignore_wake_until = 0.0
        self._audio_stream = None
        self._audio_queue: asyncio.Queue[bytes | None] | None = None
        self._stop_event: asyncio.Event | None = None
        self._stopping = False

    async def run(self) -> None:
        """Start the main audio loop. Blocks until interrupted."""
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
            "Voice daemon started — listening for wake word '{}'",
            self._session_key,
        )
        print(f"[voice] Listening for wake word… (session: {self._session_key})")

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
            self._audio_queue = None
            self._detector.delete()

    def _make_audio_callback(self, loop: asyncio.AbstractEventLoop, continue_flag: int):
        def _callback(in_data, frame_count, time_info, status_flags):
            del frame_count, time_info, status_flags
            if not self._is_stopping():
                loop.call_soon_threadsafe(self._enqueue_audio_frame, in_data)
            return (None, continue_flag)

        return _callback

    def _enqueue_audio_frame(self, data: bytes) -> None:
        if self._is_stopping() or self._audio_queue is None:
            return
        if self._audio_queue.full():
            return
        self._audio_queue.put_nowait(data)

    def _install_signal_handlers(
        self, loop: asyncio.AbstractEventLoop
    ) -> list[signal.Signals]:
        installed: list[signal.Signals] = []
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._request_stop, sig.name)
            except (NotImplementedError, RuntimeError):
                continue
            installed.append(sig)
        return installed

    def _request_stop(self, reason: str) -> None:
        if self._stopping:
            return
        self._stopping = True
        logger.info("Voice daemon stopping ({})", reason)
        if self._stop_event is not None:
            self._stop_event.set()
        self._wake_audio_readers()
        self._close_audio_stream()

    def _close_audio_stream(self) -> None:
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

    def _is_stopping(self) -> bool:
        return self._stopping or (
            self._stop_event is not None and self._stop_event.is_set()
        )

    def _wake_audio_readers(self) -> None:
        if self._audio_queue is None:
            return
        while self._audio_queue.full():
            try:
                self._audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._audio_queue.put_nowait(None)

    async def _read_audio_frame(self) -> bytes:
        if self._audio_queue is None:
            raise RuntimeError("audio stream is not open")
        data = await self._audio_queue.get()
        if data is None:
            raise RuntimeError("audio stream stopped")
        return data

    def _drain_audio_queue(self) -> None:
        if self._audio_queue is None:
            return
        while True:
            try:
                self._audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                return

    async def _main_loop(self, loop: asyncio.AbstractEventLoop) -> None:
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

            if (
                self._state is _State.IDLE
                and time.monotonic() >= self._ignore_wake_until
                and self._detector.process(pcm)
            ):
                logger.info("Wake word detected")
                print("[voice] Wake word detected — listening…")
                self._state = _State.LISTENING
                try:
                    await self._on_wake()
                except Exception:
                    logger.exception("Error during voice turn")
                finally:
                    self._ignore_wake_until = (
                        time.monotonic() + self._wake_cooldown_seconds
                    )
                    self._state = _State.IDLE
                    self._drain_audio_queue()
                    if not self._is_stopping():
                        print(
                            f"[voice] Listening for wake word… (session: {self._session_key})"
                        )

    async def _on_wake(self) -> None:
        audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        stop_feeding = asyncio.Event()
        captured_chunks: list[bytes] = []

        # Pre-fill lookback so one-shot commands ("Hey nanobot, do X") aren't clipped
        for chunk in self._lookback:
            audio_queue.put_nowait(chunk)
            captured_chunks.append(chunk)

        async def _feed() -> None:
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

        self._save_debug_audio(captured_chunks, transcript)

        if not transcript:
            logger.info("Empty transcription — ignoring turn")
            return

        logger.info("Transcribed: {}", transcript)
        print(f"[voice] You said: {transcript}")
        self._state = _State.PROCESSING
        await self._send_to_agent(transcript)

    def _save_debug_audio(self, chunks: list[bytes], transcript: str) -> None:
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
                c if c.isalnum() or c in {"-", "_"} else "_"
                for c in self._session_key
            )
            path = audio_dir / f"{timestamp}-{session_safe}.wav"

            with wave.open(str(path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(self._sample_rate)
                wav.writeframes(raw)

            pcm = np.frombuffer(raw, dtype=np.int16)
            duration = len(pcm) / self._sample_rate if self._sample_rate else 0
            rms = float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2))) if len(pcm) else 0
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

    async def _send_to_agent(self, text: str) -> None:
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
                "metadata": {
                    "input_mode": "voice",
                    "debug_mode": self._debug_mode,
                },
            }
        )

        try:
            async with ws_lib.connect(self._nanobot_ws_url) as ws:
                # Server sends session.ack on connect
                await ws.recv()

                # Bind session
                await ws.send(start_event)
                await ws.recv()  # session.ack (session_bound)

                # Send user message
                await ws.send(message_event)

                # Stream agent response
                async for raw in ws:
                    data = json.loads(raw)
                    event_type = data.get("event_type")

                    if event_type == "assistant.delta":
                        chunk = data.get("payload", {}).get("text", "")
                        if chunk:
                            print(chunk, end="", flush=True)

                    elif event_type == "assistant.final":
                        chunk = data.get("payload", {}).get("text", "")
                        if chunk:
                            print(chunk, end="", flush=True)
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

        except Exception:
            logger.exception(
                "Failed to communicate with nanobot at {}", self._nanobot_ws_url
            )
            print(f"\n[voice] Could not reach nanobot at {self._nanobot_ws_url}")


async def main() -> None:
    daemon = VoiceDaemon()
    await daemon.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[voice] Stopped.")
