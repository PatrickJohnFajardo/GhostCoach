"""
backend/audio/mixer.py
──────────────────────
Consumes raw audio chunks from the shared queue (produced by capture.py),
merges mic + loopback streams into a single 16kHz mono PCM buffer,
and emits accumulated speech segments to the transcription engine.

Strategy:
  - Maintain two rolling circular buffers (mic + loopback)
  - Mix them by averaging: mixed = 0.5 * mic + 0.5 * loopback
  - Accumulate into a speech buffer until VAD pause is detected
  - Emit the buffer to the transcription queue
"""

import asyncio
import collections
import time
from typing import Callable, Optional

import numpy as np
from loguru import logger

# ──────────────────────────────────────────────────────────────────────────────

SILENCE_THRESHOLD = 0.005      # RMS below this = silence
MIN_SPEECH_DURATION_S = 0.3    # Ignore utterances shorter than this
FLUSH_SILENCE_DURATION_S = 1.2 # Flush after this many seconds of silence


class AudioMixer:
    """
    Merges mic + loopback streams and segments audio into speech utterances.

    Outputs to `transcript_queue` as raw float32 numpy arrays ready for STT.
    """

    def __init__(self, audio_queue: asyncio.Queue, transcript_queue: asyncio.Queue, config: dict):
        self.audio_queue = audio_queue
        self.transcript_queue = transcript_queue
        self.sample_rate: int = config.get("sample_rate", 16000)
        self.chunk_size: int = config.get("chunk_size", 1024)

        # Separate rolling buffers for each source
        self._mic_buffer: collections.deque = collections.deque(maxlen=200)
        self._loopback_buffer: collections.deque = collections.deque(maxlen=200)

        # Speech accumulation
        self._speech_buffer: list[np.ndarray] = []
        self._last_speech_time: float = time.monotonic()
        self._is_speaking: bool = False

    # ── RMS Energy VAD ─────────────────────────────────────────────────────────

    def _rms(self, chunk: np.ndarray) -> float:
        return float(np.sqrt(np.mean(chunk ** 2)))

    def _is_speech(self, chunk: np.ndarray) -> bool:
        return self._rms(chunk) > SILENCE_THRESHOLD

    # ── Mixing Logic ───────────────────────────────────────────────────────────

    def _get_latest_chunk(self, buf: collections.deque, target_len: int) -> np.ndarray:
        """Pop the latest chunk from a buffer, or return silence."""
        if buf:
            chunk = buf.pop()
            # Pad or trim to target length
            if len(chunk) < target_len:
                chunk = np.pad(chunk, (0, target_len - len(chunk)))
            elif len(chunk) > target_len:
                chunk = chunk[:target_len]
            return chunk
        return np.zeros(target_len, dtype=np.float32)

    def _mix(self, mic_chunk: np.ndarray, loopback_chunk: np.ndarray) -> np.ndarray:
        """
        Average-mix mic and loopback.
        If one source is silent, use the other at full volume.
        """
        mic_has_audio = self._is_speech(mic_chunk)
        loop_has_audio = self._is_speech(loopback_chunk)

        if mic_has_audio and loop_has_audio:
            return (0.6 * mic_chunk + 0.4 * loopback_chunk).astype(np.float32)
        elif mic_has_audio:
            return mic_chunk
        elif loop_has_audio:
            return loopback_chunk
        else:
            return np.zeros(len(mic_chunk), dtype=np.float32)

    # ── Speech Segmentation ────────────────────────────────────────────────────

    async def _maybe_flush(self, mixed: np.ndarray, now: float):
        """
        Accumulate speech into buffer. Flush to transcript_queue when:
          1. A silence gap >= FLUSH_SILENCE_DURATION_S follows speech
        """
        has_speech = self._is_speech(mixed)

        if has_speech:
            self._speech_buffer.append(mixed)
            self._last_speech_time = now
            self._is_speaking = True
        else:
            if self._is_speaking:
                silence_duration = now - self._last_speech_time
                if silence_duration >= FLUSH_SILENCE_DURATION_S:
                    await self._flush_buffer()

    async def _flush_buffer(self):
        """Concatenate speech buffer and push to transcript queue."""
        if not self._speech_buffer:
            return
        
        utterance = np.concatenate(self._speech_buffer)
        duration_s = len(utterance) / self.sample_rate

        if duration_s >= MIN_SPEECH_DURATION_S:
            logger.debug(f"[Mixer] Flushing utterance: {duration_s:.2f}s")
            await self.transcript_queue.put(utterance)
        
        self._speech_buffer.clear()
        self._is_speaking = False

    # ── Main Processing Loop ───────────────────────────────────────────────────

    async def run(self):
        """
        Continuously consume from audio_queue, mix streams, and
        dispatch speech segments to transcript_queue.
        """
        logger.info("[Mixer] Processing loop started.")
        
        while True:
            try:
                item = await asyncio.wait_for(self.audio_queue.get(), timeout=0.5)
                now = time.monotonic()

                # Route to the correct buffer
                if item["source"] == "mic":
                    self._mic_buffer.appendleft(item["data"])
                else:
                    self._loopback_buffer.appendleft(item["data"])

                # Produce a mixed chunk whenever both buffers have data
                if self._mic_buffer or self._loopback_buffer:
                    mic_chunk = self._get_latest_chunk(self._mic_buffer, self.chunk_size)
                    loop_chunk = self._get_latest_chunk(self._loopback_buffer, self.chunk_size)
                    mixed = self._mix(mic_chunk, loop_chunk)
                    await self._maybe_flush(mixed, now)

            except asyncio.TimeoutError:
                # Check for trailing silence flush
                now = time.monotonic()
                if self._is_speaking and (now - self._last_speech_time) >= FLUSH_SILENCE_DURATION_S:
                    await self._flush_buffer()
            except Exception as e:
                logger.error(f"[Mixer] Error: {e}")
