"""The examiner's free voice (Kokoro), which runs on this computer. It is optional: see "Examiner clips" in README.md."""

import importlib.util
import io
import re
import threading
import wave
from functools import lru_cache

from . import config

SPEED = 0.85
PAUSE_SECONDS = 0.35
_lock = threading.Lock()  # the voice uses several processor cores, so it makes one line at a time


def available() -> bool:
    return bool(config.EXAMINER_VOICE and importlib.util.find_spec("kokoro_onnx")
                and all((config.VOICE_DIR / name).is_file() for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin")))


@lru_cache
def _kokoro():
    from kokoro_onnx import Kokoro
    return Kokoro(str(config.VOICE_DIR / "kokoro-v1.0.onnx"), str(config.VOICE_DIR / "voices-v1.0.bin"))


def warm_up() -> None:
    """Load the voice, so that the first question does not wait for it."""
    speak("Hello.")


def sentences(text: str) -> list[str]:
    # One sentence at a time: in one go, the voice runs a short "I see." into the question after it. "Okay." is the
    # exception, because the voice garbles it when it is alone.
    return [s for s in re.split(r"(?<=[.?!])\s+", re.sub(r"\bOkay\.\s+", "Okay, ", text.strip())) if s]


def speak(text: str) -> bytes:
    """The text as a WAV file."""
    import numpy as np

    pieces = []
    with _lock:
        for sentence in sentences(text):
            samples, rate = _kokoro().create(sentence, voice=config.EXAMINER_VOICE, speed=SPEED, lang="en-gb")
            pieces += [samples, np.zeros(int(PAUSE_SECONDS * rate), dtype=samples.dtype)]
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes((np.clip(np.concatenate(pieces[:-1]), -1, 1) * 32767).astype("<i2").tobytes())
    return out.getvalue()
