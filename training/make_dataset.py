"""Build the training set from the clips that passed the check by eye. Desk clips are listed three times, as the exam uses that look."""
import json, shutil, subprocess
from pathlib import Path
import cv2, imageio_ffmpeg
HERE = Path(__file__).resolve().parents[1] / "media/examiner-training"  # his recordings stay out of git
OUT = HERE / "dataset"; OUT.mkdir(exist_ok=True)
FF = imageio_ffmpeg.get_ffmpeg_exe()
LOOK = {
 "desk": "sits at a desk in a tan blazer and black turtleneck in front of a blurred turquoise background. Sharp studio video",
 "white": "sits in a white T-shirt with a red lanyard in front of a green and yellow wall. Sharp studio video",
 "zone": "stands in a dark green blazer and white T-shirt with a red lanyard in front of wooden shelves. Sharp studio video",
 "tree": "stands outdoors in a dark T-shirt under a blue sky, filming himself. Phone video",
 "round": "films his face close up with a phone. Soft low-resolution phone video"}
KEEP = ["desk-01", "desk-02", "desk-04", "desk-05", "desk-06", "desk-08", "white-01", "white-03", "white-05", "white-06", "white-07", "white-09",
 "white-10", "white-11", "white-12", "zone-03", "zone-04", "zone-05", "tree-01", "tree-04", *[f"roundA-{i:02}" for i in range(1, 9)],
 "roundB-03", "roundB-04", "roundB-05", "roundB-06", "roundB-07", "roundD-02", "roundD-03", "roundD-04", "roundD-05"]
LENGTH = {"desk-04": 3.1}  # seconds to keep: a caption comes in at the end
SKIP = {"desk-05": 2.0, "desk-08": 1.6}  # seconds to drop at the start: a white flash and a caption
rows = []
for name in KEEP:
    src, dst, kind = HERE / "clips" / f"{name}.mp4", OUT / f"{name}.mp4", name.split("-")[0]
    crop = "crop=440:440:36:0,scale=512:512:flags=lanczos" if kind == "desk" else "null"  # cuts off captions at the bottom
    subprocess.run([FF, "-y", "-loglevel", "error", "-ss", str(SKIP.get(name, 0)), "-i", str(src), "-t", str(LENGTH.get(name, 9)), "-vf", crop, "-c:v", "libx264", "-crf", "12",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(dst)], check=True)
    c = cv2.VideoCapture(str(dst)); n = int(c.get(7)); assert (c.get(3), c.get(4), round(c.get(5))) == (512, 512, 24), name
    frames = min(121, (n - 1) // 12 * 12 + 1); assert frames >= 49, (name, n)
    look = LOOK["round" if kind.startswith("round") else kind]
    row = {"video": dst.name, "prompts": [f"A man with short black hair {look}. He looks at the camera and speaks in Uzbek with accurate lip movements and natural blinking."],
           "time_ranges": [[0.0, (frames - 1) / 24]], "input_audio": dst.name}
    rows += [row] * (3 if kind == "desk" else 1)
(OUT / "metadata.json").write_text(json.dumps(rows, indent=1))
print(len(KEEP), "clips,", len(rows), "rows,", round(sum(r["time_ranges"][0][1] for r in {r["video"]: r for r in rows}.values())), "s")
