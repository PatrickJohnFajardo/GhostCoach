"""
backend/audio/capture.py
────────────────────────
Captures BOTH microphone input AND system/loopback audio using `soundcard`.
soundcard uses native OS loopback APIs:
  - Windows: WASAPI loopback (no virtual cable needed)
  - macOS:   BlackHole or Soundflower via virtual device
  - Linux:   PulseAudio monitor source

The two streams are put onto a shared asyncio Queue for the mixer.
"""

import asyncio
import threading
import time
from typing import Optional, Any

import numpy as np
import soundcard as sc
from loguru import logger

# ──────────────────────────────────────────────────────────────────────────────

class AudioCapture:
    """
    Manages concurrent capture of:
      1. Microphone (interview candidate's voice)
      2. System loopback (interviewer's voice / any audio playing through speakers)
    """

    def __init__(self, config: dict, audio_queue: asyncio.Queue):
        self.config = config
        self.audio_queue = audio_queue
        self.sample_rate: int = config.get("sample_rate", 16000)
        self.chunk_size: int = config.get("chunk_size", 1024)
        self.channels: int = config.get("channels", 1)
        self._running = threading.Event()

        # Resolve devices
        self._mic_device: Any = self._resolve_mic(config.get("mic_device"))
        self._loopback_device: Any = self._resolve_loopback(config.get("loopback_device"))

    # ── Device Resolution ──────────────────────────────────────────────────────

    def _resolve_mic(self, device_name: Optional[str]) -> Any:
        """Find the best microphone device."""
        if device_name:
            try:
                mic = sc.get_microphone(device_name)
                logger.info(f"[Mic] Using specified device: {mic.name}")
                return mic
            except Exception:
                logger.warning(f"[Mic] Device '{device_name}' not found, using default.")
        
        mic = sc.default_microphone()
        logger.info(f"[Mic] Using default microphone: {mic.name}")
        return mic

    def _resolve_loopback(self, device_name: Optional[str]) -> Any:
        """
        Find the system loopback device.
        On Windows, WASAPI exposes a loopback variant of each speaker.
        soundcard makes these accessible with include_loopback=True.
        """
        all_mics = sc.all_microphones(include_loopback=True)
        
        # Prefer explicitly named device
        if device_name:
            for m in all_mics:
                if device_name.lower() in m.name.lower():
                    logger.info(f"[Loopback] Using specified device: {m.name}")
                    return m

        # Auto-detect: find any loopback device
        loopback_devices = [m for m in all_mics if "loopback" in m.name.lower()]
        if loopback_devices:
            logger.info(f"[Loopback] Auto-detected: {loopback_devices[0].name}")
            return loopback_devices[0]

        # Fallback: use the default speaker's loopback
        try:
            speaker = sc.default_speaker()
            loopback = sc.get_microphone(speaker.name, include_loopback=True)
            logger.info(f"[Loopback] Using default speaker loopback: {loopback.name}")
            return loopback
        except Exception as e:
            logger.error(f"[Loopback] Could not find loopback device: {e}")
            raise RuntimeError(
                "No loopback device found. On Windows, ensure WASAPI is available. "
                "On macOS, install BlackHole (https://github.com/ExistentialAudio/BlackHole)."
            )

    # ── Capture Threads ────────────────────────────────────────────────────────

    def _capture_loop(self, device: Any, source_label: str, loop: asyncio.AbstractEventLoop):
        """Blocking capture loop — runs in a background thread."""
        logger.info(f"[{source_label}] Capture thread started.")
        try:
            with device.recorder(samplerate=self.sample_rate, channels=self.channels) as recorder:
                while self._running.is_set():
                    # Read a chunk of audio frames (blocking)
                    frames = recorder.record(numframes=self.chunk_size)
                    # Convert stereo → mono if needed
                    if frames.ndim > 1:
                        frames = frames.mean(axis=1)
                    # Normalize to float32 in [-1.0, 1.0]
                    audio_chunk = frames.astype(np.float32)
                    # Schedule queue.put_nowait on the event loop (thread-safe)
                    asyncio.run_coroutine_threadsafe(
                        self.audio_queue.put({"source": source_label, "data": audio_chunk}),
                        loop
                    )
        except Exception as e:
            logger.error(f"[{source_label}] Capture error: {e}")
        finally:
            logger.info(f"[{source_label}] Capture thread stopped.")

    # ── Public API ─────────────────────────────────────────────────────────────

    def start(self, loop: asyncio.AbstractEventLoop):
        """Start both capture threads."""
        self._running.set()
        
        self._mic_thread = threading.Thread(
            target=self._capture_loop,
            args=(self._mic_device, "mic", loop),
            daemon=True,
            name="MicCapture"
        )
        self._loopback_thread = threading.Thread(
            target=self._capture_loop,
            args=(self._loopback_device, "loopback", loop),
            daemon=True,
            name="LoopbackCapture"
        )
        
        self._mic_thread.start()
        self._loopback_thread.start()
        logger.success("[AudioCapture] Both capture threads running.")

    def stop(self):
        """Signal threads to stop."""
        self._running.clear()
        logger.info("[AudioCapture] Stopping capture threads...")

    @staticmethod
    def list_devices():
        """Utility: print all available audio devices."""
        print("\n── Microphone Devices ──────────────────")
        for m in sc.all_microphones():
            print(f"  {m.name}")
        print("\n── Loopback Devices ────────────────────")
        for m in sc.all_microphones(include_loopback=True):
            if "loopback" in m.name.lower():
                print(f"  {m.name}")
        print("\n── Speakers ────────────────────────────")
        for s in sc.all_speakers():
            print(f"  {s.name}")
        print()
