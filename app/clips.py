"""Pre-recorded examiner clips. Each scripted line can have a video or audio file named after its key."""

import array
import hashlib
import json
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


def cutout_url() -> str | None:
    """A picture of the examiner at a desk without its background, for the studio scene on the front page."""
    return _find("cutout", (".png", ".webp"))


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


TIMES = "words.json"  # when each word of a recording is said, for the words on the screen


def word_starts(text: str) -> list[float] | None:
    """When each word starts in the recording of this text, or None if it has not been measured since it was made."""
    file = config.MEDIA_DIR / TIMES
    clip = url(text)
    if not clip or not file.is_file():
        return None
    found = json.loads(file.read_text()).get(key(text))
    return found["starts"] if found and found["size"] == (config.MEDIA_DIR / Path(clip).name).stat().st_size else None


def time_words(lines: dict[str, str]) -> tuple[int, int]:
    """Measure when each word is said. `lines` has the text to show and the recorded line, which may begin with a reaction
    to an earlier answer, such as "I see." That makes no sense for a single question, so a copy without it is saved, unless the
    question has a recording of its own.
    Returns how many were cut and how many were measured."""
    import numpy as np

    from . import listening

    def place(text: str) -> Path:
        return config.MEDIA_DIR / Path(url(text)).name

    def spoken(text: str) -> tuple[np.ndarray, list[tuple[float, float]]]:
        """The loudness in every hundredth of a second, and when each word is said."""
        sound = _samples(place(text), listening.RATE).astype(np.float32)
        step = listening.RATE // 100
        power = np.convolve(sound ** 2, np.ones(3 * step) / (3 * step), "same")[:len(sound) // step * step]
        return np.sqrt(power.reshape(-1, step).mean(axis=1)), listening.word_times(sound / 32768, text)

    file = config.MEDIA_DIR / TIMES
    earlier = json.loads(file.read_text()) if file.is_file() else {}
    times, cuts = {}, set()
    for text, line in lines.items():
        if not url(line):
            continue
        known = earlier.get(key(text), {})
        own = url(text) and not (known.get("cut") and known["size"] == place(text).stat().st_size)
        if line != text and not own:
            rate = 24000
            loudness, words = spoken(line)
            first = len(line.split()) - len(text.split())
            # He does not always pause after the reaction, so cut at the quietest moment between the two.
            start = int(words[first - 1][1] * 100)
            quietest = start + int(loudness[start:max(start + 1, int(words[first][0] * 100) + 1)].argmin())
            question = _samples(place(line), rate)[quietest * rate // 100:].astype(np.float32)
            question[:rate // 100] *= np.linspace(0, 1, rate // 100)  # no click
            samples = array.array("h", question.astype(np.int16).tobytes())
            with wave.open(str(config.MEDIA_DIR / f"{key(text)}.wav"), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(_trim(samples, rate).tobytes())
            cuts.add(text)
        loudness, words = spoken(text)
        starts = []
        for i, (found, _) in enumerate(words):
            # Each sound is found near its middle. The word starts when the voice comes back after a pause, or else about
            # halfway from the word before.
            before = words[i - 1][1] if i else 0.0
            pause = np.flatnonzero(loudness[int(before * 100):int(found * 100)] < PAUSE * loudness.max())
            starts.append(round(before + (pause[-1] + 1) / 100 if len(pause) >= 4 or (len(pause) and not i) else (before + found) / 2, 2))
        # A sentence opens with a breath or a soft "w" or "h". The first word must not be on the screen before the voice is
        # clearly heard, though it still comes before the second.
        clear = int(np.argmax(loudness > CLEAR * loudness.max())) / 100
        starts[0] = round(max(starts[0], min([clear, *(s - 0.08 for s in starts[1:2])])), 2)
        times[key(text)] = {"size": place(text).stat().st_size, "starts": starts, "cut": text in cuts}
    file.write_text(json.dumps(times))
    return len(cuts), len(times)


def _samples(file: Path, rate: int):
    """The sound of a recording or a video, as 16-bit mono."""
    import av
    import numpy as np
    resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
    with av.open(str(file)) as container:
        frames = [f for frame in container.decode(audio=0) for f in resampler.resample(frame)] + resampler.resample(None)
    return np.concatenate([f.to_ndarray().reshape(-1) for f in frames])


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
PAUSE = 0.05  # of the loudest moment
CLEAR = 0.3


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
