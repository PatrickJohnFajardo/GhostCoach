"""
backend/transcription/faster_whisper.py
────────────────────────────────────────
Local offline transcription using Faster-Whisper.
Model runs on GPU (CUDA) if available, falls back to CPU.

Faster-Whisper is ~4x faster than openai-whisper with lower memory usage
via CTranslate2 quantization.

Supports: VAD filter, language detection, word-level timestamps.
"""

import asyncio
import time
from typing import Optional

import numpy as np
from loguru import logger

try:
    from faster_whisper import WhisperModel
except ImportError:
    logger.error("faster-whisper not installed. Run: pip install faster-whisper")
    raise

# ──────────────────────────────────────────────────────────────────────────────


class FasterWhisperEngine:
    """
    Wraps Faster-Whisper for async transcription.

    Audio input: numpy float32 array at 16kHz mono.
    Output: transcribed text string.
    """

    def __init__(self, config: dict):
        self.model_size: str = config.get("model_size", "medium")
        self.device: str = config.get("device", "auto")
        self.compute_type: str = config.get("compute_type", "float16")
        self.language: Optional[str] = config.get("language", "en")
        self.vad_filter: bool = config.get("vad_filter", True)
        self.vad_min_silence_ms: int = config.get("vad_min_silence_duration_ms", 500)
        self._model: Optional[WhisperModel] = None

    def load_model(self):
        """
        Load the Whisper model. Call this once at startup.
        Model files are cached to ~/.cache/huggingface/hub/
        """
        logger.info(f"[Whisper] Loading model '{self.model_size}' on device='{self.device}' compute_type='{self.compute_type}'")
        t0 = time.monotonic()

        # Resolve device
        device = self.device
        if device == "auto":
            try:
                import torch
                device = "cuda" if torch.cuda.is_available() else "cpu"
            except ImportError:
                device = "cpu"
        
        # CPU must use int8 or float32
        if device == "cpu":
            compute_type = "int8"
        else:
            compute_type = self.compute_type

        self._model = WhisperModel(
            self.model_size,
            device=device,
            compute_type=compute_type,
            num_workers=2,
        )
        elapsed = time.monotonic() - t0
        logger.success(f"[Whisper] Model loaded in {elapsed:.2f}s. Device: {device}")

    async def transcribe(self, audio: np.ndarray) -> Optional[str]:
        """
        Transcribe a numpy float32 audio array.
        Runs the blocking Whisper inference in a thread pool executor
        to avoid blocking the asyncio event loop.
        """
        if self._model is None:
            raise RuntimeError("Model not loaded. Call load_model() first.")

        loop = asyncio.get_event_loop()
        result_text = await loop.run_in_executor(
            None,  # default executor (ThreadPoolExecutor)
            self._run_inference,
            audio
        )
        return result_text

    def _run_inference(self, audio: np.ndarray) -> Optional[str]:
        """Blocking Whisper inference — called in executor thread."""
        t0 = time.monotonic()
        
        vad_params = {}
        if self.vad_filter:
            vad_params = {
                "vad_filter": True,
                "vad_parameters": {
                    "min_silence_duration_ms": self.vad_min_silence_ms,
                    "threshold": 0.3,
                }
            }

        segments, info = self._model.transcribe(
            audio,
            language=self.language,
            beam_size=5,
            best_of=5,
            temperature=0.0,
            condition_on_previous_text=True,
            **vad_params,
        )

        # Collect all segments into a single string
        text_parts = [seg.text.strip() for seg in segments if seg.text.strip()]
        full_text = " ".join(text_parts)

        elapsed = time.monotonic() - t0
        audio_duration = len(audio) / 16000
        rtf = elapsed / audio_duration if audio_duration > 0 else 0

        if full_text:
            logger.debug(f"[Whisper] Transcribed in {elapsed:.2f}s (RTF={rtf:.2f}): '{full_text[:80]}...'")

        return full_text if full_text else None
