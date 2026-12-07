import os
import logging
from typing import Optional
import requests
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from rbac import authenticate_user, mask_pii
from agents import KisanVaaniOrchestrator

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("kisanvaani.orchestrator")

DB_PATH = os.getenv("DB_PATH", "/app/shared/kisanvaani.db")
CHROMA_PATH = os.getenv("CHROMA_PATH", "/app/shared/chroma")
FEEDS_DIR = os.getenv("FEEDS_DIR", "/app/data/feeds")
SPEECH_URL = os.getenv("SPEECH_URL", "http://speech:8001")

app = FastAPI(title="Kisan Vaani Orchestrator")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
orchestrator: Optional[KisanVaaniOrchestrator] = None

@app.on_event("startup")
def startup_event():
    global orchestrator
    orchestrator = KisanVaaniOrchestrator(DB_PATH, CHROMA_PATH, FEEDS_DIR)

class TextQueryRequest(BaseModel):
    user_id: str
    query: str
    language: Optional[str] = None

@app.get("/health")
def health():
    return {"status": "ok", "clock": "2026-12-01T21:30:00+05:30"}

@app.post("/api/ask")
def ask_text(req: TextQueryRequest):
    user = authenticate_user(DB_PATH, req.user_id)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid farmer_id or staff_id")
    if req.language:
        user.language = req.language
    logger.info(f"Query from {user.user_id} ({user.role}): {mask_pii(req.query)}")
    return orchestrator.process_query(req.query, user)

@app.post("/api/ask-multimodal")
async def ask_multimodal(
    user_id: str = Form(...),
    query: Optional[str] = Form(None),
    language: Optional[str] = Form(None),
    audio: Optional[UploadFile] = File(None),
    photo: Optional[UploadFile] = File(None),
):
    user = authenticate_user(DB_PATH, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid farmer_id or staff_id")
    if language:
        user.language = language

    transcript = query or ""
    if audio is not None:
        audio_bytes = await audio.read()
        stt_resp = requests.post(
            f"{SPEECH_URL}/stt",
            files={"file": (audio.filename or "audio.wav", audio_bytes, audio.content_type or "audio/wav")},
            data={"language": user.language},
            timeout=30,
        )
        stt_data = stt_resp.json()
        transcript = stt_data.get("text", transcript)
        if stt_data.get("detected_language") and not language:
            user.language = stt_data["detected_language"]

    photo_bytes = await photo.read() if photo is not None else None
    result = orchestrator.process_query(transcript, user, photo_bytes=photo_bytes)
    result["transcript"] = transcript

    try:
        tts_resp = requests.post(f"{SPEECH_URL}/tts", json={"text": result["answer"], "language": user.language}, timeout=20)
        if tts_resp.status_code == 200:
            result["audio_base64"] = tts_resp.json().get("audio_base64")
    except Exception as e:
        logger.warning(f"TTS unavailable: {e}")

    return result
