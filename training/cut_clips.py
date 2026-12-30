"""Cut training clips of the examiner alone: finds camera cuts, keeps shots with one large face looking at the camera,
and crops to head and shoulders. Usage: cut_clips.py VIDEO SHORT_NAME OUT_DIR"""
import json, subprocess, sys
from pathlib import Path
import cv2, imageio_ffmpeg, numpy as np

src, name, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
SECONDS, SHORTEST, SIZE = 121 / 24, 49 / 24, 512
cap = cv2.VideoCapture(src)
fps, W, H = cap.get(5), int(cap.get(3)), int(cap.get(4))
small_video = W == H == 400  # round phone messages: the picture is a circle on white
face = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
cuts, faces, before, i = [0], {}, None, 0
while True:
    ok, im = cap.read()
    if not ok: break
    tiny = cv2.resize(im, (64, 64)).astype(int)
    if before is not None and np.abs(tiny - before).mean() > 22: cuts.append(i)
    before = tiny
    if i % 6 == 0:
        s = 640 / max(W, H)
        found = face.detectMultiScale(cv2.resize(cv2.cvtColor(im, 6), None, fx=s, fy=s), 1.1, 5, minSize=(45, 45))
        colour = cv2.cvtColor(im, 40)[..., 1].mean() > 25
        faces[i] = [tuple(v / s for v in f) for f in found] if colour else []
    i += 1
cuts.append(i)
rows, n = [], 0
for a, b in zip(cuts, cuts[1:]):
    a, b = a + 3, b - 3  # stay clear of fades at the cut
    while (b - a) / fps >= SHORTEST:
        end = min(b, a + int(SECONDS * fps) + 1)
        seen = [faces[k] for k in range(a, end) if k in faces]
        good = [f[0] for f in seen if len(f) == 1]
        if len(good) >= .6 * len(seen) and good:
            f = np.array(good); x, y, w, h = np.median(f, axis=0)
            if w >= (120 if not small_video else 150) and np.ptp(f[:, 0]) < w * 1.2:
                side = 283 if small_video else min(int(w * 2.7), W, H)
                left = 58 if small_video else int(np.clip(x + w / 2 - side / 2, 0, W - side))
                top = 58 if small_video else int(np.clip(y + h * .62 - side * .42, 0, H - side))
                n += 1; file = f"{name}-{n:02}.mp4"
                subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-ss", f"{a / fps:.3f}", "-i", src,
                    "-t", f"{(end - a) / fps:.3f}", "-vf", f"crop={side}:{side}:{left}:{top},scale={SIZE}:{SIZE}:flags=lanczos,fps=24",
                    "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", str(out / file)], check=True)
                rows.append({"file": file, "start": round(a / fps, 2), "seconds": round((end - a) / fps, 2), "crop": side})
        a = end
(out / f"{name}.json").write_text(json.dumps(rows, indent=1))
print(name, len(rows), "clips", round(sum(r["seconds"] for r in rows), 1), "s, crop", sorted({r["crop"] for r in rows}))
