#!/bin/sh
# Wait for the Kaggle job to end, then fetch its files into media/examiner-training/results/$1
cd "$(dirname "$0")/../media/examiner-training" || exit 1
J=$(python3 -c 'import json; print(json.load(open("../../training/job/kernel-metadata.json"))["id"])')
while :; do
  s=$(venv/bin/kaggle kernels status $J 2>&1 | tail -1)
  case "$s" in *COMPLETE*|*ERROR*|*CANCEL*) break;; esac
  sleep 45
done
echo "$s"; mkdir -p "results/$1"; venv/bin/kaggle kernels output $J -p "results/$1" >/dev/null 2>&1
ls -la "results/$1"
python3 - "results/$1" <<'P'
import glob,json,sys
for f in glob.glob(sys.argv[1]+"/*.log"):
    try: t="".join(x["data"] for x in json.load(open(f)))
    except Exception: t=open(f).read()
    open(f+".txt","w").write(t)
    print("\n".join(l[:300] for l in t.split("\n") if l.startswith("===") or "Error" in l)[-5000:])
P
