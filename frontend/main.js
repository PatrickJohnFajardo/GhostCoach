/**
 * frontend/main.js
 * ─────────────────
 * Electron Main Process — GhostCoach Stealth Overlay
 *
 * ★ CRITICAL STEALTH IMPLEMENTATION ★
 * ─────────────────────────────────────────────────────────────────────────────
 * Windows: SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)
 *   - Excludes the window from ALL screen capture:
 *     → OBS, Zoom, Teams, Google Meet, Loom, Windows Snipping Tool
 *   - Implemented via Electron's built-in win.setContentProtection(true)
 *     which maps to SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) on Win10 2004+
 *
 * macOS: NSWindow sharingType = NSWindowSharingNone
 *   - Prevents the window from appearing in any screen recording or screenshot
 *   - Implemented via the same win.setContentProtection(true) call on macOS
 *
 * IMPORTANT: Content protection works ONLY on the main display in some
 * screen-sharing implementations. Always test with your specific sharing software.
 * ─────────────────────────────────────────────────────────────────────────────
 */

const { app, BrowserWindow, ipcMain, screen, globalShortcut } = require('electron');
const path = require('path');
const WebSocket = require('ws');

// ── Constants ──────────────────────────────────────────────────────────────────

const WS_URL = 'ws://localhost:8765';
const WS_RECONNECT_INTERVAL_MS = 3000;
const DEV_MODE = process.argv.includes('--dev');

// ── State ──────────────────────────────────────────────────────────────────────

let mainWindow = null;
let wsClient = null;
let wsReconnectTimer = null;

// ── Window Creation ────────────────────────────────────────────────────────────

function createWindow() {
  const { width: screenWidth, height: screenHeight } = screen.getPrimaryDisplay().workAreaSize;

  mainWindow = new BrowserWindow({
    // ── Dimensions & Position ────────────────────────────────────────────────
    width: 480,
    height: 700,
    x: 40,
    y: 40,

    // ── Window Behavior ──────────────────────────────────────────────────────
    alwaysOnTop: true,            // Float above all other windows (including video call UIs)
    frame: false,                 // No title bar — purely custom UI
    transparent: true,            // Allow semi-transparent background
    resizable: true,
    movable: true,
    skipTaskbar: true,            // Hide from Windows taskbar (extra stealthiness)
    focusable: false,             // Critical: allow click-through to the app beneath
                                  // (set to true when user clicks into the overlay)

    // ── Security ─────────────────────────────────────────────────────────────
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,     // Security: isolate renderer context
      nodeIntegration: false,     // Security: no direct Node.js in renderer
      sandbox: false,             // Required for preload IPC bridge
    },

    // ── Visual ───────────────────────────────────────────────────────────────
    backgroundColor: '#00000000', // Fully transparent initial background
    hasShadow: false,
    titleBarStyle: 'hidden',
    vibrancy: 'dark',             // macOS: native blur effect
  });

  // ─────────────────────────────────────────────────────────────────────────
  //  🔒 STEALTH MODE — THE KEY IMPLEMENTATION
  //  setContentProtection(true) maps to:
  //    Windows: SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) [Win10 2004+]
  //    macOS:   [NSWindow setSharingType: NSWindowSharingNone]
  //
  //  This makes the window appear BLACK/INVISIBLE in:
  //    - Zoom screen share
  //    - Microsoft Teams screen share
  //    - Google Meet screen share
  //    - OBS Studio
  //    - Windows Snipping Tool / PrintScreen
  //    - macOS Screenshot utility
  // ─────────────────────────────────────────────────────────────────────────
  mainWindow.setContentProtection(true);

  // Always on top — level 'screen-saver' is the highest on Windows/macOS
  mainWindow.setAlwaysOnTop(true, 'screen-saver', 1);

  // Load the renderer
  mainWindow.loadFile(path.join(__dirname, 'renderer', 'index.html'));

  // Open DevTools only in dev mode
  if (DEV_MODE) {
    mainWindow.webContents.openDevTools({ mode: 'detach' });
    // Note: DevTools window does NOT have content protection
  }

  // Handle window close
  mainWindow.on('closed', () => {
    mainWindow = null;
    disconnectWS();
  });

  // Make window click-through by default (pass clicks to underlying app)
  // The renderer will toggle this via IPC when the overlay is focused
  mainWindow.setIgnoreMouseEvents(true, { forward: true });

  console.log('[Main] GhostCoach window created with stealth mode enabled.');
}

