"""Compare our bands with known bands.

  python -m evals.run                         the synthetic set (sanity check only)
  python -m evals.run evals/examiners.json    real tests graded by qualified examiners
  --repeat 3                                  grade each sample 3 times to measure consistency

This calls Claude and costs money. File format: see evals/synthetic.json. `expected` holds the examiner's band for each
criterion, or just `overall`, which is compared with the average of ours. `fluency` and the optional `pronunciation` hold
the measurements the app stores in a report.
"""

import argparse
import asyncio
import json
import statistics
from pathlib import Path

from app import llm

SHORT = {"fluency_coherence": "FC", "lexical_resource": "LR", "grammatical_range_accuracy": "GRA", "pronunciation": "P",
         "overall": "average"}
_slots = asyncio.Semaphore(4)


async def grade(sample: dict) -> dict:
    answers = [{"part": p, "question": q, "text": t} for p, q, t in sample["answers"]]
    fluency = {"words": sum(len(a["text"].split()) for a in answers), **sample["fluency"]}
    async with _slots:
        result = await llm.grade(answers, fluency, sample.get("pronunciation"), "full")
    bands = {k: getattr(result, k).band for k in SHORT if hasattr(result, k)}
    return bands | {"overall": round(statistics.mean(bands.values()), 2), "_full": result.model_dump()}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", nargs="?", default=Path(__file__).with_name("synthetic.json"), type=Path)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--out", type=Path, help="save the full grading output as JSON")
    args = parser.parse_args()
    data = json.loads(args.file.read_text())
    if data.get("note"):
        print(data["note"], "\n")
    samples = data["samples"]
    runs = await asyncio.gather(*(grade(s) for s in samples for _ in range(args.repeat)), return_exceptions=True)
    errors, spreads = [], []
    for i, sample in enumerate(samples):
        mine = runs[i * args.repeat: (i + 1) * args.repeat]
        for r in mine:
            if isinstance(r, BaseException):
                print(f"{sample['id']}: FAILED {type(r).__name__}: {r}")
        good = [r for r in mine if isinstance(r, dict)]
        cells = []
        for key, want in sample["expected"].items():
            got = [r[key] for r in good if key in r]
            if got:
                errors += [g - want for g in got]
                spreads.append(max(got) - min(got))
                cells.append(f"{SHORT[key]} want {want} got {'/'.join(map(str, got))}")
        print(f"{sample['id']:<12} {'   '.join(cells)}")
    if errors:
        print(f"\nAverage error {statistics.mean(map(abs, errors)):.2f} bands, bias {statistics.mean(errors):+.2f}, "
              f"exact {sum(e == 0 for e in errors) / len(errors):.0%}, "
              f"within one band {sum(abs(e) <= 1 for e in errors) / len(errors):.0%}, "
              f"largest spread between repeats {max(spreads)}")
    if args.out:
        args.out.write_text(json.dumps([r if isinstance(r, dict) else str(r) for r in runs], indent=1, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
