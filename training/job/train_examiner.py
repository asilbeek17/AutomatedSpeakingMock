"""Kaggle job: teach Vidu S3 Avatar (compressed) the examiner's face with a LoRA, then make one exam line without and with it.
TEST = True only checks that everything fits in the free 16 GB card, using 2 clips and a few steps."""
import json, os, shutil, subprocess, sys, threading, time
from pathlib import Path

TEST = True
EPOCHS, FRAMES = 20, 121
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

def need(ok):
    if not ok: sys.exit("Stopped: the step above failed.")

threading.Thread(target=watch, daemon=True).start()
run("machine", "nvidia-smi; free -g; df -h /kaggle/tmp /kaggle/working; python -c 'import torch; print(torch.__version__, torch.version.cuda)'", WORK)
need(run("code", f"git clone -q https://github.com/modelscope/DiffSynth-Studio.git && cd DiffSynth-Studio && git checkout -q {CODE}", WORK))
import torch
cuda = "cuda13" if (torch.version.cuda or "").startswith("13") else "cuda12"
need(run("install", f"pip install -q -e '.[audio]' 'entropack[{cuda}]' && python -c 'import torch, entropack, torchcodec; print(torch.__version__, torch.cuda.is_available())'"))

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
if TEST: rows = rows[:1] + [r for r in rows if r["video"].startswith("white")][:1]
clips = WORK / "clips"; clips.mkdir(exist_ok=True)
for r in rows: shutil.copy(DATA / r["video"], clips)
(clips / "metadata.json").write_text(json.dumps(rows))

swap = WORK / "encode.py"
swap.write_text('''"""Run DiffSynth's train.py for clip preparation, keeping only the encoder in use on the GPU.
The 9 GB text encoder and the video encoder do not fit in 16 GB together, and the toolkit's own offloading cannot move compressed weights."""
import runpy, sys, torch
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

if __name__ == "__main__":
    ViduS3AvatarPipeline.load_models_to_device = swap
    sys.argv = sys.argv[1:]
    runpy.run_path(sys.argv[0], run_name="__main__")
''')
SMALL = "DiffSynth-Studio/Vidu-S3-EntroPack:models/"
encode = f"""accelerate launch --num_processes 1 {swap} examples/vidu_s3/model_training/train.py --dataset_base_path {clips} --dataset_metadata_path {clips}/metadata.json \
 --data_file_keys video,input_audio --extra_inputs input_audio --num_frames {FRAMES} --height 512 --width 512 --dataset_repeat 1 \
 --model_id_with_origin_paths "GensPI/Vidu-S3:audio_vae/model.safetensors,{SMALL}text_encoder_8bpp.safetensors,facebook/wav2vec2-base-960h:model.safetensors,Wan-AI/Wan2.2-TI2V-5B:Wan2.2_VAE.pth" \
 --output_path {WORK}/cache --lora_base_model dit --use_gradient_checkpointing --task sft:data_process"""
ready = run("prepare clips", encode)
need(ready or TEST)  # a test still makes the "before" video, to check that step too

repeat, epochs = (3, 1) if TEST else (1, EPOCHS)
train = f"""accelerate launch --num_processes 1 examples/vidu_s3/model_training/train.py --dataset_base_path {WORK}/cache --dataset_repeat {repeat} \
 --model_id_with_origin_paths "{SMALL}avatar_mini_int8_4bpp_5bpp.safetensors" --learning_rate 1e-4 --num_epochs {epochs} --remove_prefix_in_ckpt pipe.dit. \
 --output_path {OUT}/lora --lora_base_model dit --lora_target_modules x_qkv,x_proj,a_qkv,a_proj,c_qkv,c_proj,linear_fc1,linear_fc2 --lora_rank 32 \
 --use_gradient_checkpointing --find_unused_parameters --enable_csv_log --task sft:train"""
done = ready and (run("train", train) or run("train, low memory", train + " --use_gradient_checkpointing_offload --no-enable_grad_on_past_chunks"))
need(done or TEST)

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
photo = Image.open("{DATA}/photo.png").convert("RGB").resize((512, 512))
audio, _ = read_audio("{DATA}/line.wav", resample=True, resample_rate=48000)
audio = convert_to_stereo(audio).unsqueeze(0)
seconds = 5
audio = torch.nn.functional.pad(audio, (0, max(0, seconds * 48000 - audio.shape[-1])))[..., :seconds * 48000]
prompt = "A man with short black hair sits at a desk in a tan blazer and black turtleneck in front of a blurred turquoise background. Sharp studio video. He looks at the camera and speaks in English with accurate lip movements and natural blinking, small head movements and gentle hand gestures. Static camera."
images = pipe(prompts=[prompt], time_ranges=[[0.0, float(seconds)]], first_frame=photo, height=512, width=512, audio=audio, duration=seconds, seed=42,
              kv_compress_config=[{{"method": "entropack", "target_bpp": 4.0}}])
sound = torch.cat([torch.zeros(1, 2, 2000), audio], dim=-1)[..., :len(images) * 2000]
write_video_audio(images, sound[0], sys.argv[2], fps=24, audio_sample_rate=48000)
''')
trained = sorted((OUT / "lora").glob("*.safetensors"), key=lambda p: p.stat().st_mtime)
run("video before training", f"python {make} none {OUT}/before.mp4")
if trained: run("video after training", f"python {make} {trained[-1]} {OUT}/after.mp4")
need(done)
print("Files:", [(str(p.relative_to(OUT)), p.stat().st_size // 1000) for p in OUT.rglob("*") if p.is_file()])
