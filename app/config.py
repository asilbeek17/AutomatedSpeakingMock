import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("SPEAKINGMOCK_DATA_DIR", ROOT / "data"))
STATIC_DIR = ROOT / "static"
MEDIA_DIR = Path(os.getenv("SPEAKINGMOCK_MEDIA_DIR", ROOT / "media" / "examiner"))
# The free voice for questions the examiner makes up during the test. Set EXAMINER_VOICE to nothing to turn it off.
VOICE_DIR = Path(os.getenv("SPEAKINGMOCK_VOICE_DIR", ROOT / "media" / "kokoro"))
EXAMINER_VOICE = os.getenv("EXAMINER_VOICE", "bm_george").strip()
# A copy of the examiner's voice, for the phrases students practise. The sample must be a recording of them that ends in
# silence, and the text is exactly what they say in it.
NATURAL_DIR = Path(os.getenv("SPEAKINGMOCK_NATURAL_DIR", ROOT / "media" / "natural-voice"))
NATURAL_SAMPLE = Path(os.getenv("SPEAKINGMOCK_VOICE_SAMPLE", ROOT / "media" / "examiner-voice" / "reference-quiet-end.wav"))
NATURAL_SAMPLE_TEXT = NATURAL_SAMPLE.with_name("reference.txt")
# Set to 1 to always let the examiner make up questions during the test, even when their reactions are recorded.
LIVE_QUESTIONS = os.getenv("LIVE_QUESTIONS", "").strip() == "1"

# Set to 1 when the site is served over HTTPS, so login cookies are never sent without it.
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "") == "1"

CLAUDE_MODEL = "claude-opus-5-6"
# A free model run by Ollama. When this is set, Claude is not used and answers are not sent to Anthropic.
LOCAL_MODEL = os.getenv("LOCAL_MODEL", "").strip()
OLLAMA_URL = os.getenv("OLLAMA_URL", "").strip() or "http://127.0.0.1:11434"

AZURE_KEY = os.getenv("AZURE_SPEECH_KEY", "").strip()
AZURE_REGION = os.getenv("AZURE_SPEECH_REGION", "").strip()
# The free tier (F0) allows only one request at a time. Raise this on a paid tier to grade faster.
AZURE_PARALLEL = int(os.getenv("AZURE_SPEECH_PARALLEL", "").strip() or 1)
AZURE_LOCALE = os.getenv("AZURE_SPEECH_LOCALE", "").strip() or "en-US"

# Free speech analysis on this computer, used when Azure is not set up. The folder holds whisper/ and phonemes/.
SPEECH_DIR = Path(os.getenv("SPEAKINGMOCK_SPEECH_DIR", ROOT / "media"))

# 16 kHz, 16-bit mono is 32 kB/s, so this allows about four minutes.
MAX_AUDIO_BYTES = 8 * 1024 * 1024


def azure_configured() -> bool:
    return bool(AZURE_KEY and AZURE_REGION)
