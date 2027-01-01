"""The tune of a sentence. English falls at the end of statements and of "what" and "or" questions, and usually rises at the
end of questions that can be answered with yes or no. The copied voice says the same text with a different tune each time,
and often ends flat, so app/natural.py listens to several takes with this and keeps the best."""

import re

RATE = 16000
STEP = RATE // 100
LOWEST, HIGHEST = 65, 300  # Hz
VOICED = 0.55  # how regular the sound must be to have a pitch
LAST = 35  # hundredths of a second: the part of the sentence that carries the ending
YES_NO = {"do", "does", "did", "is", "are", "am", "was", "were", "has", "have", "had", "would", "should", "can", "could", "will",
          "may", "might", "must", "shall"}
# In semitones: how far the ending should move, and where it should stop, counted from the middle of the sentence.
FALL = {"move": (-9, -2.2), "end": (-10, -3.2)}
RISE = {"move": (2.2, 8), "end": (1.2, 8)}
GOOD = 0.6  # a tune this close to the target is not worth another take


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.?!])\s+", text.strip()) if s]


def rises(sentence: str) -> bool:
    words = re.findall(r"[a-z']+", sentence.lower())
    return sentence.endswith("?") and bool(words) and words[0] in YES_NO and "or" not in re.sub(r"more or less", "", " ".join(words)).split()


def pitch(samples):
    """The pitch in Hz every hundredth of a second, or 0 where there is none (16 kHz sound)."""
    import numpy as np
    sound = np.asarray(samples, dtype=float)
    sound = sound / (np.abs(sound).max() + 1e-9)
    window, lags = RATE // 25, np.arange(RATE // HIGHEST, RATE // LOWEST + 1)
    regular, loud = [], []
    for at in range(0, len(sound) - 2 * window, STEP):
        piece = sound[at:at + 2 * window] - sound[at:at + 2 * window].mean()
        energy = np.cumsum(np.r_[0, piece ** 2])
        match = np.correlate(piece[:window + lags[-1]], piece[:window], "valid")[lags]
        regular.append(match / np.sqrt((energy[lags + window] - energy[lags]) * energy[window] + 1e-9))
        loud.append(np.sqrt(energy[window] / window))
    if not regular:
        return np.zeros(0)
    # The smoothest path through the likely pitches, so that it does not jump by an octave.
    height = np.log2(lags)
    jump = np.abs(height[:, None] - height[None]) * 3
    score, came_from = regular[0] - 0.02 * height, []
    for now in regular[1:]:
        options = score[None] - jump
        came_from.append(options.argmax(axis=1))
        score = options.max(axis=1) + now - 0.02 * height
    path = [int(score.argmax())]
    for back in reversed(came_from):
        path.append(int(back[path[-1]]))
    path = np.array(path[::-1])
    voiced = (np.array(regular)[np.arange(len(path)), path] > VOICED) & (np.array(loud) > 0.02)
    return np.where(voiced, RATE / lags[path], 0)


def tune(samples) -> dict | None:
    """How one sentence opens and ends, in semitones. None if it is too short to tell."""
    import numpy as np
    heights = pitch(samples)
    voiced = np.flatnonzero(heights)
    if len(voiced) < 25:
        return None
    tones = 12 * np.log2(heights[voiced])
    middle = np.median(tones)
    ending = tones[voiced > voiced[-1] - LAST]
    few = max(3, len(ending) // 4)
    return {"move": float(np.median(ending[-few:]) - np.median(ending[:few])), "end": float(np.median(ending[-few:]) - middle),
            "opening": float(np.median(tones[voiced < voiced[0] + 40]) - middle),
            "range": float(np.percentile(tones, 95) - np.percentile(tones, 5)), "hz": float(2 ** (middle / 12))}


def distance(sentence: str, found: dict | None) -> float:
    """How far the tune is from a natural one for this sentence. 0 is right."""
    if not found:
        return 0.0
    target = RISE if rises(sentence) else FALL
    away = sum(max(low - found[k], found[k] - high, 0) for k, (low, high) in target.items())
    return away + 0.3 * max(0, 0.5 - found["opening"]) + 0.3 * max(0, 7 - found["range"])


def judge(text: str, samples) -> float:
    """The distance of a whole text, which is the average of its sentences when they can be told apart."""
    import numpy as np

    from . import listening
    parts = sentences(text)
    if len(parts) < 2 or not listening.available():
        return distance(parts[-1] if parts else text, tune(samples))
    sound = np.asarray(samples, dtype=np.float32)
    times, at, total = listening.word_times(sound / 32768, text), 0, []
    for part in parts:
        last = at + len(part.split()) - 1
        until = times[last][1] + 0.2 if last + 1 >= len(times) else min(times[last][1] + 0.2, times[last + 1][0])
        total.append(distance(part, tune(sound[int(times[at][0] * RATE):int(until * RATE)])))
        at = last + 1
    # The last ending is the one that is left in the ear.
    return (sum(total) + total[-1]) / (len(total) + 1)
