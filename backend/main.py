"""
backend/main.py
────────────────
GhostCoach — Main Backend Entry Point

Orchestrates the full audio-to-AI pipeline:

  [Mic + Loopback Audio]
         ↓
  [AudioCapture] → audio_queue
         ↓
  [AudioMixer]   → transcript_queue (speech segments)
         ↓
  [TranscriptionEngine] → llm_queue (text)
         ↓
  [LLMPipeline]  → WebSocket broadcast
         ↓
  [Electron Frontend]

All stages run as concurrent asyncio tasks.
"""

import asyncio
import json
import signal
import sys
from pathlib import Path

from loguru import logger

# Configure logging
logger.remove()
logger.add(sys.stderr, format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | {message}", level="DEBUG")
logger.add("logs/backend.log", rotation="10 MB", level="INFO")

# ── Imports ────────────────────────────────────────────────────────────────────
from audio.capture import AudioCapture
from audio.mixer import AudioMixer
from transcription.engine import TranscriptionEngine
from intelligence.llm import LLMPipeline
from intelligence.prompt_builder import PromptBuilder
from server.ws_server import WebSocketServer

# ──────────────────────────────────────────────────────────────────────────────

def load_config() -> dict:
    """Load configuration from config/settings.json."""
    config_path = Path(__file__).parent.parent / "config" / "settings.json"
    if not config_path.exists():
        logger.error(f"Config not found at {config_path}")
        sys.exit(1)
    
    with open(config_path, "r") as f:
        config = json.load(f)
    
    logger.info(f"[Main] Config loaded: model={config['llm']['model']}, stt={config['transcription']['engine']}")
    return config


class GhostCoach:
    """Main application orchestrator."""

    def __init__(self):
        self.config = load_config()
        self.running = False

        # Shared async queues (pipeline stages communicate via these)
        self.audio_queue: asyncio.Queue = asyncio.Queue(maxsize=200)      # Raw audio chunks
        self.transcript_queue: asyncio.Queue = asyncio.Queue(maxsize=50)  # Speech segments (numpy)
        self.llm_queue: asyncio.Queue = asyncio.Queue(maxsize=20)         # Transcribed text

        # Initialize components
        self._setup_components()

    def _setup_components(self):
        """Initialize all pipeline components."""
        config = self.config
        
        # WebSocket Server
        self.ws_server = WebSocketServer(
            host="localhost",
            port=config["app"]["ws_port"],
        )
        
        # Audio Capture (mic + loopback)
        self.audio_capture = AudioCapture(
            config=config["audio"],
            audio_queue=self.audio_queue,
        )
        
        # Audio Mixer + VAD
        self.audio_mixer = AudioMixer(
            audio_queue=self.audio_queue,
            transcript_queue=self.transcript_queue,
            config=config["audio"],
        )
        
        # Prompt Builder (loads job description)
        jd_path = str(Path(__file__).parent.parent / config.get("job_description_path", "config/job_description.txt"))
        self.prompt_builder = PromptBuilder(job_description_path=jd_path)
        
        # Transcription Engine
        self.stt = TranscriptionEngine(
            config=config["transcription"],
            transcript_queue=self.transcript_queue,
            llm_queue=self.llm_queue,
            ws_broadcast=self.ws_server.broadcast,
        )
        
        # LLM Pipeline
        self.llm = LLMPipeline(
            config=config["llm"],
            llm_queue=self.llm_queue,
            ws_broadcast=self.ws_server.broadcast,
            prompt_builder=self.prompt_builder,
        )

        # Register WebSocket message handler
        self.ws_server.set_message_handler(self._handle_frontend_message)

        logger.success("[Main] All components initialized.")

    # ── Frontend Message Handler ───────────────────────────────────────────────

    async def _handle_frontend_message(self, data: dict):
        """Handle messages received FROM the Electron frontend."""
        msg_type = data.get("type")
        
        if msg_type == "clear_context":
            self.llm.clear_context()
            logger.info("[Main] Context cleared by user.")
        
        elif msg_type == "pause":
            self.audio_capture.stop()
            await self.ws_server.broadcast({"type": "status", "state": "paused"})
            logger.info("[Main] Audio capture paused.")
        
        elif msg_type == "resume":
            loop = asyncio.get_event_loop()
            self.audio_capture.start(loop)
            await self.ws_server.broadcast({"type": "status", "state": "listening"})
            logger.info("[Main] Audio capture resumed.")
        
        elif msg_type == "ping":
            await self.ws_server.broadcast({"type": "pong"})
        
        else:
            logger.warning(f"[Main] Unknown message type from frontend: {msg_type}")

    # ── Startup ───────────────────────────────────────────────────────────────

    async def start(self):
        """Start all async tasks and the audio capture threads."""
        logger.info("[Main] Starting GhostCoach...")
        self.running = True

        # Start WebSocket server
        await self.ws_server.start()

        # Load STT model (blocks until loaded)
        logger.info("[Main] Loading STT model (this may take a moment)...")
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, self.stt.initialize)

        # Broadcast ready status
        await self.ws_server.broadcast({"type": "status", "state": "listening"})

        # Start audio capture threads (non-blocking, run in background threads)
        self.audio_capture.start(loop)

        # Run all async pipeline stages as concurrent tasks
        logger.success("[Main] 🎙️ GhostCoach is listening. Going stealth...")

        await asyncio.gather(
            self.audio_mixer.run(),        # Mixes mic + loopback
            self.stt.run(),                # Transcribes speech segments
            self.llm.run(),                # LLM suggestions pipeline
            self._broadcast_transcripts(), # Forward transcripts to frontend
        )

    async def _broadcast_transcripts(self):
        """
        Monitor the llm_queue to broadcast raw transcripts to the frontend
        (before LLM processing, so the transcript pane updates instantly).
        """
        # This is a proxy — the LLMPipeline will also consume from llm_queue.
        # We use a separate mechanism here: STT → ws_broadcast directly.
        # The TranscriptionEngine already handles this via ws_broadcast.
        # This task is a placeholder for additional transcript forwarding logic.
        while True:
            await asyncio.sleep(5)

    # ── Shutdown ──────────────────────────────────────────────────────────────

    async def shutdown(self):
        """Gracefully stop all components."""
        logger.info("[Main] Shutting down...")
        self.running = False
        self.audio_capture.stop()
        await self.ws_server.stop()
        logger.success("[Main] Shutdown complete.")


# ── Entry Point ────────────────────────────────────────────────────────────────

async def main():
    app = GhostCoach()
    
    try:
        await app.start()
    except KeyboardInterrupt:
        logger.info("[Main] Interrupt received. Shutting down...")
        await app.shutdown()


if __name__ == "__main__":
    # Print available audio devices before starting
    from audio.capture import AudioCapture
    print("\n" + "="*50)
    print("  GhostCoach — Available Audio Devices")
    print("="*50)
    AudioCapture.list_devices()
    print("="*50 + "\n")
    
    asyncio.run(main())
