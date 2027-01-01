"""Speaks with a copy of the examiner's voice. Started by app/natural.py with the Python in media/natural-voice/venv,
because its packages do not fit with the app's own. Reads one JSON request per line and answers each with one line."""

import json
import os
import sys
from pathlib import Path

RATE = 24000


def main(model_dir: str, reference: str, words: str) -> None:
    answers = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # the model's libraries print messages, which must not be mixed with the answers
    import mlx.core as mx
    import numpy as np
    import soundfile
    from mlx_audio.tts.utils import load_model

    model = load_model(Path(model_dir))

    def speak(text: str, out: str) -> float:
        # A limit on the length, because the model can go on making sound after the last word.
        pieces = [np.array(r.audio) for r in model.generate(text, ref_audio=reference, ref_text=words, lang_code="english",
                                                            temperature=0.6, max_tokens=int(60 + len(text) * 2.2),
                                                            # Otherwise it also makes the whole sample again each time.
                                                            stream=True, streaming_interval=1.0)]
        sound = np.concatenate(pieces)
        sound = sound / max(abs(sound).max(), 1e-6) * 0.8
        loud = np.where(abs(sound) > 0.012)[0]
        sound = sound[max(0, loud[0] - int(0.08 * RATE)):loud[-1] + int(0.15 * RATE)]
        soundfile.write(out, sound, RATE, format="WAV", subtype="PCM_16")
        mx.clear_cache()
        return len(sound) / RATE

    def answer(**fields) -> None:
        print(json.dumps(fields), file=answers, flush=True)

    answer(ready=True)
    for line in sys.stdin:
        try:
            answer(seconds=speak(**json.loads(line)))
        except Exception as e:  # one bad phrase must not stop the voice
            answer(error=f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main(*sys.argv[1:4])
