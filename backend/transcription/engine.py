"""
backend/transcription/engine.py
────────────────────────────────
STT dispatcher — routes audio to either Faster-Whisper (local) or Deepgram (cloud)
based on the active configuration. Presents a unified async interface to main.py.

Runs as an async task consuming from transcript_queue (raw audio numpy arrays)
and emitting to llm_queue (text strings with speaker attribution).
"""

import asyncio
from typing import Optional

import numpy as np
from loguru import logger

from .faster_whisper import FasterWhisperEngine
from .deepgram import DeepgramEngine

# ──────────────────────────────────────────────────────────────────────────────


class TranscriptionEngine:
    """
    Unified STT interface.
    
    Internally uses either FasterWhisperEngine or DeepgramEngine.
    Pushes transcribed text to llm_queue as dicts:
      {"speaker": "interviewer" | "candidate", "text": str}
    """

    def __init__(self, config: dict, transcript_queue: asyncio.Queue, llm_queue: asyncio.Queue, ws_broadcast: Optional[callable] = None):
        self.config = config
        self.transcript_queue = transcript_queue
        self.llm_queue = llm_queue
        self.ws_broadcast = ws_broadcast
        self.engine_type: str = config.get("engine", "faster_whisper")

        self._whisper: Optional[FasterWhisperEngine] = None
        self._deepgram: Optional[DeepgramEngine] = None

    def initialize(self):
        """Load models / setup connections (called at startup)."""
        if self.engine_type == "faster_whisper":
            self._whisper = FasterWhisperEngine(self.config.get("faster_whisper", {}))
            self._whisper.load_model()
            logger.success("[STT] Faster-Whisper engine ready.")

        elif self.engine_type == "deepgram":
            # Deepgram is initialized in the async context
            logger.info("[STT] Deepgram engine selected (will connect on run).")

        else:
            raise ValueError(f"Unknown transcription engine: '{self.engine_type}'")

    async def run(self):
        """
        Main async loop.
        - Faster-Whisper: pull audio from queue and transcribe
        - Deepgram: stream audio directly from queue
        """
        if self.engine_type == "faster_whisper":
            await self._run_whisper_loop()
        elif self.engine_type == "deepgram":
            await self._run_deepgram_loop()

    # ── Faster-Whisper Loop ────────────────────────────────────────────────────

    async def _run_whisper_loop(self):
        logger.info("[STT:Whisper] Processing loop started.")
        while True:
            try:
                audio: np.ndarray = await asyncio.wait_for(
                    self.transcript_queue.get(), timeout=1.0
                )
                text = await self._whisper.transcribe(audio)
                if text:
                    await self._emit(text)
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                logger.error(f"[STT:Whisper] Error: {e}")

    # ── Deepgram Loop ──────────────────────────────────────────────────────────

    async def _run_deepgram_loop(self):
        logger.info("[STT:Deepgram] Connecting and streaming...")

        # Callback invoked by Deepgram on transcript events
        def on_transcript(text: str, is_final: bool):
            if is_final:
                asyncio.get_event_loop().call_soon_threadsafe(
                    lambda: asyncio.ensure_future(self._emit(text))
                )

        dg_config = self.config.get("deepgram", {})
        self._deepgram = DeepgramEngine(dg_config, on_transcript=on_transcript)
        await self._deepgram.connect()

        # Stream raw audio chunks directly to Deepgram
        logger.info("[STT:Deepgram] Streaming audio...")
        while True:
            try:
                audio: np.ndarray = await asyncio.wait_for(
                    self.transcript_queue.get(), timeout=1.0
                )
                await self._deepgram.send_audio(audio)
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                logger.error(f"[STT:Deepgram] Error: {e}")

    # ── Emit ───────────────────────────────────────────────────────────────────

    async def _emit(self, text: str):
        """Push transcribed text to the LLM queue and broadcast to frontend."""
        logger.info(f"[STT] Transcript: '{text}'")
        if self.ws_broadcast:
            await self.ws_broadcast({"type": "transcript", "text": text})
        await self.llm_queue.put({"text": text})
