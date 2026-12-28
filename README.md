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

## How it works

| File | Job |
|---|---|
| `app/exam.py` | Exam order and timing |
| `app/questions.py` | Original question bank |
| `app/llm.py`, `app/rubric.py` | Follow-up questions, grading and spoken feedback with Claude or a local model |
| `app/speech.py` | Pauses, and transcript and pronunciation from Azure Speech |
| `app/grading.py` | Builds the report |
| `app/accounts.py` | Users, logins, schools and test allowances |
| `static/parent.html` | Page where a parent gives or withdraws permission |
| `app/clips.py` | Recorded examiner clips |
| `evals/` | Compares our bands with known bands |
| `static/` | The exam room |

Recordings and reports are stored in `data/`, which is not committed.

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
that name (`.mp4`, `.webm`, `.m4a` or `.mp3`), plus a silent looping `idle.mp4` of the examiner listening. Lines without
a recording use the computer voice. Claude normally writes the last question of each Part 1 topic and most of Part 3, to
react to the answers. A question that has a recording is asked as written instead. The spoken feedback is different for
every student, so it always uses the computer voice until a cloned voice is added. Changing the wording of a line changes its file name, so recreate the script after editing questions:
`.venv/bin/python manage.py examiner-script > docs/examiner-script.csv`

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
