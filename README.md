# 🎙️ GhostCoach — Real-Time AI Interview Assistant

A stealth desktop overlay that listens to your interview in real time, transcribes it, and feeds AI-generated STAR-method answers directly to you — **invisible to screen sharing and recording software**.

---

## 🏗️ Architecture Overview

```
AI_interview/
├── backend/                    # Python audio + AI pipeline
│   ├── main.py                 # Entry point, orchestrates all modules
│   ├── audio/
│   │   ├── capture.py          # Loopback + mic capture (SoundCard/PyAudio)
│   │   └── mixer.py            # Merges mic + system audio streams
│   ├── transcription/
│   │   ├── engine.py           # STT dispatcher (Faster-Whisper / Deepgram)
│   │   ├── faster_whisper.py   # Local model transcription
│   │   └── deepgram.py         # Deepgram streaming API
│   ├── intelligence/
│   │   ├── llm.py              # LLM client (GPT-4o / Claude 3.5)
│   │   ├── prompt_builder.py   # Dynamic system prompt + STAR formatter
│   │   └── context_manager.py  # Rolling conversation context window
│   └── server/
│       ├── ws_server.py        # WebSocket server → Electron frontend
│       └── api.py              # REST endpoints for config/control
├── frontend/                   # Electron stealth overlay
│   ├── package.json
│   ├── main.js                 # Electron main process (stealth window)
│   ├── preload.js              # Context bridge: secure IPC
│   └── renderer/
│       ├── index.html
│       ├── app.js
│       └── styles.css
├── config/
│   ├── settings.json           # User config (API keys, model, job desc)
│   └── job_description.txt     # Target job description for AI context
├── requirements.txt
└── README.md
```

---

## ⚡ Quick Start

### 1. Install Python dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure settings
Edit `config/settings.json` with your API keys and job description path.

### 3. Start the Python backend
```bash
python backend/main.py
```

### 4. Launch the Electron overlay
```bash
cd frontend
npm install
npm start
```

---

## 🔑 Key Features

| Feature | Implementation |
|---|---|
| Loopback Audio | `soundcard` (no virtual cable needed) |
| Local STT | `faster-whisper` (medium model, GPU/CPU) |
| Cloud STT | Deepgram Nova-2 streaming WebSocket |
| AI Engine | GPT-4o / Claude 3.5 Sonnet via LiteLLM |
| Stealth Window | `SetWindowDisplayAffinity` (WDA_EXCLUDEFROMCAPTURE) |
| IPC | Python ↔ Electron via WebSocket on localhost |

---

## ⚠️ Legal & Ethical Notice

This tool is designed for **personal interview preparation practice**. Always disclose any AI assistance as required by your jurisdiction and the terms of the interviewing organization.
