# Local AI System

Local-first AI chat app for radiation/radiography training.

## Components

- `server.py`: FastAPI backend that talks to Ollama and serves RAG context
- `client_stream.py`: PyQt chat client with streaming responses
- `chat_storage.py`: SQLite chat/session storage
- `rag_engine.py`: local knowledge-base index and retrieval

## Quick Start

1. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
2. Start Ollama:
   ```powershell
   ollama serve
   ```
3. Run the backend:
   ```powershell
   python -m uvicorn server:app --host 127.0.0.1 --port 8000
   ```
4. Run the client:
   ```powershell
   python client_stream.py
   ```

## Knowledge Base

Put text, markdown, CSV, JSON, or text-based PDF files in `knowledge_base/docs`.
Use the `Rebuild KB` button in the client after adding or updating files.
