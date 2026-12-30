# Teaching a talking-video model the examiner's face

Work in progress: the job has not finished a run yet. It trains a small add-on (LoRA) for
[Vidu S3 Avatar](https://huggingface.co/GensPI/Vidu-S3), in the
[compressed version](https://huggingface.co/DiffSynth-Studio/Vidu-S3-EntroPack), on Kaggle's free GPU.
The recordings, clips and results stay in `media/examiner-training/`, which is not committed.

1. `cut_clips.py VIDEO NAME media/examiner-training/clips` cuts shots of one person facing the camera. Look at every clip:
   it can let other people or captions through.
2. `make_dataset.py` builds `dataset/` from the clips named in `KEEP`. Add `photo.png` (square) and `line.wav` (one exam line).
3. Upload `dataset/` as a **private** Kaggle dataset, and write `job/kernel-metadata.json` for your account (not committed).
4. `kaggle kernels push -p training/job --accelerator NvidiaTeslaT4 -t 7200` runs the job. With `TEST = True` it only checks that
   everything fits. `wait_job.sh test1` waits for it and fetches the log and videos.

The Vidu S3 licence allows commercial use below $1 million yearly revenue, but not in the EU, the UK, the USA or South Korea.
