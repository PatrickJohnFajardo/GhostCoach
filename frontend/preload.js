/**
 * frontend/preload.js
 * ────────────────────
 * Electron Preload Script — Context Bridge
 *
 * Safely exposes specific Node/Electron APIs to the renderer process
 * without enabling full nodeIntegration (which would be a security risk).
 *
 * The renderer accesses all IPC via `window.ghostCoach.*`
 */

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('ghostCoach', {
  // ── Receive messages from main process ─────────────────────────────────────
  onWsMessage: (callback) => {
    ipcRenderer.on('ws-message', (event, data) => callback(data));
  },
  onWsStatus: (callback) => {
    ipcRenderer.on('ws-status', (event, data) => callback(data));
  },

  // ── Send messages to Python backend (via main process) ────────────────────
  sendToBackend: (data) => {
    ipcRenderer.send('ws-send', data);
  },

  // ── Mouse event passthrough (click-through toggle) ────────────────────────
  setIgnoreMouseEvents: (ignore) => {
    ipcRenderer.send('set-ignore-mouse-events', ignore);
  },

  // ── Window controls ────────────────────────────────────────────────────────
  resizeWindow: (width, height) => {
    ipcRenderer.send('resize-window', { width, height });
  },
  quitApp: () => {
    ipcRenderer.send('quit-app');
  },

  // ── Cleanup ────────────────────────────────────────────────────────────────
  removeAllListeners: (channel) => {
    ipcRenderer.removeAllListeners(channel);
  },
});
