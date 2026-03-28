/**
 * frontend/renderer/app.js
 * ─────────────────────────
 * Renderer process — GhostCoach UI Logic
 *
 * Connects to the Python backend via the preload IPC bridge.
 * Handles:
 *   - Real-time transcript rendering
 *   - Streaming token-by-token AI response display
 *   - Status indicators and connection management
 *   - Pause/Resume/Clear controls
 *   - Markdown-lite rendering for AI suggestions
 */

'use strict';

// ── DOM Elements ──────────────────────────────────────────────────────────────

const statusDot   = document.getElementById('statusDot');
const statusText  = document.getElementById('statusText');
const transcriptBody = document.getElementById('transcriptBody');
const aiBody      = document.getElementById('aiBody');
const thinkingIndicator = document.getElementById('thinkingIndicator');
const btnPause    = document.getElementById('btnPause');
const btnClear    = document.getElementById('btnClear');
const btnMinimize = document.getElementById('btnMinimize');
const btnClose    = document.getElementById('btnClose');
const recBadge    = document.querySelector('.recording-badge');

// ── State ──────────────────────────────────────────────────────────────────────

let isPaused = false;
let isStreaming = false;
let currentStreamElement = null;
let currentStreamText = '';
let transcriptCount = 0;
const MAX_TRANSCRIPT_ENTRIES = 30;
const MAX_AI_RESPONSES = 10;

// ── WebSocket Message Handler ──────────────────────────────────────────────────

window.ghostCoach.onWsMessage((data) => {
  switch (data.type) {
    case 'transcript':
      handleTranscript(data.text);
      break;

    case 'ai_start':
      handleAiStart(data.transcript);
      break;

    case 'ai_token':
      handleAiToken(data.token);
      break;

    case 'ai_complete':
      handleAiComplete(data.full_response);
      break;

    case 'ai_error':
      handleAiError(data.message);
      break;

    case 'status':
      updateStatus(data.state);
      break;

    case 'context_cleared':
      showToast('Context cleared');
      clearAiPane();
      break;

    case 'pong':
      // Heartbeat response
      break;
  }
});

// ── Connection Status ──────────────────────────────────────────────────────────

window.ghostCoach.onWsStatus((status) => {
  if (status.connected) {
    setConnectionState('connected');
  } else {
    setConnectionState('disconnected');
  }
});

function setConnectionState(state) {
  statusDot.className = `status-dot ${state}`;
  if (state === 'connected') {
    statusText.textContent = 'Connected';
  } else if (state === 'disconnected') {
    statusText.textContent = 'Reconnecting...';
    updateStatus('idle');
  }
}

// ── Status Updates ─────────────────────────────────────────────────────────────

function updateStatus(state) {
  statusDot.className = `status-dot ${state}`;
  const labels = {
    listening: '● Listening',
    processing: '◌ Processing',
    paused: '⏸ Paused',
    idle: '○ Idle',
  };
  statusText.textContent = labels[state] || state;

  if (state === 'listening') {
    recBadge.classList.remove('hidden');
  } else {
    recBadge.classList.add('hidden');
  }
}

// ── Transcript Rendering ───────────────────────────────────────────────────────

function handleTranscript(text) {
  if (!text || text.trim().length < 3) return;

  // Remove placeholder
  const placeholder = transcriptBody.querySelector('.placeholder-text');
  if (placeholder) placeholder.remove();

  // Trim old entries
  const existing = transcriptBody.querySelectorAll('.transcript-entry');
  if (existing.length >= MAX_TRANSCRIPT_ENTRIES) {
    existing[0].remove();
  }

  const entry = document.createElement('div');
  entry.className = 'transcript-entry';
  entry.textContent = text;
  transcriptBody.appendChild(entry);

  // Auto-scroll to bottom
  transcriptBody.scrollTop = transcriptBody.scrollHeight;
  transcriptCount++;
}

// ── AI Response Rendering — Streaming ─────────────────────────────────────────

function handleAiStart(triggerText) {
  updateStatus('processing');
  thinkingIndicator.classList.add('active');
  isStreaming = true;
  currentStreamText = '';

  // Remove placeholder
  const placeholder = aiBody.querySelector('.placeholder-text');
  if (placeholder) placeholder.remove();

  // Trim old responses
  const existing = aiBody.querySelectorAll('.ai-response');
  if (existing.length >= MAX_AI_RESPONSES) {
    existing[0].remove();
  }

  // Create streaming response element
  currentStreamElement = document.createElement('div');
  currentStreamElement.className = 'ai-response streaming';
  currentStreamElement.innerHTML = '';
  aiBody.appendChild(currentStreamElement);

  // Auto-scroll
  aiBody.scrollTop = aiBody.scrollHeight;
}

