"""Make a WAV clip for every examiner line with Kokoro, a free voice that runs on this computer. See README.md.

  .venv/bin/python manage.py examiner-script | .venv-voice/bin/python scripts/make_voice.py media/kokoro media/free-voice
"""

import argparse
import csv
import re
import sys
from pathlib import Path

import numpy as np
import soundfile
from kokoro_onnx import Kokoro


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("model", type=Path, help="folder with kokoro-v1.0.onnx and voices-v1.0.bin")
    parser.add_argument("out", type=Path)
    parser.add_argument("--voice", default="bm_george", help="British voices start with bm_ (male) or bf_ (female)")
    parser.add_argument("--speed", type=float, default=0.85)
    parser.add_argument("--pause", type=float, default=0.35, help="seconds of silence between sentences")
    args = parser.parse_args()
    kokoro = Kokoro(str(args.model / "kokoro-v1.0.onnx"), str(args.model / "voices-v1.0.bin"))
    args.out.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(sys.stdin))
    for row in rows:
        # One sentence at a time: in one go, the voice runs a short "I see." into the question after it. "Okay." is the
        # exception, because the voice garbles it when it is alone.
        pieces = []
        for sentence in re.split(r"(?<=[.?!])\s+", re.sub(r"\bOkay\. ", "Okay, ", row["line"])):
            samples, rate = kokoro.create(sentence, voice=args.voice, speed=args.speed, lang="en-gb")
            pieces += [samples, np.zeros(int(args.pause * rate), dtype=samples.dtype)]
        soundfile.write(args.out / f"{Path(row['file name']).stem}.wav", np.concatenate(pieces[:-1]), rate, subtype="PCM_16")
    print(f"Made {len(rows)} clips in {args.out}")


if __name__ == "__main__":
    main()
