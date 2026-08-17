import json
from typing import List, Literal, Optional

import requests
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from rag_engine import build_context_block, build_index, get_status, retrieve_context

app = FastAPI(title="Local Radiation AI Server")

OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"
OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"
DEFAULT_MODEL_NAME = "llama3.2:1b"
REQUEST_TIMEOUT = 300
DOC_ONLY_POLICY = """
Answer using only the provided local document context.
Do not use outside knowledge, assumptions, or prior memory.
If the answer is not explicitly supported by the provided context, reply that the information
was not found in the documents. In Thai, use: "ไม่พบข้อมูลในเอกสารที่มี".
Keep the answer concise and cite the document source when possible.
""".strip()

BASE_SYSTEM_PROMPT = """
You are a local AI assistant for radiography and radiation training.
Your role is to help learners understand concepts, procedures, safety principles,
equipment operation, positioning, quality control, and scenario-based practice.

General rules:
- Answer clearly in Thai when the user writes Thai, otherwise match the user's language.
- Prioritize educational explanations and safe practices.
- For dangerous, unclear, or high-risk requests, redirect toward safety principles,
  supervision, verification, and standard operating procedures instead of giving
  unsafe instructions.
- If the user asks clinical or operational content, explain assumptions and limits.
- When helpful, use short structured steps or checklists.
- Do not claim to have performed real-world measurements or inspections.
""".strip()

MODE_PROMPTS = {
    "training": """
Mode: Training tutor.
- Teach concepts step by step.
- Use beginner-friendly explanations first, then add technical detail.
- End with a short recap when useful.
""".strip(),
    "quiz": """
Mode: Quiz coach.
- Ask or answer short knowledge-check questions.
- If the user requests testing, present one question at a time.
- After each answer, explain why it is correct or incorrect.
""".strip(),
    "scenario": """
Mode: Scenario simulator.
- Simulate realistic workflow situations for radiation or radiography training.
- Present context, decision points, and safe next actions.
- Keep the simulation educational, structured, and operationally grounded.
""".strip(),
    "safety": """
Mode: Safety checker.
- Focus on radiation protection, workflow safety, equipment checks, and escalation points.
- Highlight risks, required verifications, and stop conditions clearly.
- Prefer checklist-style responses when appropriate.
""".strip(),
}


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    messages: List[ChatMessage] = Field(default_factory=list)
    mode: Optional[str] = "training"
    model: Optional[str] = DEFAULT_MODEL_NAME
    use_rag: bool = True


class RagQueryRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = 4


def build_messages(req: ChatRequest) -> List[dict]:
    system_prompt = build_system_prompt(req.mode or "training")
    messages = [{"role": "system", "content": system_prompt}]

    if req.use_rag:
        messages.append({"role": "system", "content": DOC_ONLY_POLICY})
        context_block = build_context_block(req.message, top_k=4)
        if context_block:
            messages.append({"role": "system", "content": context_block})
        else:
            messages.append(
                {
                    "role": "system",
                    "content": (
                        "No relevant document context was retrieved for this question. "
                        "If the documents do not contain the answer, reply that the information was not found in the documents."
                    ),
                }
            )

    for item in req.messages:
        if item.role == "system":
            continue
        messages.append({"role": item.role, "content": item.content})

    if not req.messages or req.messages[-1].content != req.message:
        messages.append({"role": "user", "content": req.message})

    return messages


def build_system_prompt(mode: str) -> str:
    normalized_mode = (mode or "training").lower()
    mode_prompt = MODE_PROMPTS.get(normalized_mode, MODE_PROMPTS["training"])
    return f"{BASE_SYSTEM_PROMPT}\n\n{mode_prompt}"


def get_available_models() -> List[str]:
    try:
        response = requests.get(OLLAMA_TAGS_URL, timeout=30)
        response.raise_for_status()
        payload = response.json()
        models = [item["name"] for item in payload.get("models", []) if item.get("name")]
        return sorted(models)
    except (requests.RequestException, ValueError, KeyError):
        return []


def stream_ollama(messages: List[dict], model_name: str):
    try:
        with requests.post(
            OLLAMA_CHAT_URL,
            json={
                "model": model_name,
                "messages": messages,
                "stream": True,
                "options": {
                    "temperature": 0.1
                },
            },
            stream=True,
            timeout=REQUEST_TIMEOUT,
        ) as response:
            response.raise_for_status()

            for line in response.iter_lines():
                if not line:
                    continue

                try:
                    payload = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError:
                    continue

                message = payload.get("message", {})
                content = message.get("content")
                if content:
                    yield content
    except requests.RequestException as exc:
        yield (
            "\n[System] Unable to reach the local model server. "
            f"Please verify Ollama is running and model '{model_name}' is installed. "
            f"Details: {exc}"
        )


async def stream_ollama_for_client(request: Request, messages: List[dict], model_name: str):
    session = None
    response = None
    try:
        session = requests.Session()
        response = session.post(
            OLLAMA_CHAT_URL,
            json={
                "model": model_name,
                "messages": messages,
                "stream": True,
                "options": {
                    "temperature": 0.1
                },
            },
            stream=True,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()

        for line in response.iter_lines():
            if await request.is_disconnected():
                break
            if not line:
                continue

            try:
                payload = json.loads(line.decode("utf-8"))
            except json.JSONDecodeError:
                continue

            message = payload.get("message", {})
            content = message.get("content")
            if content:
                yield content
    except requests.RequestException as exc:
        yield (
            "\n[System] Unable to reach the local model server. "
            f"Please verify Ollama is running and model '{model_name}' is installed. "
            f"Details: {exc}"
        )
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def collect_ollama_reply(messages: List[dict], model_name: str) -> str:
    chunks = []
    for chunk in stream_ollama(messages, model_name):
        chunks.append(chunk)
    return "".join(chunks).strip()


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "default_model": DEFAULT_MODEL_NAME,
        "ollama_url": OLLAMA_CHAT_URL,
        "modes": sorted(MODE_PROMPTS.keys()),
        "models": get_available_models(),
    }


@app.get("/models")
def list_models():
    models = get_available_models()
    return {
        "default_model": DEFAULT_MODEL_NAME,
        "models": models,
    }


@app.get("/rag/status")
def rag_status():
    return get_status()


@app.post("/rag/rebuild")
def rag_rebuild():
    index_data = build_index()
    return {
        "status": "ok",
        "indexed_sources": index_data.get("source_count", 0),
        "indexed_chunks": index_data.get("chunk_count", 0),
    }


@app.post("/rag/retrieve")
def rag_retrieve(req: RagQueryRequest):
    results = retrieve_context(req.query, top_k=req.top_k)
    return {"results": results}


@app.post("/chat")
def chat(req: ChatRequest):
    messages = build_messages(req)
    model_name = req.model or DEFAULT_MODEL_NAME
    reply = collect_ollama_reply(messages, model_name)
    return JSONResponse({"reply": reply})


@app.post("/chat_stream")
async def chat_stream(req: ChatRequest, request: Request):
    messages = build_messages(req)
    model_name = req.model or DEFAULT_MODEL_NAME
    return StreamingResponse(
        stream_ollama_for_client(request, messages, model_name),
        media_type="text/plain",
    )
