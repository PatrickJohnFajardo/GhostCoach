"""
backend/server/ws_server.py
────────────────────────────
WebSocket server bridging the Python AI pipeline with the Electron frontend.

Protocol:
  Python → Electron:
    { "type": "transcript",     "text": str }
    { "type": "ai_start",       "transcript": str }
    { "type": "ai_token",       "token": str }
    { "type": "ai_complete",    "full_response": str }
    { "type": "ai_error",       "message": str }
    { "type": "status",         "state": "listening" | "processing" | "idle" }

  Electron → Python:
    { "type": "clear_context" }
    { "type": "pause" }
    { "type": "resume" }
    { "type": "ping" }
"""

import asyncio
import json
from typing import Set, Optional, Callable

import websockets
from websockets.server import WebSocketServerProtocol
from loguru import logger

# ──────────────────────────────────────────────────────────────────────────────


class WebSocketServer:
    """
    Multi-client WebSocket broadcast server.
    Electron frontend connects here for live data streaming.
    """

    def __init__(self, host: str = "localhost", port: int = 8765):
        self.host = host
        self.port = port
        self._clients: Set[WebSocketServerProtocol] = set()
        self._on_message_callback: Optional[Callable] = None
        self._server = None

    def set_message_handler(self, callback: Callable):
        """Register a callback for messages received FROM the frontend."""
        self._on_message_callback = callback

    async def broadcast(self, message: dict):
        """Send a JSON message to ALL connected frontend clients."""
        if not self._clients:
            return
        
        payload = json.dumps(message)
        disconnected = set()
        
        for ws in self._clients:
            try:
                await ws.send(payload)
            except websockets.ConnectionClosed:
                disconnected.add(ws)
        
        # Cleanup disconnected clients
        self._clients -= disconnected

    async def _handler(self, ws: WebSocketServerProtocol):
        """Handle a new WebSocket connection."""
        client_id = id(ws)
        self._clients.add(ws)
        logger.info(f"[WS] Client connected: #{client_id}. Total: {len(self._clients)}")
        
        # Send current status on connect
        await ws.send(json.dumps({"type": "status", "state": "listening"}))
        
        try:
            async for raw_message in ws:
                await self._handle_incoming(raw_message)
        except websockets.ConnectionClosed:
            pass
        finally:
            self._clients.discard(ws)
            logger.info(f"[WS] Client disconnected: #{client_id}. Total: {len(self._clients)}")

    async def _handle_incoming(self, raw: str):
        """Parse and dispatch incoming messages from frontend."""
        try:
            data = json.loads(raw)
            msg_type = data.get("type")
            logger.debug(f"[WS] Received from frontend: {msg_type}")
            
            if self._on_message_callback:
                await self._on_message_callback(data)
        except json.JSONDecodeError:
            logger.warning(f"[WS] Invalid JSON from frontend: {raw[:100]}")

    async def start(self):
        """Start the WebSocket server."""
        self._server = await websockets.serve(
            self._handler,
            self.host,
            self.port,
            ping_interval=20,
            ping_timeout=10,
        )
        logger.success(f"[WS] Server listening on ws://{self.host}:{self.port}")

    async def stop(self):
        """Stop the WebSocket server."""
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            logger.info("[WS] Server stopped.")
