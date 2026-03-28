"""
backend/intelligence/context_manager.py
─────────────────────────────────────────
Maintains a rolling conversation window for the LLM.
Prevents context overflow by summarizing old turns when approaching token limits.

Architecture:
  - Full messages: recent N turns (sent verbatim to LLM)
  - Summary: older turns compressed into a single summary string
  - tiktoken: accurate token counting without model API calls
"""

import asyncio
import time
from typing import Any
from collections import deque
from dataclasses import dataclass, field

from loguru import logger

try:
    import tiktoken
    enc = tiktoken.get_encoding("cl100k_base")  # GPT-4 / Claude compatible
    def count_tokens(text: str) -> int:
        return len(enc.encode(text))
except ImportError:
    logger.warning("[Context] tiktoken not available, using word count approximation")
    def count_tokens(text: str) -> int:
        return len(text.split()) * 4 // 3

# ──────────────────────────────────────────────────────────────────────────────

MAX_CONTEXT_TOKENS = 6000     # Max tokens to keep in active context
SUMMARY_TRIGGER_TOKENS = 4000 # Start summarizing when over this limit
KEEP_RECENT_TURNS = 6         # Always keep the last N turns verbatim


@dataclass
class ConversationTurn:
    role: str          # "user" | "assistant"
    content: str
    timestamp: float = field(default_factory=time.monotonic)
    tokens: int = 0

    def __post_init__(self):
        self.tokens = count_tokens(self.content)


class ContextManager:
    """
    Manages the LLM conversation context with automatic summarization.
    
    Provides:
      - get_messages(): Full message list ready for LLM API call
      - add_turn(role, content): Append a new turn
      - total_tokens: Current token count
    """

    def __init__(self, max_tokens: int = MAX_CONTEXT_TOKENS):
        self.max_tokens = max_tokens
        self._turns: deque[ConversationTurn] = deque()
        self._summary: str = ""
        self._summary_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        turn_tokens = sum(t.tokens for t in self._turns)
        return turn_tokens + self._summary_tokens

    def add_turn(self, role: str, content: str):
        """Add a new conversation turn."""
        turn = ConversationTurn(role=role, content=content)
        self._turns.append(turn)
        logger.debug(f"[Context] Added {role} turn ({turn.tokens} tokens). Total: {self.total_tokens}")
        
        # Compress if approaching limit
        if self.total_tokens > SUMMARY_TRIGGER_TOKENS:
            self._compress_old_turns()

    def get_messages(self) -> list[dict]:
        """
        Returns the full message list for the LLM API.
        Older turns are represented by the summary injected as a system message.
        """
        messages = []
        
        # Inject compressed summary as context
        if self._summary:
            messages.append({
                "role": "system",
                "content": f"[Earlier conversation summary]: {self._summary}"
            })
        
        # Add recent verbatim turns
        for turn in self._turns:
            messages.append({"role": turn.role, "content": turn.content})
        
        return messages

    def clear(self):
        """Reset context completely."""
        self._turns.clear()
        self._summary = ""
        self._summary_tokens = 0
        logger.info("[Context] Context cleared.")

    def _compress_old_turns(self):
        """
        Compress oldest turns into a summary string.
        Keeps the last KEEP_RECENT_TURNS turns verbatim.
        Uses a simple extractive summary (no LLM call — keeps it fast).
        """
        if len(self._turns) <= KEEP_RECENT_TURNS:
            return

        # Separate old turns from recent ones
        turns_list = list(self._turns)
        old_turns = turns_list[:-KEEP_RECENT_TURNS]
        recent_turns = turns_list[-KEEP_RECENT_TURNS:]

        # Build extractive summary from old turns
        summary_pieces = []
        for turn in old_turns:
            prefix = "Q:" if turn.role == "user" else "A:"
            # Take first 100 chars of each turn
            snippet = turn.content[:120].replace("\n", " ")
            summary_pieces.append(f"{prefix} {snippet}...")

        new_summary_text = " | ".join(summary_pieces)
        
        # Merge with existing summary
        if self._summary:
            self._summary = f"{self._summary} ... {new_summary_text}"
        else:
            self._summary = new_summary_text
        
        self._summary_tokens = count_tokens(self._summary)
        self._turns = deque(recent_turns)
        
        logger.debug(
            f"[Context] Compressed {len(old_turns)} old turns into summary. "
            f"Active turns: {len(self._turns)}. Total tokens: {self.total_tokens}"
        )