// ── IPC Handlers ──────────────────────────────────────────────────────────────

// Toggle mouse passthrough (renderer calls this when overlay is focused/blurred)
ipcMain.on('set-ignore-mouse-events', (event, ignore) => {
  if (mainWindow) {
    mainWindow.setIgnoreMouseEvents(ignore, { forward: true });
  }
});

// Resize overlay from renderer
ipcMain.on('resize-window', (event, { width, height }) => {
  if (mainWindow) {
    mainWindow.setSize(width, height, true);
  }
});

// Send message to Python backend via WebSocket
ipcMain.on('ws-send', (event, data) => {
  sendToBackend(data);
});

// Quit app
ipcMain.on('quit-app', () => {
  app.quit();
});

// ── WebSocket Client (→ Python Backend) ───────────────────────────────────────

function connectWS() {
  if (wsClient && wsClient.readyState === WebSocket.OPEN) return;

  console.log(`[WS] Connecting to Python backend at ${WS_URL}...`);

  wsClient = new WebSocket(WS_URL);

  wsClient.on('open', () => {
    console.log('[WS] Connected to Python backend.');
    if (wsReconnectTimer) {
      clearTimeout(wsReconnectTimer);
      wsReconnectTimer = null;
    }
    sendToRenderer('ws-status', { connected: true });
  });

  wsClient.on('message', (rawData) => {
    try {
      const data = JSON.parse(rawData.toString());
      sendToRenderer('ws-message', data);
    } catch (err) {
      console.error('[WS] Failed to parse message:', err);
    }
  });

  wsClient.on('error', (err) => {
    console.error('[WS] Connection error:', err.message);
    sendToRenderer('ws-status', { connected: false, error: err.message });
  });

  wsClient.on('close', () => {
    console.log('[WS] Disconnected from backend. Reconnecting...');
    sendToRenderer('ws-status', { connected: false });
    scheduleReconnect();
  });
}

function disconnectWS() {
  if (wsReconnectTimer) {
    clearTimeout(wsReconnectTimer);
    wsReconnectTimer = null;
  }
  if (wsClient) {
    wsClient.close();
    wsClient = null;
  }
}

function scheduleReconnect() {
  if (!wsReconnectTimer) {
    wsReconnectTimer = setTimeout(connectWS, WS_RECONNECT_INTERVAL_MS);
  }
}

function sendToBackend(data) {
  if (wsClient && wsClient.readyState === WebSocket.OPEN) {
    wsClient.send(JSON.stringify(data));
  }
}

function sendToRenderer(channel, data) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send(channel, data);
  }
}

// ── Global Shortcuts ──────────────────────────────────────────────────────────

function registerShortcuts() {
  // Toggle overlay visibility
  globalShortcut.register('CommandOrControl+Shift+G', () => {
    if (mainWindow) {
      if (mainWindow.isVisible()) {
        mainWindow.hide();
      } else {
        mainWindow.show();
      }
    }
  });

  // Clear AI context
  globalShortcut.register('CommandOrControl+Shift+C', () => {
    sendToBackend({ type: 'clear_context' });
    sendToRenderer('ws-message', { type: 'context_cleared' });
  });

  console.log('[Main] Global shortcuts registered: Ctrl+Shift+G (toggle), Ctrl+Shift+C (clear)');
}

// ── App Lifecycle ──────────────────────────────────────────────────────────────

app.whenReady().then(() => {
  createWindow();
  registerShortcuts();
  connectWS();

  app.on('activate', () => {
    // macOS: re-create window if dock icon clicked
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on('window-all-closed', () => {
  disconnectWS();
  globalShortcut.unregisterAll();
  if (process.platform !== 'darwin') {
    app.quit();
  }
});

app.on('will-quit', () => {
  globalShortcut.unregisterAll();
});
