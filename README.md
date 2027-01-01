# SpeakingMock

An English speaking mock test with an AI examiner. It has accounts with 3 free tests,
schools with a teacher page, recording, grading and a report. Payments are not built yet.

## Run

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env      # add the Azure Speech key and region
ant auth login            # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
.venv/bin/python main.py
```

Open http://localhost:8000 in Google Chrome. Run the tests with `.venv/bin/python -m pytest`.

### Free local model

To run without paying for Claude, install [Ollama](https://ollama.com), download a model and put its name in `.env` as
`LOCAL_MODEL`. It then writes the follow-up questions and does the grading, and answers are not sent to Anthropic. Audio
still goes to Azure if its key is set. Tests are graded one at a time. Check the model's bands (see below) before
students rely on them.

### Free speech analysis

Without Azure, the app can write down the answers and score pronunciation on this computer. No audio leaves it for grading.

```bash
.venv/bin/pip install -r requirements-speech.txt
```

- Into `media/whisper/`, put `model.bin`, `config.json`, `tokenizer.json` and `vocabulary.txt` from
  [faster-whisper-small.en](https://huggingface.co/Systran/faster-whisper-small.en) (MIT).
- Into `media/phonemes/`, put `onnx/model_int8.onnx` and `vocab.json` from
  [wav2vec2-lv-60-espeak-cv-ft](https://huggingface.co/onnx-community/wav2vec2-lv-60-espeak-cv-ft-ONNX) (Apache 2.0).

It measures how clearly sounds are said, not stress or intonation. Its scores agree well with experts' scores for a whole
speaker, but not for a single word, so the report names sounds to practise. The table that turns the score into a band
(`BANDS` in `app/listening.py`) is our estimate and needs examiners' pronunciation bands to check it. A recording that cuts
in and out gets no pronunciation band. eSpeak NG, which supplies the expected sounds, is GPL-3.0: this matters if you give
the software to others, so ask a lawyer before you do.

## How it works

| File | Job |
|---|---|
| `app/exam.py` | Exam order and timing |
| `app/questions.py` | Original question bank |
| `app/llm.py`, `app/rubric.py` | Follow-up questions, grading and spoken feedback with Claude or a local model |
| `app/speech.py` | Pauses, and transcript and pronunciation from Azure Speech |
| `app/listening.py` | Free transcript and pronunciation on this computer |
| `app/grading.py` | Builds the report |
| `app/practice.py` | Practice questions, phrases to say again, and the streak |
| `app/accounts.py` | Users, logins, schools and test allowances |
| `static/parent.html` | Page where a parent gives or withdraws permission |
| `app/clips.py`, `app/voice.py`, `app/natural.py` | Recorded examiner clips, the free voice, and the copied voice |
| `app/intonation.py` | Checks that a sentence ends with a natural tone |
| `evals/` | Compares our bands with known bands |
| `static/` | The exam room and report (`app.js`), home and practice (`practice.js`), the studio scene and front page (`studio.js`), and the speaking games (`games.js`) |

Recordings and reports are stored in `data/`, which is not committed.

## Practice between tests

Three speaking games (Rapid fire, Don't stop and Echo) keep only the best score. The first two measure speed and length in the
browser; Echo checks the words.

Practice does not use up a test. A student answers one question and sees their pace, pauses and words, then tips from the
AI. Mistakes from graded tests and from these tips become phrases to say correctly, which come back after 1, 3, 7 and 21
days. Practice recordings are measured and not stored, but the corrected phrases are, until the test or account is deleted.
With the free speech analysis installed, practice audio stays on this computer. Without it, Chrome's speech recognition
writes down the words, and that sends the audio to Google. The tips come from Claude or the local model, like the grading.

## Administration

```bash
.venv/bin/python manage.py create-school "School name" --tests 50   # prints the join code
.venv/bin/python manage.py make-teacher teacher@example.com CODE    # the teacher signs up first
.venv/bin/python manage.py grant student@example.com 5
```

A test is charged when grading starts and given back if grading fails.

## Students under 18

A student under 18 cannot record or be graded until a parent agrees through the private link the student sends them, or
a teacher confirms that the school holds a signed form. A school's confirmation stops counting if the student leaves that
school. When a parent withdraws permission, the student's recordings and reports are deleted.
Nothing proves that the person who opens the link is the parent, so ask a lawyer whether that is enough in your country.
To correct a mistyped date of birth: `.venv/bin/python manage.py set-birth-date student@example.com 2009-05-31`

## Examiner clips

`docs/examiner-script.csv` lists every scripted line with its file name. Put each recording in `media/examiner/` under
that name (`.mp4`, `.webm`, `.m4a`, `.mp3` or `.wav`), plus a silent looping `idle.mp4` of the examiner listening, or a photo of them as `idle.jpg`. For the
studio scene on the front page, add `cutout.webp` (or `.png`): the examiner from the chest up, looking at the camera, with a transparent background. He appears
on every page, behind the desk. Lines without
a recording use the computer voice. Claude normally writes the last question of each Part 1 topic and most of Part 3, to
react to the answers. A question that has a recording is asked as written instead, unless the free voice below is installed. The spoken feedback is different for
every student, so it always uses the computer voice until a cloned voice is added. Changing the wording of a line changes its file name, so recreate the script after editing questions:
`.venv/bin/python manage.py examiner-script > docs/examiner-script.csv`

After adding or changing recordings, run `.venv/bin/python manage.py time-words` (it needs the free speech analysis). Some
lines begin with a reaction to an earlier answer ("I see."). Practice asks one question at a time, so this saves a copy of the
question alone. It also measures when each word is said, so that the words on the screen keep pace with the voice.

When the short reactions in `app/exam.py` are recorded too, the AI picks the one that suits each answer and a recorded
question follows, so the whole test is in one voice. Set `LIVE_QUESTIONS=1` in `.env` to have questions made up instead.

### Free voice

[Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) (Apache 2.0) runs on this computer. Download `kokoro-v1.0.onnx` and
`voices-v1.0.bin` from the [model files](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0) into
`media/kokoro/`, then:

```bash
.venv/bin/pip install -r requirements-voice.txt
.venv/bin/python manage.py make-voice media/examiner   # a clip for every scripted line
```

When it is installed, the app also uses it during the test to speak the questions that react to the student. These are
made on request and not stored. For another British voice, set `EXAMINER_VOICE` in `.env` (for example `bm_fable` or
`bf_emma`) and make the clips again. Set `EXAMINER_VOICE=` when you use recordings of a real examiner, so the voice does
not change during the test.

### Natural voice

The phrases students practise, and the feedback in an English report, can be spoken with a copy of the examiner's own voice (Qwen3-TTS, Apache 2.0). It needs an Apple
silicon Mac and the examiner's permission.

```bash
python3.11 -m venv media/natural-voice/venv
media/natural-voice/venv/bin/pip install mlx-audio==0.6.13 soundfile
media/natural-voice/venv/bin/hf download mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit --local-dir media/natural-voice/model
```

Put 10 to 15 seconds of the examiner speaking clearly, ending in silence, in `media/examiner-voice/reference-quiet-end.wav`, and
exactly what they say in `reference.txt` beside it. A phrase takes about a second. The voice and the local model do not fit in
16 GB together, so they take turns. During a test or grading, and without this voice, phrases use the free voice above.
Speech recognition checks each phrase before a student hears it, because the model can get a word wrong. The tune is checked too
(`app/intonation.py`): statements and "what" questions should fall at the end, and yes/no questions should rise. The best of up to four takes is kept.

### Long HeyGen takes

A voice generated by HeyGen can be made in a few long takes instead of one file per line. Ask for timestamps, with an
empty line between the script lines, and save the WAV and its `original_characters` list. Then cut it:
`.venv/bin/python manage.py cut-take take.wav take.json media/heygen-voice`
It prints how many lines still have no clip. Move the clips into `media/examiner/` when the set is complete, because with
a partial set the voice changes during the test. To hear a partial set, start the app with
`SPEAKINGMOCK_MEDIA_DIR=media/heygen-voice`.

## Checking the bands

`.venv/bin/python -m evals.run --repeat 3` grades the samples in `evals/synthetic.json`, which only checks that the grader
is sensible and consistent. To measure accuracy, make a file in the same format from tests graded by qualified examiners.
This calls Claude and costs money, unless `LOCAL_MODEL` is set.

## Before real students use it

- Compare the bands with qualified examiners' bands on the same recordings.
- Confirm how the Speaking average is rounded. It is currently rounded down to a half band (`overall_band`).
- Add HTTPS (and set `COOKIE_SECURE=1`), email verification, password reset by email, payments and a retention period for recordings.
- Have a native speaker and a lawyer check the Uzbek and Russian text in `static/parent.js`.
- The live transcript uses Chrome's speech recognition, which sends audio to Google. List it in the privacy policy with
  Azure and Anthropic.
