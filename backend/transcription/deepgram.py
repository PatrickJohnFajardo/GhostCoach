"""
backend/transcription/deepgram.py
──────────────────────────────────
Deepgram Nova-2 streaming transcription via WebSocket API.
Provides near-instant interim results (<300ms latency).

Streams pre-mixed PCM audio from the mixer queue directly to Deepgram's
cloud WebSocket endpoint. Interim results are emitted immediately;
final results are emitted when Deepgram detects utterance end.

Docs: https://developers.deepgram.com/docs/getting-started-with-live-streaming-audio
"""

import asyncio
import json
import struct
import wave
from io import BytesIO
from typing import Optional, Callable

import numpy as np
from loguru import logger

try:
    from deepgram import (
        DeepgramClient,
        LiveTranscriptionEvents,
        LiveOptions,
    )
except ImportError:
    logger.error("deepgram-sdk not installed. Run: pip install deepgram-sdk")
    raise

# ──────────────────────────────────────────────────────────────────────────────


class DeepgramEngine:
    """
    Streams audio to Deepgram and emits transcription callbacks.
    
    Usage:
        engine = DeepgramEngine(config, on_transcript_callback)
        await engine.connect()
        await engine.send_audio(audio_chunk)   # call repeatedly
        await engine.disconnect()
    """

    def __init__(self, config: dict, on_transcript: Callable[[str, bool], None]):
        self.api_key: str = config["api_key"]
        self.model: str = config.get("model", "nova-2")
        self.language: str = config.get("language", "en-US")
        self.smart_format: bool = config.get("smart_format", True)
        self.interim_results: bool = config.get("interim_results", True)
        self.utterance_end_ms: int = config.get("utterance_end_ms", 1000)
        self.vad_events: bool = config.get("vad_events", True)
        self.on_transcript = on_transcript  # Callable(text: str, is_final: bool)
        self.sample_rate: int = 16000

        self._client: Optional[DeepgramClient] = None
        self._connection = None
        self._connected = asyncio.Event()

    async def connect(self):
        """Establish persistent WebSocket connection to Deepgram."""
        logger.info("[Deepgram] Connecting to streaming API...")
        
        self._client = DeepgramClient(self.api_key)
        self._connection = self._client.listen.asynclive.v("1")

        # Register event handlers
        self._connection.on(LiveTranscriptionEvents.Open, self._on_open)
        self._connection.on(LiveTranscriptionEvents.Transcript, self._on_transcript)
        self._connection.on(LiveTranscriptionEvents.UtteranceEnd, self._on_utterance_end)
        self._connection.on(LiveTranscriptionEvents.Error, self._on_error)
        self._connection.on(LiveTranscriptionEvents.Close, self._on_close)

        options = LiveOptions(
            model=self.model,
            language=self.language,
            smart_format=self.smart_format,
            interim_results=self.interim_results,
            utterance_end_ms=str(self.utterance_end_ms),
            vad_events=self.vad_events,
            encoding="linear16",
            sample_rate=self.sample_rate,
            channels=1,
        )

        await self._connection.start(options)
        await self._connected.wait()
        logger.success("[Deepgram] Connected and streaming.")

    async def send_audio(self, audio: np.ndarray):
        """
        Send a numpy float32 chunk to Deepgram.
        Converts to int16 PCM bytes (linear16 encoding).
        """
        if self._connection is None:
            return
        
        # Float32 → int16 PCM
        audio_int16 = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
        pcm_bytes = audio_int16.tobytes()
        await self._connection.send(pcm_bytes)

    async def disconnect(self):
        """Gracefully close the Deepgram WebSocket connection."""
        if self._connection:
            await self._connection.finish()
            logger.info("[Deepgram] Disconnected.")

    # ── Event Handlers ─────────────────────────────────────────────────────────

    async def _on_open(self, *args, **kwargs):
        self._connected.set()
        logger.debug("[Deepgram] WebSocket opened.")

    async def _on_transcript(self, *args, result=None, **kwargs):
        if result is None:
            return
        try:
            alt = result.channel.alternatives[0]
            text = alt.transcript.strip()
            is_final = result.is_final
            if text:
                logger.debug(f"[Deepgram] {'FINAL' if is_final else 'interim'}: {text}")
                self.on_transcript(text, is_final)
        except (AttributeError, IndexError):
            pass

    async def _on_utterance_end(self, *args, **kwargs):
        logger.debug("[Deepgram] Utterance end detected.")

    async def _on_error(self, *args, error=None, **kwargs):
        logger.error(f"[Deepgram] Error: {error}")

    async def _on_close(self, *args, **kwargs):
        self._connected.clear()
        logger.info("[Deepgram] Connection closed.")
