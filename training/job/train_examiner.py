"""Kaggle job: teach Vidu S3 Avatar (compressed) the examiner's face with a LoRA, then make one exam line without and with it.
TEST = True only checks that everything fits in the free 16 GB card, using 2 clips and a few steps."""
import json, os, shutil, signal, subprocess, sys, threading, time
from pathlib import Path

TEST = False
HOURS, FRAMES = 9, 121  # training stops after this long and uses the last saved version; Kaggle allows 12 hours in all
CODE = "6bca5727541b64d80af11476bd028b6a172892a4"  # DiffSynth-Studio version this was written for
WORK, OUT = Path("/kaggle/tmp/work"), Path("/kaggle/working")
WORK.mkdir(parents=True, exist_ok=True)
DATA = next(Path("/kaggle/input").rglob("metadata.json")).parent
os.environ.update(CUDA_VISIBLE_DEVICES="0", PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True", DIFFSYNTH_PREFETCH_DEPTH="0", TOKENIZERS_PARALLELISM="false")
peak, start = [0], time.time()

def watch():
    while True:
        used = subprocess.run("nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -i 0", shell=True, capture_output=True, text=True).stdout.strip()
        peak[0] = max(peak[0], int(used) if used.isdigit() else 0)
        time.sleep(2)

def run(title, command, cwd=WORK / "DiffSynth-Studio"):
    peak[0], t = 0, time.time()
    print(f"\n=== {title}", flush=True)
    code = subprocess.run(command, shell=True, cwd=cwd).returncode
    print(f"=== {title}: {'ok' if code == 0 else 'FAILED'}, {time.time() - t:.0f} s, peak GPU {peak[0]} MiB, total {(time.time() - start) / 60:.0f} min", flush=True)
    return code == 0

def train_for(title, seconds, command, folder, quiet=1500, every=20):
    """Train until the time is up, and stop early if no step finishes for a long while. Returns the saved versions, oldest first."""
    print(f"\n=== {title}", flush=True)
    peak[0], began, log, told = 0, time.time(), folder / "loss.csv", 0
    job = subprocess.Popen(command, shell=True, cwd=WORK / "DiffSynth-Studio", start_new_session=True)
    while job.poll() is None:
        time.sleep(every)
        now = time.time()
        last = max(began, log.stat().st_mtime if log.exists() else 0)
        if now - told > 1800:
            told = now
            print(f"=== {(now - began) / 3600:.1f} h, steps {max(0, len(log.read_text().splitlines()) - 1) if log.exists() else 0}", flush=True)
            subprocess.run("free -g | head -2; nvidia-smi --query-gpu=memory.used --format=csv,noheader", shell=True)
        if now - began > seconds or now - last > quiet:
            print("=== stopping:", "time is up" if now - began > seconds else "no progress", flush=True)
            for s in (signal.SIGTERM, signal.SIGKILL):
                try: os.killpg(job.pid, s)
                except OSError: pass  # already gone
                time.sleep(10)
            job.wait()
            break
    saved = []
    for f in sorted(folder.glob("*.safetensors"), key=lambda f: f.stat().st_mtime):
        try:  # a version cut off while saving does not open
            with safe_open(f, "pt") as t: saved.append(f) if len(list(t.keys())) else None
        except Exception: f.unlink()
    steps = max(0, len(log.read_text().splitlines()) - 1) if log.exists() else 0
    print(f"=== {title}: {steps} steps, {len(saved)} saved versions, {(time.time() - began) / 3600:.1f} h, peak GPU {peak[0]} MiB", flush=True)
    return saved

def need(ok):
    if not ok: sys.exit("Stopped: the step above failed.")

threading.Thread(target=watch, daemon=True).start()
run("machine", "nvidia-smi; free -g; df -h /kaggle/tmp /kaggle/working; python -c 'import torch; print(torch.__version__, torch.version.cuda)'", WORK)
need(run("code", f"git clone -q https://github.com/modelscope/DiffSynth-Studio.git && cd DiffSynth-Studio && git checkout -q {CODE}", WORK))
import torch
from safetensors import safe_open
cuda = "cuda13" if (torch.version.cuda or "").startswith("13") else "cuda12"
need(run("install", f"pip uninstall -q -y torchao; pip install -q -e '.[audio]' 'entropack[{cuda}]' && python -c 'import torch, entropack, torchcodec; print(torch.__version__, torch.cuda.is_available())'"))

os.environ.update(DIFFSYNTH_MODEL_BASE_PATH=f"{WORK}/models", HF_HUB_DISABLE_PROGRESS_BARS="1")
get = WORK / "get.py"
get.write_text(f'''
import time
from concurrent.futures import ThreadPoolExecutor
from huggingface_hub import hf_hub_download
from modelscope import snapshot_download
P = "DiffSynth-Studio/Vidu-S3-EntroPack"
files = [(P, "models/avatar_mini_int8_4bpp_5bpp.safetensors"), (P, "models/refiner_avatar_int8_5bpp.safetensors"), (P, "models/text_encoder_8bpp.safetensors"),
         ("GensPI/Vidu-S3", "audio_vae/model.safetensors"), ("GensPI/Vidu-S3", "lightvae/decoder.safetensors"),
         ("facebook/wav2vec2-base-960h", "model.safetensors"), ("Wan-AI/Wan2.2-TI2V-5B", "Wan2.2_VAE.pth")]
def one(f):
    t = time.time(); hf_hub_download(f[0], f[1], local_dir="{WORK}/models/" + f[0]); print(f[1], round(time.time() - t), "s", flush=True)
with ThreadPoolExecutor(4) as pool: list(pool.map(one, files))
# The text encoder's word list is small and comes from the toolkit's usual source.
T = "google/t5gemma-9b-9b-prefixlm-it"
snapshot_download(T, local_dir="{WORK}/models/" + T, allow_file_pattern=["*.json", "tokenizer*"])
''')
need(run("download models", f"timeout 2400 python {get} && du -sh {WORK}/models"))
os.environ["DIFFSYNTH_SKIP_DOWNLOAD"] = "True"

rows = json.loads((DATA / "metadata.json").read_text())
# Only the sharp clips where he blinks calmly (4 to 13 times a minute). In the others he blinks 26 to 41 times, or the picture is soft.
rows = [r for r in rows if r["video"].startswith(("desk", "white"))]
if TEST: rows = rows[:1] + [r for r in rows if r["video"].startswith("white")][:1]
times = {}
for r in rows: times[r["video"]] = times.get(r["video"], 0) + 1
rows = list({r["video"]: r for r in rows}.values())  # prepare each clip once
clips = WORK / "clips"; clips.mkdir(exist_ok=True)
for r in rows: shutil.copy(DATA / r["video"], clips)
(clips / "metadata.json").write_text(json.dumps(rows))

t4 = WORK / "t4.py"
t4.write_text('''"""Run a DiffSynth script on Kaggle's older 16 GB T4 card, with four changes.
1. Clip preparation keeps only the encoder in use on the GPU: the text and video encoders do not fit together, and the
   toolkit's own offloading cannot move compressed weights.
2. The T4 has no fast 8-bit matrix multiplication, so the same products are computed in 16-bit.
3. Attention and image filters on bfloat16 numbers have no memory-saving version on the T4, so they run in another format.
4. In training, the history of earlier frames waits in normal memory until its layer needs it."""
import os, runpy, sys, torch
import entropack.linear.linear as packed
import diffsynth.models.vidu_s3_dit as vidu
from diffsynth.pipelines.vidu_s3 import ViduS3AvatarPipeline

def move(model, device):
    for module in model.modules():
        for name, p in list(module._parameters.items()):
            if p is not None and p.device.type != torch.device(device).type:
                module._parameters[name] = torch.nn.Parameter(p.detach().to(device), requires_grad=False)
        for name, b in list(module._buffers.items()):
            if b is not None: module._buffers[name] = b.to(device)

def swap(pipe, names):
    encoders = {n: getattr(pipe, n) for n in ("text_encoder", "vae", "audio_vae", "wav2vec") if getattr(pipe, n) is not None}
    for n, m in encoders.items():
        if n not in names: move(m, "cpu")
    torch.cuda.empty_cache()
    for n, m in encoders.items():
        if n in names: move(m, pipe.device)
    print("on GPU:", names, torch.cuda.memory_allocated() // 2**20, "MiB", flush=True)

ROWS = 2048  # the big layers are multiplied in pieces, to save memory

def gemm(self, activation, codes, activation_scale, weight_scale, out_dtype):
    # Dividing by 128 is exact and keeps the sums inside the 16-bit range.
    activation = activation.half() / 128
    product = torch.empty(len(activation), len(codes), device=codes.device)
    for i in range(0, len(codes), ROWS):
        product[:, i:i + ROWS] = activation @ (codes[i:i + ROWS].half() / 128).t()
    return self._epilogue(product.mul_(16384), activation_scale, weight_scale, out_dtype)

def backward(ctx, grad_output):
    grad = grad_output.reshape(-1, grad_output.shape[-1]).float()
    codes, scale, total = ctx.layer.codes(grad.device), ctx.layer._scale(grad.device), 0
    for i in range(0, len(codes), ROWS):
        weight = codes[i:i + ROWS].float() * scale[i:i + ROWS].unsqueeze(1)
        total = total + grad[:, i:i + ROWS] @ ctx.layer._restore_weight_basis(weight)
    return total.to(grad_output.dtype).reshape(ctx.x_shape), None

full_attention = torch.nn.functional.scaled_dot_product_attention

def attention(q, k, v, attn_mask=None, *args, **kwargs):
    if q.dtype != torch.bfloat16: return full_attention(q, k, v, attn_mask, *args, **kwargs)
    # Training uses 32-bit, because small gradients vanish in float16.
    dtype = torch.float32 if torch.is_grad_enabled() else torch.float16
    if attn_mask is not None and attn_mask.is_floating_point(): attn_mask = attn_mask.to(dtype)
    return full_attention(q.to(dtype), k.to(dtype), v.to(dtype), attn_mask, *args, **kwargs).to(q.dtype)

def in_32_bit(convolve):
    def run(x, weight, bias=None, *args, **kwargs):
        if x.dtype != torch.bfloat16: return convolve(x, weight, bias, *args, **kwargs)
        return convolve(x.float(), weight.float(), None if bias is None else bias.float(), *args, **kwargs).to(x.dtype)
    return run

class OwnGradient(torch.autograd.Function):
    """Copies the gradient. Otherwise it is a slice that keeps the gradient of the whole history in memory, for every layer."""
    forward = staticmethod(lambda ctx, x: x.view_as(x))
    backward = staticmethod(lambda ctx, grad: grad.clone())

def own(conditions):
    return conditions._replace(**{n: vidu.KV(*map(OwnGradient.apply, kv)) for n, kv in conditions._asdict().items() if kv is not None})

def keep_history_off_gpu():
    pack, block = vidu.pack_kv, vidu.DenseBlock
    vidu.pack_kv = lambda saved, compressor: pack(saved, compressor) if compressor else [tuple(t.cpu() for t in layer) for layer in saved]
    forward, prepare = block.forward, block.prepare_conditions
    near = lambda history, x: [vidu.KV(kv.key.to(x.device), kv.value.to(x.device)) for kv in history]
    # Moved inside the block, so that checkpointing does not hold every layer's copy on the GPU.
    block.forward = lambda self, video, step, conditions, history, *a: forward(self, video, step, own(conditions), near(history, video), *a)
    block.prepare_conditions = lambda self, caption, audio, history, *a: prepare(self, caption, audio, near(history, audio), *a)

def longest_history():
    # For the fit test: always train on the last part of the clip, which needs the most memory.
    randint = torch.randint
    torch.randint = lambda low, *a, **k: torch.tensor([a[0] - 1]) if low == 1 else randint(low, *a, **k)

def use_16_bit():
    torch.nn.functional.scaled_dot_product_attention = attention
    for name in ("conv2d", "conv3d"): setattr(torch.nn.functional, name, in_32_bit(getattr(torch.nn.functional, name)))
    packed.load_quant_kernels = lambda: None
    packed.CompressedINT8Linear._require_8bit_gemm = lambda self, device: None
    packed.CompressedINT8Linear._gemm = gemm
    packed._W8A8LinearFunction.backward = staticmethod(torch.autograd.function.once_differentiable(backward))

if __name__ == "__main__":
    use_16_bit()
    if "sft:data_process" in sys.argv: ViduS3AvatarPipeline.load_models_to_device = swap
    if "sft:train" in sys.argv:
        keep_history_off_gpu()
        if os.environ.get("LONGEST"): longest_history()
    sys.argv = sys.argv[1:]
    runpy.run_path(sys.argv[0], run_name="__main__")
''')
SMALL = "DiffSynth-Studio/Vidu-S3-EntroPack:models/"
encode = f"""accelerate launch --num_processes 1 {t4} examples/vidu_s3/model_training/train.py --dataset_base_path {clips} --dataset_metadata_path {clips}/metadata.json \
 --data_file_keys video,input_audio --extra_inputs input_audio --num_frames {FRAMES} --height 512 --width 512 --dataset_repeat 1 \
 --model_id_with_origin_paths "GensPI/Vidu-S3:audio_vae/model.safetensors,{SMALL}text_encoder_8bpp.safetensors,facebook/wav2vec2-base-960h:model.safetensors,Wan-AI/Wan2.2-TI2V-5B:Wan2.2_VAE.pth" \
 --output_path {WORK}/cache --lora_base_model dit --use_gradient_checkpointing --task sft:data_process"""
ready = run("prepare clips", encode)
need(ready or TEST)  # a test still makes the "before" video, to check that step too

for i, r in enumerate(rows):  # clips listed more than once are trained on more often
    for n in range(1, times[r["video"]]): shutil.copy(WORK / f"cache/0/{i}.pth", WORK / f"cache/0/{i}-{n}.pth")

# The card only has room to learn from the newest half second of each clip at a time; the part before it is still used as history.
def train(gpus, folder, more=""):
    several = "--multi_gpu --num_machines 1 --mixed_precision no --dynamo_backend no" if gpus > 1 else ""
    return f"""CUDA_VISIBLE_DEVICES={"0,1" if gpus > 1 else "0"} accelerate launch --num_processes {gpus} {several} {t4} examples/vidu_s3/model_training/train.py \
 --dataset_base_path {WORK}/cache --dataset_repeat {3 if TEST else 1} \
 --model_id_with_origin_paths "{SMALL}avatar_mini_int8_4bpp_5bpp.safetensors" --learning_rate 1e-4 --num_epochs {1 if TEST else 100} --remove_prefix_in_ckpt pipe.dit. \
 --output_path {folder} --lora_base_model dit --lora_target_modules x_qkv,x_proj,a_qkv,a_proj,c_qkv,c_proj,linear_fc1,linear_fc2 --lora_rank 32 \
 --use_gradient_checkpointing --use_gradient_checkpointing_offload --no-enable_grad_on_past_chunks --find_unused_parameters --enable_csv_log --task sft:train {more}"""
if TEST: os.environ["LONGEST"] = "1"
end = time.time() + HOURS * 3600
trained = train_for("train on two GPUs", HOURS * 3600, train(2, OUT / "lora"), OUT / "lora")
if not TEST and end - time.time() > 3600 or not trained:
    more = f"--lora_checkpoint {trained[-1]}" if trained else ""
    trained += train_for("train on one GPU", end - time.time(), train(1, OUT / "lora-one", more), OUT / "lora-one")
need(trained)

make = WORK / "make.py"
make.write_text(f'''
import sys, torch
from pathlib import Path
from PIL import Image
from diffsynth.pipelines.vidu_s3 import ViduS3AvatarPipeline, ModelConfig
from diffsynth.utils.data.audio import read_audio, convert_to_stereo
from diffsynth.utils.data.audio_video import write_video_audio
v = dict(offload_dtype="disk", offload_device="disk", onload_dtype="disk", onload_device="disk", preparing_dtype=torch.bfloat16, preparing_device="cuda",
         computation_dtype=torch.bfloat16, computation_device="cuda", pin_memory=True)
small = lambda f: ModelConfig(model_id="DiffSynth-Studio/Vidu-S3-EntroPack", origin_file_pattern="models/" + f, **v)
pipe = ViduS3AvatarPipeline.from_pretrained(torch_dtype=torch.bfloat16, vram_limit=14, model_configs=[
    small("avatar_mini_int8_4bpp_5bpp.safetensors"), small("refiner_avatar_int8_5bpp.safetensors"), small("text_encoder_8bpp.safetensors"),
    ModelConfig(model_id="GensPI/Vidu-S3", origin_file_pattern="lightvae/decoder.safetensors", **v),
    ModelConfig(model_id="GensPI/Vidu-S3", origin_file_pattern="audio_vae/model.safetensors", computation_dtype=torch.float32),
    ModelConfig(model_id="facebook/wav2vec2-base-960h", origin_file_pattern="model.safetensors"),
    ModelConfig(model_id="Wan-AI/Wan2.2-TI2V-5B", origin_file_pattern="Wan2.2_VAE.pth", **v)],
    tokenizer_config=ModelConfig(model_id="google/t5gemma-9b-9b-prefixlm-it", origin_file_pattern="./"))
if sys.argv[1] != "none": pipe.load_lora(pipe.dit, sys.argv[1])
size, eyes = int(sys.argv[3]), sys.argv[4]
photo = Image.open("{DATA}/photo.png").convert("RGB").resize((size, size), Image.LANCZOS)
audio, _ = read_audio("{DATA}/line.wav", resample=True, resample_rate=48000)
audio = convert_to_stereo(audio).unsqueeze(0)
seconds = 5
audio = torch.nn.functional.pad(audio, (0, max(0, seconds * 48000 - audio.shape[-1])))[..., :seconds * 48000]
prompt = "A man with short black hair sits at a desk in a tan blazer and black turtleneck in front of a blurred turquoise background. Sharp studio video. He looks at the camera and speaks in English with accurate lip movements and " + eyes + ", small head movements and gentle hand gestures. Static camera."
images = pipe(prompts=[prompt], time_ranges=[[0.0, float(seconds)]], first_frame=photo, height=size, width=size, audio=audio, duration=seconds, seed=42,
              kv_compress_config=[{{"method": "entropack", "target_bpp": 4.0}}])
sound = torch.cat([torch.zeros(1, 2, 2000), audio], dim=-1)[..., :len(images) * 2000]
write_video_audio(images, sound[0], sys.argv[2], fps=24, audio_sample_rate=48000)
''')
# The untrained model blinked 131 times a minute (his real desk clips: 13), so the last two videos ask for open eyes.
SAME, OPEN = "natural blinking", "a steady gaze with open eyes, blinking only once"
half, last = trained[(len(trained) - 1) // 2], trained[-1]
videos = [("after", last, 512, SAME)]
if not TEST: videos += [("after-open-eyes", last, 512, OPEN), ("half-trained-open-eyes", half, 512, OPEN), ("after-open-eyes-large", last, 640, OPEN)]
for name, weights, size, eyes in videos:
    run("video " + name, f"python {t4} {make} {weights} {OUT}/{name}.mp4 {size} '{eyes}'")
for f in trained:
    if f not in (half, last): f.unlink()
print("Kept:", half, last)
print("Files:", [(str(p.relative_to(OUT)), p.stat().st_size // 1000) for p in OUT.rglob("*") if p.is_file()])