function handleAiToken(token) {
  if (!currentStreamElement || !isStreaming) return;

  currentStreamText += token;
  currentStreamElement.innerHTML = renderMarkdownLite(currentStreamText);
  aiBody.scrollTop = aiBody.scrollHeight;
}

function handleAiComplete(fullResponse) {
  thinkingIndicator.classList.remove('active');
  updateStatus('listening');
  isStreaming = false;

  if (currentStreamElement) {
    currentStreamElement.classList.remove('streaming');
    currentStreamElement.innerHTML = renderMarkdownLite(fullResponse || currentStreamText);
    currentStreamElement = null;
    currentStreamText = '';
  }

  aiBody.scrollTop = aiBody.scrollHeight;
}

function handleAiError(message) {
  thinkingIndicator.classList.remove('active');
  updateStatus('listening');
  isStreaming = false;

  if (currentStreamElement) {
    currentStreamElement.classList.remove('streaming');
    currentStreamElement.classList.add('error');
    currentStreamElement.textContent = `⚠ Error: ${message}`;
    currentStreamElement = null;
  }
}

// ── Markdown-Lite Renderer ────────────────────────────────────────────────────
// Renders a subset of markdown: **bold**, bullet points (•), newlines

function renderMarkdownLite(text) {
  if (!text) return '';

  let html = text
    // Escape HTML
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    // **STAR: text** → styled
    .replace(/\*\*([^*]+):\*\*/g, '<strong>$1:</strong>')
    // **bold** → bold
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    // Bullet points starting with • or -
    .replace(/^[•\-]\s+/gm, '<span style="color:var(--accent-ai)">▸</span> ')
    // "Bonus:" keyword
    .replace(/\bBonus:/g, '<span style="color:var(--accent-bright);font-weight:600">✦ Bonus:</span>')
    // Newlines → <br>
    .replace(/\n/g, '<br>');

  return html;
}

// ── Controls ──────────────────────────────────────────────────────────────────

btnPause.addEventListener('click', () => {
  isPaused = !isPaused;

  if (isPaused) {
    window.ghostCoach.sendToBackend({ type: 'pause' });
    btnPause.textContent = '▶';
    btnPause.classList.add('active');
    updateStatus('paused');
  } else {
    window.ghostCoach.sendToBackend({ type: 'resume' });
    btnPause.textContent = '⏸';
    btnPause.classList.remove('active');
    updateStatus('listening');
  }
});

btnClear.addEventListener('click', () => {
  window.ghostCoach.sendToBackend({ type: 'clear_context' });
  clearAiPane();
  showToast('Context cleared');
});

btnMinimize.addEventListener('click', () => {
  // The main process will handle hiding via the global shortcut
  // This just triggers the hide from the renderer
  document.body.style.opacity = '0';
  setTimeout(() => { document.body.style.opacity = '1'; }, 200);
});

btnClose.addEventListener('click', () => {
  window.ghostCoach.quitApp();
});

// ── Helper Functions ───────────────────────────────────────────────────────────

function clearAiPane() {
  const existing = aiBody.querySelectorAll('.ai-response');
  existing.forEach(el => el.remove());
  if (aiBody.querySelectorAll('.ai-response').length === 0) {
    aiBody.innerHTML = '<div class="placeholder-text">AI suggestions will appear here...</div>';
  }
}

function showToast(message) {
  const toast = document.createElement('div');
  toast.textContent = message;
  toast.style.cssText = `
    position: fixed; bottom: 20px; left: 50%; transform: translateX(-50%);
    background: rgba(124, 58, 237, 0.9); color: white; padding: 6px 16px;
    border-radius: 20px; font-size: 11px; font-weight: 600;
    z-index: 9999; opacity: 0; transition: opacity 0.2s;
    white-space: nowrap; pointer-events: none;
  `;
  document.body.appendChild(toast);
  requestAnimationFrame(() => { toast.style.opacity = '1'; });
  setTimeout(() => {
    toast.style.opacity = '0';
    setTimeout(() => toast.remove(), 300);
  }, 2000);
}

// ── Hover: Enable Mouse Interaction ───────────────────────────────────────────
// The overlay starts click-through (setIgnoreMouseEvents = true in main.js)
// When the user hovers over it, we enable interaction temporarily.

document.addEventListener('mouseenter', () => {
  window.ghostCoach.setIgnoreMouseEvents(false);
});

document.addEventListener('mouseleave', () => {
  window.ghostCoach.setIgnoreMouseEvents(true);
});

// ── Heartbeat ─────────────────────────────────────────────────────────────────
setInterval(() => {
  window.ghostCoach.sendToBackend({ type: 'ping' });
}, 15000);

// ── Init ──────────────────────────────────────────────────────────────────────
console.log('[GhostCoach] Renderer initialized. Waiting for backend...');
updateStatus('idle');
