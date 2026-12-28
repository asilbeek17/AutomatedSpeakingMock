import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("SPEAKINGMOCK_DATA_DIR", ROOT / "data"))
STATIC_DIR = ROOT / "static"
MEDIA_DIR = Path(os.getenv("SPEAKINGMOCK_MEDIA_DIR", ROOT / "media" / "examiner"))

# Set to 1 when the site is served over HTTPS, so login cookies are never sent without it.
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "") == "1"

CLAUDE_MODEL = "claude-opus-5-6"

AZURE_KEY = os.getenv("AZURE_SPEECH_KEY", "").strip()
AZURE_REGION = os.getenv("AZURE_SPEECH_REGION", "").strip()
AZURE_LOCALE = os.getenv("AZURE_SPEECH_LOCALE", "").strip() or "en-US"

# 16 kHz, 16-bit mono is 32 kB/s, so this allows about four minutes.
MAX_AUDIO_BYTES = 8 * 1024 * 1024


def azure_configured() -> bool:
    return bool(AZURE_KEY and AZURE_REGION)
