"""Pre-recorded examiner clips. Each scripted line can have a video or audio file named after its key."""

import array
import hashlib
import re
import wave
from pathlib import Path

from . import config, exam, voice

EXTENSIONS = (".mp4", ".webm", ".m4a", ".mp3", ".wav")


def key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def url(text: str) -> str | None:
    return _find(key(text))


def idle_url() -> str | None:
    """What is shown of the examiner between clips: a silent, looping video of them listening, or else a photo."""
    return _find("idle", (".mp4", ".webm", ".jpg", ".png"))


def _find(name: str, extensions: tuple[str, ...] = EXTENSIONS) -> str | None:
    for extension in extensions:
        if (config.MEDIA_DIR / (name + extension)).is_file():
            return f"/examiner/{name}{extension}"
    return None


def for_browser(step: dict, sid: str) -> dict:
    """Add what the browser should play: a recording, or else the free voice if it is installed."""
    live = f"/api/sessions/{sid}/voice/{step['seq']}" if voice.available() else None
    step = {**step, "clip": url(step["text"])}
    pieces = [url(piece) for piece in exam.split_reaction(step["text"]) or ()]
    if not step["clip"] and pieces and all(pieces):
        step["clip"], step["clip_parts"] = pieces[0], pieces
    elif live and not step["clip"]:
        step["clip"], step["clip_parts"] = live, len(voice.sentences(step["text"]))
    if "start_text" in step:
        step["start_clip"] = url(step["start_text"])
    return step


def reactions_recorded() -> bool:
    return all(url(reaction) for reaction in exam.REACTIONS)


def script() -> list[tuple[str, str]]:
    """Every scripted line as (file name without extension, text)."""
    return [(key(line), line) for line in exam.all_lines()]


def cut_take(audio: Path, characters: list[dict], out: Path) -> list[str]:
    """Cut one long recording of several scripted lines into a WAV per line, and return the lines found.

    `characters` is the timing list HeyGen returns with a voice take: {"text", "start_time", "end_time"} for each one."""
    spoken = "".join(c["text"] for c in characters)
    if len(spoken) != len(characters):
        raise ValueError("Each timing entry must hold one character")
    found = []
    for name, line in script():
        # A line must fill a whole paragraph, so that a short line is not found inside a longer one.
        match = re.search(rf"(?:^|\n)\s*({re.escape(line)})\s*(?:\n|$)", spoken)
        if match:
            found.append((match.start(1), match.end(1), name, line))
    found.sort()
    out.mkdir(parents=True, exist_ok=True)
    with wave.open(str(audio), "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError("The recording must be a 16-bit mono WAV file")
        rate = w.getframerate()
        samples = array.array("h", w.readframes(w.getnframes()))
    for start, end, name, _ in found:
        cuts = [0, len(samples)]
        for side, at in enumerate((start, end)):
            # Timings are not exact at the end of a sentence, so cut in the longest silence between the two lines.
            before = next((c["end_time"] for c in reversed(characters[:at]) if c["text"].isalnum()), None)
            after = next((c["start_time"] for c in characters[at:] if c["text"].isalnum()), None)
            if before is not None and after is not None:
                cuts[side] = _longest_silence(samples, int(before * rate), int(after * rate))
        piece = _trim(samples[cuts[0]:cuts[1]], rate)
        with wave.open(str(out / f"{name}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(piece.tobytes())
    return [line for *_, line in found]


QUIET = 200  # out of 32767


def _longest_silence(samples: array.array, start: int, end: int) -> int:
    """The middle of the longest silence between two points."""
    best, middle, since = 0, (start + end) // 2, start
    for i in range(start, end + 1):
        if i == end or abs(samples[i]) > QUIET:
            if i - since > best:
                best, middle = i - since, (since + i) // 2
            since = i + 1
    return middle


def _trim(samples: array.array, rate: int, keep: float = 0.12) -> array.array:
    loud = [i for i, s in enumerate(samples) if abs(s) > QUIET]
    if not loud:
        raise ValueError("One of the lines is silent")
    margin = int(keep * rate)
    return samples[max(0, loud[0] - margin):loud[-1] + margin]
