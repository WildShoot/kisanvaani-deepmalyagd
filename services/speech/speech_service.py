import base64
import os
import tempfile
import edge_tts
from fastapi import FastAPI, File, Form, UploadFile
from faster_whisper import WhisperModel
from pydantic import BaseModel

app = FastAPI(title="Kisan Vaani Speech Service")
stt_model = WhisperModel(os.getenv("WHISPER_SIZE", "base"), device="cpu", compute_type="int8")

VOICE_MAP = {
    "hi": "hi-IN-SwaraNeural",
    "hi-en": "hi-IN-SwaraNeural",
    "mr": "mr-IN-AarohiNeural",
    "te": "te-IN-ShrutiNeural",
    "ta": "ta-IN-PallaviNeural",
    "en": "en-IN-NeerjaNeural",
}

class TTSRequest(BaseModel):
    text: str
    language: str = "hi"

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/stt")
async def transcribe(file: UploadFile = File(...), language: str = Form("hi")):
    suffix = os.path.splitext(file.filename or "audio.wav")[1] or ".wav"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
        tmp_path = tmp.name
    try:
        lang_hint = None if language in ("hi-en", "auto", "") else language
        segments, info = stt_model.transcribe(tmp_path, language=lang_hint, beam_size=3)
        text = " ".join(seg.text.strip() for seg in segments).strip()
        return {"text": text, "detected_language": info.language or language}
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

@app.post("/tts")
async def synthesize(req: TTSRequest):
    voice = VOICE_MAP.get(req.language.lower(), "hi-IN-SwaraNeural")
    with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
        tmp_path = tmp.name
    try:
        communicate = edge_tts.Communicate(req.text, voice)
        await communicate.save(tmp_path)
        with open(tmp_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")
        return {"audio_base64": b64, "voice": voice}
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
