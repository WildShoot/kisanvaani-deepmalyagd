import base64
import logging
import os
import subprocess
import tempfile
import edge_tts
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from faster_whisper import WhisperModel
from gtts import gTTS
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("kisanvaani.speech")

app = FastAPI(title="Kisan Vaani Speech Service")

# 1. Enable CORS so browser frontends (React/HTML/Mobile WebView) can call /stt and /tts
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Replace with your frontend domain in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

stt_model = WhisperModel(
    os.getenv("WHISPER_SIZE", "base"),
    device="cpu",
    compute_type="int8",
)

VOICE_MAP = {
    "hi": "hi-IN-SwaraNeural",
    "hi-en": "hi-IN-SwaraNeural",
    "mr": "mr-IN-AarohiNeural",
    "te": "te-IN-ShrutiNeural",
    "ta": "ta-IN-PallaviNeural",
    "en": "en-IN-NeerjaNeural",
}

GTTS_LANG_MAP = {
    "hi": "hi",
    "hi-en": "hi",
    "mr": "mr",
    "te": "te",
    "ta": "ta",
    "en": "en",
}

INITIAL_PROMPTS = {
    "hi": "नमस्ते किसान भाई, इंदौर मंडी, सोयाबीन, प्याज, धान, कपास, यूरिया, डीएपी, ऑर्डर, केसीसी लोन, सब्सिडी, छिड़काव का भाव क्या है?",
    "mr": "नमस्कार शेतकरी, लासलगाव निफाड नाशिक बाजारभाव कांदा सोयाबीन कापूस शीतगृह फवारणी अनुदान विमा.",
    "te": "రైతు సోదరులకు నమస్కారం, వరంగల్ నల్గొండ పత్తి వరి మిరప ధర ఆర్డర్ రుణం సబ్సిడీ.",
    "ta": "விவசாயி வணக்கம், தஞ்சாவூர் ஈரோடு நெல் மஞ்சள் நிலக்கடலை விலை பயிர் காப்பீடு.",
}


class TTSRequest(BaseModel):
    text: str
    language: str = "hi"


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/stt")
async def transcribe(file: UploadFile = File(...), language: str = Form("hi")):
    audio_bytes = await file.read()
    logger.info(
        f"Received /stt request: filename={file.filename}, content_type={file.content_type}, size={len(audio_bytes)} bytes, lang={language}"
    )

    # 2. Reject empty/accidental micro-taps before invoking Whisper
    if len(audio_bytes) < 1000:
        logger.warning("Audio payload too small (< 1KB); likely an empty tap.")
        return {"text": "", "detected_language": language, "warning": "Audio too short"}

    suffix = os.path.splitext(file.filename or "")[1] or ".webm"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as raw_tmp:
        raw_tmp.write(audio_bytes)
        raw_path = raw_tmp.name

    clean_wav_path = raw_path + "_16k.wav"

    try:
        # 3. Convert any browser format (webm/ogg/mp4/m4a) to clean 16kHz mono WAV via ffmpeg
        transcode_target = raw_path
        try:
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    raw_path,
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-c:a",
                    "pcm_s16le",
                    clean_wav_path,
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            transcode_target = clean_wav_path
        except Exception as e:
            logger.warning(f"ffmpeg normalization skipped/failed ({e}); passing raw file to Whisper")

        lang_clean = language.strip().lower()
        lang_hint = None if lang_clean in ("hi-en", "auto", "") else lang_clean
        prompt_hint = INITIAL_PROMPTS.get(lang_clean)

        # 4. Enable vad_filter=True so silence doesn't hallucinate INITIAL_PROMPTS
        segments, info = stt_model.transcribe(
            transcode_target,
            language=lang_hint,
            initial_prompt=prompt_hint,
            beam_size=3,
            vad_filter=True,
        )
        text = " ".join(seg.text.strip() for seg in segments).strip()
        logger.info(f"Transcribed text: '{text}' (detected={info.language})")
        return {"text": text, "detected_language": info.language or language}

    except Exception as e:
        logger.error(f"STT transcription failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Transcription error: {str(e)}")

    finally:
        for path in (raw_path, clean_wav_path):
            if os.path.exists(path):
                os.remove(path)


@app.post("/tts")
async def synthesize(req: TTSRequest):
    lang = req.language.strip().lower()
    voice = VOICE_MAP.get(lang, "hi-IN-SwaraNeural")
    with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
        tmp_path = tmp.name

    used_engine = "edge-tts"
    try:
        try:
            communicate = edge_tts.Communicate(req.text, voice)
            await communicate.save(tmp_path)
        except Exception as e:
            logger.warning(f"edge-tts failed ({e}); falling back to gTTS")
            try:
                used_engine = "gtts"
                gtts_lang = GTTS_LANG_MAP.get(lang, "hi")
                tts = gTTS(text=req.text, lang=gtts_lang, tld="co.in")
                tts.save(tmp_path)
                voice = f"gtts-{gtts_lang}"
            except Exception as e2:
                logger.warning(f"gTTS failed ({e2}); falling back to offline espeak-ng")
                used_engine = "espeak-ng"
                wav_path = tmp_path + ".wav"
                espeak_lang = GTTS_LANG_MAP.get(lang, "en")
                subprocess.run(
                    ["espeak-ng", "-v", espeak_lang, "-w", wav_path, req.text],
                    check=True,
                )
                subprocess.run(
                    ["ffmpeg", "-y", "-i", wav_path, tmp_path],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if os.path.exists(wav_path):
                    os.remove(wav_path)
                voice = f"espeak-{espeak_lang}"

        with open(tmp_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")
        return {"audio_base64": b64, "voice": voice, "engine": used_engine}
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)