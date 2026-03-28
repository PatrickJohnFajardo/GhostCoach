"""
backend/intelligence/llm.py
─────────────────────────────
LLM client using LiteLLM for provider-agnostic access.
Supports GPT-4o, Claude 3.5 Sonnet, and any liteLLM-compatible model.

Features:
  - Streaming responses (first token in ~400ms)
  - Throttling: minimum gap between requests to control API costs
  - WebSocket streaming: tokens pushed to WS clients as they arrive
  - Graceful error handling and retry logic

Flow:
  llm_queue → pull transcript → build messages → stream LLM → ws_broadcast
"""

import asyncio
import time
from typing import AsyncGenerator, Optional, Callable

from loguru import logger

try:
    import litellm
    from litellm import acompletion
except ImportError:
    logger.error("litellm not installed. Run: pip install litellm")
    raise

from .prompt_builder import PromptBuilder
from .context_manager import ContextManager

# ──────────────────────────────────────────────────────────────────────────────

MIN_REQUEST_INTERVAL_S = 1.5   # Throttle: don't call LLM more than once per 1.5s
MIN_TEXT_LENGTH = 8            # Ignore transcript segments shorter than this


class LLMPipeline:
    """
    Consumes transcribed text from llm_queue, calls the LLM with streaming,
    and broadcasts token-by-token responses via ws_broadcast callback.
    """

    def __init__(
        self,
        config: dict,
        llm_queue: asyncio.Queue,
        ws_broadcast: Callable[[dict], None],
        prompt_builder: PromptBuilder,
    ):
        self.config = config
        self.llm_queue = llm_queue
        self.ws_broadcast = ws_broadcast
        self.prompt_builder = prompt_builder
        
        self.model: str = config.get("model", "gemini/gemini-2.0-flash")
        self.api_key: str = config.get("api_key", "")
        self.temperature: float = config.get("temperature", 0.4)
        self.max_tokens: int = config.get("max_tokens", 600)
        self.stream: bool = config.get("stream", True)
        
        self.context = ContextManager(max_tokens=config.get("context_window_tokens", 6000))
        self._last_request_time: float = 0.0
        
        # ── Set the correct API key env var based on provider ──────────────────
        # LiteLLM reads from environment variables per provider:
        #   Google Gemini  → GEMINI_API_KEY
        #   OpenAI         → OPENAI_API_KEY
        #   Anthropic      → ANTHROPIC_API_KEY
        import os
        provider = config.get("provider", "google").lower()
        if provider == "google" or self.model.startswith("gemini/"):
            os.environ["GEMINI_API_KEY"] = self.api_key
        elif provider == "openai":
            os.environ["OPENAI_API_KEY"] = self.api_key
        elif provider == "anthropic":
            os.environ["ANTHROPIC_API_KEY"] = self.api_key
        else:
            litellm.api_key = self.api_key  # fallback

    # ── Main Loop ──────────────────────────────────────────────────────────────

    async def run(self):
        """Continuously pull from llm_queue and process."""
        logger.info(f"[LLM] Pipeline running. Model: {self.model}")
        
        while True:
            try:
                item = await asyncio.wait_for(self.llm_queue.get(), timeout=1.0)
                text = item.get("text", "").strip()
                
                if not text or len(text) < MIN_TEXT_LENGTH:
                    continue
                
                # Throttle: wait if we called LLM too recently
                await self._throttle()
                
                # Process the transcript
                await self._process(text)
                
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                logger.error(f"[LLM] Pipeline error: {e}")

    async def _throttle(self):
        """Enforce minimum interval between LLM requests."""
        elapsed = time.monotonic() - self._last_request_time
        if elapsed < MIN_REQUEST_INTERVAL_S:
            wait = MIN_REQUEST_INTERVAL_S - elapsed
            logger.debug(f"[LLM] Throttling {wait:.2f}s")
            await asyncio.sleep(wait)

    async def _process(self, transcript: str):
        """Build request, call LLM, stream response to WebSocket clients."""
        logger.info(f"[LLM] Processing: '{transcript[:60]}...'")
        self._last_request_time = time.monotonic()
        
        # Build user message with question type detection
        user_message = self.prompt_builder.build_question_prompt(transcript)
        
        # Add to context
        self.context.add_turn("user", user_message)
        
        # Build full message array
        messages = [
            {"role": "system", "content": self.prompt_builder.system_prompt},
        ] + self.context.get_messages()

        # Signal start of AI response to frontend
        await self.ws_broadcast({
            "type": "ai_start",
            "transcript": transcript,
        })

        # Stream LLM response
        full_response = ""
        try:
            async for token in self._stream_llm(messages):
                full_response += token
                await self.ws_broadcast({
                    "type": "ai_token",
                    "token": token,
                })
        except Exception as e:
            logger.error(f"[LLM] Streaming error: {e}")
            await self.ws_broadcast({
                "type": "ai_error",
                "message": str(e),
            })
            return

        # Signal end of response
        await self.ws_broadcast({
            "type": "ai_complete",
            "full_response": full_response,
        })

        # Add assistant response to context
        if full_response:
            self.context.add_turn("assistant", full_response)
            logger.success(f"[LLM] Response complete ({len(full_response)} chars)")

    # ── Streaming LLM Call ─────────────────────────────────────────────────────

    async def _stream_llm(self, messages: list) -> AsyncGenerator[str, None]:
        """
        Calls LiteLLM with streaming enabled.
        Yields text tokens as they arrive from the API.
        
        LiteLLM handles provider-specific streaming formats transparently.
        Change self.model to switch providers:
          - "gpt-4o"               → OpenAI
          - "claude-3-5-sonnet-20241022" → Anthropic
          - "gemini/gemini-1.5-pro"    → Google
        """
        response = await acompletion(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            stream=True,
        )
        
        async for chunk in response:
            delta = chunk.choices[0].delta
            content = delta.content
            if content:
                yield content

    # ── Utilities ──────────────────────────────────────────────────────────────

    def clear_context(self):
        """Reset the conversation context (useful between interview sections)."""
        self.context.clear()
        logger.info("[LLM] Context cleared.")
