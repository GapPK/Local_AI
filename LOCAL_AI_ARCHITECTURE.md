## Local AI Chatbot Roadmap

This project now supports a stronger "prototype-to-usable" path and can be extended into a more ChatGPT-like local assistant for radiation training.

### 1. Immediate path: improve the current local app

Goal: keep the stack simple enough for a single client machine.

Recommended stack:
- `PyQt5` desktop client
- `FastAPI` local API
- `Ollama` for local LLM inference
- `sessions.json` for local chat persistence

What the updated code now does:
- Stores and reloads chat sessions on the client
- Sends conversation history instead of only the last prompt
- Uses a domain-specific system prompt for radiation training
- Streams responses without blocking the PyQt UI thread
- Adds a health endpoint and clearer connection errors

Best next upgrades on this path:
- Add chat rename, delete, and export
- Add a settings screen for model selection and endpoint config
- Add prompt modes: `training`, `quiz`, `scenario`, `safety-check`
- Add logging for failed requests and model latency
- Add packaged startup scripts for `Ollama` + `FastAPI` + client launcher

### 2. Full path: build a ChatGPT-like local assistant

Goal: package a richer assistant for training labs or multiple client devices.

Recommended architecture:

1. Desktop/UI layer
- PyQt or Electron/Tauri frontend
- Sidebar conversations
- Markdown rendering
- Attachments and image viewing for X-ray examples or protocols
- Instructor/admin settings panel

2. Local application service
- FastAPI backend running on the same machine
- Authentication optional for shared devices
- Session store in SQLite instead of JSON
- Conversation metadata, audit logs, and mode selection

3. LLM orchestration layer
- Ollama or `llama.cpp` local runtime
- Separate prompt templates for:
  - tutoring
  - viva/mock oral exam
  - procedure walkthrough
  - radiation safety checklist
  - incident debrief simulation
- Guardrails for unsafe or ambiguous requests

4. Knowledge layer
- Local document ingestion for SOPs, radiation safety manuals, machine guides, QA checklists, and exam prep material
- Embeddings + vector DB such as Chroma or FAISS
- Retrieval-augmented generation so answers can cite local training documents

5. Evaluation layer
- Golden test prompts for radiography, CT basics, radiation physics, and safety
- Response scoring for factuality, completeness, and safety framing
- Offline regression tests before shipping to client machines

### Suggested deployment model

For one machine:
- Ollama service
- FastAPI server
- Desktop app

For lab rollout:
- Bundle the desktop app with an installer
- Auto-start the local API service
- Preload the approved local model
- Ship knowledge documents in a controlled local folder
- Write logs to a local application data directory

### Recommended development phases

Phase 1:
- Stable chat UI
- Session memory
- Domain prompt
- Streamed output

Phase 2:
- SQLite storage
- Prompt modes
- Better model selection
- Admin configuration

Phase 3:
- RAG from local radiation documents
- Quiz/exam simulator
- Scenario-based training workflows
- Structured feedback rubric

Phase 4:
- Installer
- Device provisioning
- Update workflow
- Operational monitoring

### Model guidance

For quality closer to ChatGPT, `llama3.2:1b` is usually too small for technical training.

Better local starting points:
- `llama3.2:3b` for lighter devices
- `qwen2.5:7b` or similar for stronger reasoning if hardware allows
- quantized models sized to the client GPU/RAM profile

### Safety guidance for this domain

The assistant should be framed as a training and decision-support tool, not a replacement for:
- licensed practitioner judgment
- machine-specific manufacturer instructions
- institutional SOPs
- radiation safety officer guidance

For production use, keep the model grounded with local approved documents whenever possible.
