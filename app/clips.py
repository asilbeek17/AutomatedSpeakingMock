"""Pre-recorded examiner clips. Each scripted line can have a video or audio file named after its key."""

import hashlib

from . import config, exam

EXTENSIONS = (".mp4", ".webm", ".m4a", ".mp3")


def key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def url(text: str) -> str | None:
    return _find(key(text))


def idle_url() -> str | None:
    """A silent, looping video of the examiner listening."""
    return _find("idle")


def _find(name: str) -> str | None:
    for extension in EXTENSIONS:
        if (config.MEDIA_DIR / (name + extension)).is_file():
            return f"/examiner/{name}{extension}"
    return None


def for_browser(step: dict) -> dict:
    step = {**step, "clip": url(step["text"])}
    if "start_text" in step:
        step["start_clip"] = url(step["start_text"])
    return step


def script() -> list[tuple[str, str]]:
    """Every scripted line as (file name without extension, text)."""
    return [(key(line), line) for line in exam.all_lines()]
