"use strict";
const $ = (id) => document.getElementById(id);
const RATE = 16000;
const PART_NAMES = { 0: "", 1: "Part 1: Interview", 2: "Part 2: Long turn", 3: "Part 3: Discussion" };
// Silence, in seconds, that ends an answer. The long turn only ends by button or time limit.
const END_SILENCE = { intro: 2, ready: 1.2, part1: 2.5, rounding: 2.5, part3: 3.5 };
const NO_SPEECH_LIMIT = 15;

let stream, audioContext, sessionId;
let onSamples = () => {};
let inProgress = false;
let me = null;
let settings = {}; // what this server can do, from /api/config

function show(id) {
  for (const screen of document.querySelectorAll(".screen")) screen.hidden = screen.id !== id;
  $("log-in").hidden = id !== "auth";
  document.body.classList.toggle("in-exam", id === "exam");
}
// Changes the page. Where the browser can, the examiner moves from his old place to his new one.
async function change(draw) {
  if (!document.startViewTransition || calm.matches || document.hidden) { draw(); return; }
  const moving = document.startViewTransition(draw);
  moving.ready.catch(() => {});
  moving.finished.catch(() => {});
  await moving.updateCallbackDone;
}
function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function api(path, options) {
  let response;
  try {
    response = await fetch("/api" + path, options);
  } catch {
    throw new Error("The server could not be reached. Check your connection.");
  }
  if (response.status === 204) return null;
  if (response.status === 401 && me) {
    me = null;
    if (!inProgress) route();
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : `Request failed (${response.status})`);
  return body;
}

/* Devices */

async function openDevices(camera = true) {
  // The examiner and the candidate take turns, so there is no echo to remove, and removing it can cut into the speech.
  const audio = { echoCancellation: false, noiseSuppression: false, autoGainControl: true };
  try {
    if (!camera) throw new Error("only the microphone is wanted");
    stream = await navigator.mediaDevices.getUserMedia({ audio, video: { width: 1280, height: 720 } });
  } catch (error) {
    // A missing camera should not stop someone from taking the test; a missing microphone must.
    stream = await navigator.mediaDevices.getUserMedia({ audio });
    if (camera) $("preview-text").textContent = "No camera available. You can still take the test.";
  }
  if (stream.getVideoTracks().length) $("preview").srcObject = $("self").srcObject = stream;
  audioContext = new AudioContext({ sampleRate: RATE });
  await audioContext.audioWorklet.addModule("recorder-worklet.js");
  const recorder = new AudioWorkletNode(audioContext, "recorder", { numberOfOutputs: 0, channelCount: 1, channelCountMode: "explicit" });
  recorder.port.onmessage = (event) => onSamples(event.data);
  audioContext.createMediaStreamSource(stream).connect(recorder);
}

function closeDevices() {
  onSamples = () => {};
  if (stream) stream.getTracks().forEach((track) => track.stop());
  if (audioContext) audioContext.close();
  stream = audioContext = null;
  $("preview").srcObject = $("self").srcObject = null;
}

function loudness(samples) {
  let sum = 0;
  for (const s of samples) sum += s * s;
  return Math.sqrt(sum / samples.length);
}

function encodeWav(chunks) {
  const length = chunks.reduce((n, c) => n + c.length, 0);
  const view = new DataView(new ArrayBuffer(44 + length * 2));
  const text = (at, s) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF"); view.setUint32(4, 36 + length * 2, true); text(8, "WAVEfmt ");
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, RATE, true); view.setUint32(28, RATE * 2, true);
  view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  text(36, "data"); view.setUint32(40, length * 2, true);
  let at = 44;
  for (const chunk of chunks) for (const s of chunk) {
    view.setInt16(at, Math.max(-1, Math.min(1, s)) * 32767, true);
    at += 2;
  }
  return new Blob([view], { type: "audio/wav" });
}

/* Examiner voice. A recorded clip of the examiner is used when there is one, and the computer voice when not. */

async function setUpIdle(url) {
  if (!url) return;
  if (/\.(jpg|png)$/.test(url)) {
    // A photo does not move, so the sound bars stay to show when the examiner is speaking.
    $("portrait").src = url;
    $("portrait").hidden = false;
    $("examiner").classList.add("photo");
    return;
  }
  $("idle").src = url;
  $("idle").hidden = false;
  document.querySelector(".voice").hidden = true;
}

async function playClip(url) {
  await wakeSpeakers();
  return new Promise((resolve) => {
    const video = $("clip");
    let timer;
    const finish = (ok) => { clearTimeout(timer); video.onended = video.onerror = null; video.hidden = true; resolve(ok); };
    // Give up if the clip cannot load, but let a clip that is playing run to its end.
    timer = setTimeout(() => finish(false), 8000);
    video.onended = () => finish(true);
    video.onerror = () => finish(false);
    video.onplaying = () => { clearTimeout(timer); video.hidden = video.videoWidth === 0; };
    video.src = url;
    video.play().catch(() => finish(false));
  });
}

/* A question in several pieces: a recorded reaction and question, or one made up during the test, sentence by sentence. */
async function playParts(url, parts) {
  // `parts` is a list of recordings, or how many sentences the server can make.
  const urls = Array.isArray(parts) ? parts : Array.from({ length: parts }, (_, i) => `${url}/${i}`);
  const count = urls.length;
  const load = (i) => {
    const part = fetch(urls[i], { signal: AbortSignal.timeout(8000) }).then((r) => { if (!r.ok) throw new Error("no voice"); return r.blob(); });
    part.catch(() => {}); // handled when its turn comes
    return part;
  };
  try {
    let next = load(0);
    for (let i = 0; i < count; i++) {
      const source = URL.createObjectURL(await next);
      if (i + 1 < count) next = load(i + 1);
      const played = await playClip(source);
      URL.revokeObjectURL(source);
      if (!played) return false;
    }
    return true;
  } catch { return false; }
}

let voice = null;
let utterance; // kept here because Chrome drops the "end" event of an utterance that is garbage collected
function chooseVoice() {
  const english = speechSynthesis.getVoices().filter((v) => v.lang.startsWith("en"));
  const british = english.filter((v) => v.lang === "en-GB");
  voice = british.find((v) => v.name.startsWith("Daniel")) || british.find((v) => v.localService) || british[0] || english[0] || null;
}
speechSynthesis.addEventListener("voiceschanged", chooseVoice);
chooseVoice();

// Resolves to false if Chrome never started the sentence, which happens now and then.
function speakSentence(sentence, spokenBy = voice, lang = "en-GB") {
  return new Promise((resolve) => {
    let started = false, settled = false;
    const settle = () => {
      if (settled) return;
      settled = true;
      clearTimeout(startTimer);
      clearTimeout(endTimer);
      resolve(started);
    };
    const abandon = () => { settle(); speechSynthesis.cancel(); };
    const startTimer = setTimeout(abandon, 1200);
    const endTimer = setTimeout(abandon, 4000 + sentence.length * 120);
    utterance = new SpeechSynthesisUtterance(sentence);
    if (spokenBy) utterance.voice = spokenBy;
    utterance.lang = lang;
    utterance.rate = 0.95;
    utterance.onstart = () => { started = true; clearTimeout(startTimer); };
    utterance.onend = utterance.onerror = settle;
    speechSynthesis.speak(utterance);
  });
}

// Chrome can stop partway through long passages, so speak one sentence at a time.
const sentences = (text) => text.match(/[^.?!]+[.?!]*\s*/g) || [text];

async function speak(text, clip, parts) {
  $("status").textContent = "The examiner is speaking";
  $("examiner").classList.add("speaking");
  if (clip && await (parts ? playParts(clip, parts) : playClip(clip))) {
    $("examiner").classList.remove("speaking");
    $("caption").textContent = "";
    return;
  }
  let heard = true;
  for (const sentence of sentences(text)) {
    let ok = false;
    for (let attempt = 0; attempt < 3 && !ok; attempt++) {
      ok = await speakSentence(sentence.trim());
      await sleep(150); // starting the next sentence immediately makes Chrome stall
    }
    heard = heard && ok;
  }
  $("examiner").classList.remove("speaking");
  // Never leave a candidate without the question: show it if it could not be spoken.
  $("caption").textContent = heard ? "" : text;
}

/* Reading the feedback aloud, after the test */

let reading = 0; // changes whenever reading must stop
function stopReading() {
  reading++;
  stopSound();
  if (!inProgress) speechSynthesis.cancel();
}
function feedbackVoice(language) {
  return language === "en" ? voice : speechSynthesis.getVoices().find((v) => v.lang.startsWith(language)) || null;
}
// `recordings` holds the server's recordings for each block, in the examiner's own voice. Without them, the browser reads.
async function readAloud(blocks, language, recordings = [], started = () => {}, turned = () => {}) {
  stopReading();
  const mine = reading, reader = feedbackVoice(language);
  for (const [i, block] of blocks.entries()) {
    const urls = recordings[i] || [];
    block.classList.add("now");
    turned(i);
    let heard = urls.length > 0;
    for (const [j, url] of urls.entries()) {
      heard = await playThenLoad(url, urls[j + 1] || recordings[i + 1]?.[0], started);
      if (reading !== mine) { block.classList.remove("now"); return; }
      if (!heard) break;
    }
    if (heard || !reader) { block.classList.remove("now"); continue; }
    started();
    for (const sentence of sentences(block.textContent)) {
      for (let attempt = 0, ok = false; attempt < 3 && !ok && reading === mine; attempt++) {
        ok = await speakSentence(sentence.trim(), reader, reader.lang);
        await sleep(150);
      }
    }
    block.classList.remove("now");
    if (reading !== mine) return;
  }
}

/* Live transcript, used for follow-up questions and as a backup for grading. */

function startTranscript() {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return { stop: async () => "" };
  const finished = [];
  let current = [], active = true, ended = () => {};
  const recognition = new Recognition();
  recognition.lang = "en-US";
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.onresult = (event) => { current = [...event.results].map((r) => r[0].transcript.trim()); };
  recognition.onerror = (event) => {
    if (event.error === "not-allowed" || event.error === "service-not-allowed") active = false;
  };
  recognition.onend = () => {
    finished.push(...current);
    current = [];
    if (active) { try { recognition.start(); } catch { ended(); } } else ended();
  };
  recognition.start();
  return {
    async stop() {
      active = false;
      const closed = new Promise((resolve) => { ended = resolve; });
      recognition.stop();
      await Promise.race([closed, sleep(1500)]);
      return [...finished, ...current].join(" ");
    },
  };
}

/* Exam */

function formatTime(seconds) {
  const s = Math.max(0, Math.ceil(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function record(step) {
  return new Promise((resolve) => {
    const chunks = [];
    const transcript = startTranscript();
    const silenceLimit = END_SILENCE[step.kind];
    let seconds = 0, spoken = 0, quiet = 0, noise = 0.01, done = false;
    $("status").textContent = "Your turn to speak";
    $("you").classList.add("listening");
    $("finish").hidden = false;
    $("repeat").hidden = step.kind === "long_turn";

    async function end(repeat) {
      if (done) return;
      done = true;
      onSamples = () => {};
      $("you").classList.remove("listening");
      $("finish").hidden = $("repeat").hidden = true;
      $("timer").textContent = "";
      $("status").textContent = repeat ? "" : "One moment";
      const text = await transcript.stop();
      resolve(repeat ? null : { audio: encodeWav(chunks), text });
    }
    onSamples = (samples) => {
      chunks.push(samples);
      const length = samples.length / RATE;
      const level = loudness(samples);
      $("you").style.setProperty("--level", Math.min(1, level * 8).toFixed(2));
      seconds += length;
      // Follow the background noise down quickly and up slowly.
      noise = level < noise ? noise * 0.9 + level * 0.1 : Math.min(0.03, noise * 1.0005);
      if (level > Math.max(0.008, noise * 3)) { spoken += length; quiet = 0; } else quiet += length;
      if (step.kind === "long_turn") $("timer").textContent = formatTime(step.max_seconds - seconds);
      if (spoken > 0.4) $("repeat").hidden = true;
      if (seconds >= step.max_seconds) end(false);
      else if (silenceLimit && spoken > 0.4 && quiet >= silenceLimit) end(false);
      else if (silenceLimit && spoken <= 0.4 && seconds >= NO_SPEECH_LIMIT) end(false);
    };
    $("finish").onclick = () => end(false);
    $("repeat").onclick = () => end(true);
  });
}

async function prepare(step) {
  $("card-topic").textContent = step.card.topic;
  $("card-points").replaceChildren(...step.card.points.map((p) => el("li", p)));
  $("card-final").textContent = step.card.final;
  $("notes").value = "";
  $("card").hidden = false;
  $("status").textContent = "Preparation time";
  $("finish").textContent = "I’m ready to speak";
  $("finish").hidden = false;
  await new Promise((resolve) => {
    const endsAt = Date.now() + step.prep_seconds * 1000;
    const tick = setInterval(() => {
      $("timer").textContent = formatTime((endsAt - Date.now()) / 1000);
      if (Date.now() >= endsAt) finish();
    }, 200);
    const finish = () => { clearInterval(tick); resolve(); };
    $("finish").onclick = finish;
  });
  $("finish").hidden = true;
  $("finish").textContent = "I’ve finished";
  $("timer").textContent = "";
}

async function send(step, answer) {
  for (;;) {
    const form = new FormData();
    form.append("seq", step.seq);
    form.append("transcript", answer.text.slice(0, 10000));
    form.append("audio", answer.audio, "answer.wav");
    try {
      return (await api(`/sessions/${sessionId}/answers`, { method: "POST", body: form })).step;
    } catch (error) {
      $("status").textContent = `${error.message} Your answer is safe.`;
      $("retry").hidden = false;
      await new Promise((resolve) => { $("retry").onclick = resolve; });
      $("retry").hidden = true;
      $("status").textContent = "Sending";
    }
  }
}

async function runExam(step) {
  inProgress = true;
  $("nav").hidden = true;
  show("exam");
  while (step.kind !== "end") {
    $("part-label").textContent = PART_NAMES[step.part];
    [...$("parts").children].forEach((item, i) => { item.className = i + 1 < step.part ? "done" : i + 1 === step.part ? "now" : ""; });
    if (step.kind !== "long_turn") $("card").hidden = true;
    await speak(step.text, step.clip, step.clip_parts);
    if (step.kind === "long_turn") {
      await prepare(step);
      await speak(step.start_text, step.start_clip);
    }
    let answer;
    while (!(answer = await record(step))) await speak(step.text, step.clip, step.clip_parts);
    step = await send(step, answer);
  }
  $("part-label").textContent = "";
  await speak(step.text, step.clip, step.clip_parts);
  inProgress = false;
  closeDevices();
  justFinished = sessionId;
  location.hash = `report=${sessionId}`;
}

let justFinished = null; // the test whose feedback should start by itself
const newTest = () => { location.hash = "test"; };

/* Report */

function section(title, ...children) {
  const node = el("section");
  node.append(el("h2", title), ...children);
  return node;
}
function list(items) {
  const node = el("ul");
  node.append(...items.map((item) => el("li", item)));
  return node;
}
function button(label, className, onClick) {
  const node = el("button", label, className);
  node.onclick = onClick;
  return node;
}

const PART_KEYS = { part1: "Part 1", part2: "Part 2", part3: "Part 3", closing: "To finish" };

// His spoken feedback: the button is in his bubble at the top, and the words are in the cards below.
function spokenFeedback(id, r, spoken, top) {
  const keys = Object.keys(PART_KEYS), blocks = keys.map((key) => el("p", r.spoken_feedback[key])), recordings = keys.map((key) => spoken[key] || []);
  const cards = el("div", null, "feedback");
  keys.forEach((key, i) => cards.append(box("panel", el("h3", PART_KEYS[key]), blocks[i])));
  const bubble = top.picture.querySelector(".bubble"), line = bubble.querySelector(".says"), first = line.textContent;
  if (recordings[0].length || feedbackVoice(r.language)) {
    let active = false;
    const toggle = button("Listen to my feedback", "", async () => {
      if (active) { stopReading(); return; }
      active = true;
      toggle.textContent = "Getting ready. Press to stop";
      await readAloud(blocks, r.language, recordings, () => { toggle.textContent = "Stop"; top.picture.classList.add("speaking"); },
        (i) => { line.textContent = i === 3 ? "And one last thing." : `Let’s look at Part ${i + 1}.`; });
      active = false;
      toggle.textContent = "Listen to my feedback";
      line.textContent = first;
      top.picture.classList.remove("speaking");
    });
    bubble.append(box("bubble-actions", toggle));
    if (justFinished === id) toggle.onclick();
  } else {
    cards.prepend(el("p", "This computer has no voice for this language, so please read the feedback here.", "note"));
  }
  justFinished = null;
  return cards;
}

// Mistakes as cards. The student can cover the corrections and try to find them first.
function mistakeCards(mistakes, mine) {
  const cards = el("div", null, "mistakes"), nodes = mistakes.map(mistakeBlock);
  const cover = button("Test yourself: cover the corrections", "quiet", () => {
    const covered = cards.classList.toggle("covered");
    cover.textContent = covered ? "Show all corrections" : "Test yourself: cover the corrections";
    for (const node of nodes) {
      node.classList.remove("open");
      const peek = node.querySelector(".peek");
      if (covered && !peek) node.append(button("Show the correction", "quiet peek", () => node.classList.add("open")));
    }
  });
  cards.append(...nodes);
  return [cards, box("actions", mine ? linkButton("Practise saying these correctly", "#practice=phrases") : null, cover)];
}

// The interview again, as a conversation.
function conversationReplay(id, transcript) {
  const chat = el("ol", null, "chat");
  for (const a of transcript) {
    const asked = el("li", null, "asked"), said = el("li", null, "answered"), audio = el("audio");
    if (settings.cutout) { const face = el("span", null, "face"); face.style.backgroundImage = `url("${settings.cutout}")`; asked.append(face); }
    asked.append(el("p", a.question));
    audio.controls = true;
    audio.preload = "none";
    audio.src = `/api/sessions/${id}/audio/${a.seq}`;
    audio.onplay = () => { for (const other of chat.querySelectorAll("audio")) if (other !== audio) other.pause(); };
    said.append(el("p", a.answer || "No speech was recognised."), audio);
    chat.append(asked, said);
  }
  return chat;
}

function renderReport(id, r, mine, spoken) {
  const overall = r.overall == null ? "–" : r.overall.toFixed(1), bars = el("dl", null, "bands");
  for (const c of r.criteria) {
    const cell = el("div");
    cell.style.setProperty("--b", c.band ?? 0);
    cell.append(el("dt", c.name), el("dd", c.band ?? "Not graded"));
    bars.append(cell);
  }
  const top = band({ title: "Your speaking report", size: "result-band", say: r.overall == null ? "I have some feedback for you." : `You reached band ${overall}. Shall I tell you what I noticed?`,
    extra: [box("overall", el("b", overall), el("span", r.overall == null ? "An overall band needs all four criteria" : `Estimated overall band, from a ${r.mode === "short" ? "short practice" : "full"} test`)), bars] });

  const criteria = el("div", null, "criteria");
  for (const c of r.criteria.filter((c) => c.band != null)) {
    criteria.append(box("panel", box("criterion", el("h3", c.name), el("b", c.band)), el("p", c.evidence), el("p", `To reach the next band: ${c.next_band_advice}`, "step-up")));
  }
  const f = r.fluency;
  const speech = [
    `You spoke ${f.words} words, about ${f.words_per_minute} words per minute.`,
    `You paused for one second or longer ${plural(f.long_pauses, "time")}. The longest pause was ${f.longest_pause_seconds} seconds.`,
  ];
  if (r.pronunciation?.weak_sounds?.length) {
    speech.push(`Sounds to practise: ${r.pronunciation.weak_sounds.map((s) => `${s.sound}, in words like ${s.words.join(", ")}`).join("; ")}.`);
  }
  if (r.pronunciation?.weak_words?.length) {
    speech.push(`Words to practise saying: ${r.pronunciation.weak_words.slice(0, 12).map((w) => w.word).join(", ")}.`);
  }
  const actions = el("div", null, "actions");
  if (mine) actions.append(
    button("Take another test", "", newTest),
    button("Delete this test and its recordings", "quiet", async () => {
      if (!confirm("Delete this report and all its recordings? This cannot be undone.")) return;
      try { await api(`/sessions/${id}`, { method: "DELETE" }); } catch (error) { alert(error.message); return; }
      location.hash = "history";
    }));
  const parts = {
    Feedback: section("Your examiner’s feedback", spokenFeedback(id, r, spoken, top)),
    Bands: section("Why you got these bands", criteria),
    Mistakes: section("Mistakes to fix", ...(r.mistakes.length ? mistakeCards(r.mistakes, mine) : [el("p", "No clear mistakes were found.")])),
    Plan: section("What to do next", box("plan", box("panel", el("h3", "You did this well"), list(r.strengths)), box("panel", el("h3", "Your study plan"), list(r.study_plan)), box("panel", el("h3", "How you spoke"), list(speech)))),
    Interview: section("Your interview again", conversationReplay(id, r.transcript)),
  };
  const jump = el("nav", null, "jump");
  jump.setAttribute("aria-label", "Parts of this report");
  for (const [name, part] of Object.entries(parts)) jump.append(button(name, "quiet", () => part.scrollIntoView({ behavior: calm.matches ? "auto" : "smooth" })));
  const body = content(r.note ? el("p", r.note, "note") : null, ...Object.values(parts),
    el("p", "These bands are estimates from an AI examiner. They are not official IELTS results, and this service is not connected with IELTS.", "soft"), actions);
  $("report").replaceChildren(top, jump, body);
  window.scrollTo(0, 0);
}

async function openReport(id) {
  const page = $("report");
  const bar = el("progress"), stage = el("p", "Starting", "working");
  bar.setAttribute("aria-label", "Listening to your answers");
  const problem = (title, text, action) => page.replaceChildren(band({ title, text, extra: [box("actions", action)] }));
  let waiting = false;
  while (location.hash === `#report=${id}`) {
    let result;
    try {
      result = await api(`/sessions/${id}/report`);
    } catch (error) {
      problem("Report unavailable", error.message, button("Try again", "", () => openReport(id)));
      show("report");
      return;
    }
    if (location.hash !== `#report=${id}`) return;
    if (result.status === "done") { await change(() => { renderReport(id, result.report, result.mine, result.voice); show("report"); }); return; }
    if (result.status === "failed") {
      problem("Your test could not be graded", result.error, button("Grade again", "", async () => {
        try { await api(`/sessions/${id}/regrade`, { method: "POST" }); } catch (error) { alert(error.message); return; }
        openReport(id);
      }));
      show("report");
      return;
    }
    if (result.status === "active") {
      problem("This test was not finished", "Only finished tests are graded.", button("Take a new test", "", newTest));
      show("report");
      return;
    }
    if (!waiting) {
      waiting = true;
      page.replaceChildren(band({ title: "Reviewing your test", text: "This can take a few minutes. Keep this page open, or find the report later under My tests.", say: "Well done. Let me listen to your answers again.", size: "", extra: [stage, bar] }));
      show("report");
    }
    const p = result.progress;
    if (p?.of) {
      bar.max = p.of;
      bar.value = p.done;
      stage.textContent = `Listening to answer ${Math.min(p.done + 1, p.of)} of ${p.of}`;
    } else if (p?.stage === "grading") {
      bar.removeAttribute("value"); // how long the writing takes is not known
      stage.textContent = "Deciding your bands and writing your feedback";
    }
    await sleep(2000);
  }
}

/* Start */

const showLevel = (samples) => { $("meter").value = Math.min(1, loudness(samples) * 3); };

const SOUND_ADVICE = {
  short: "We heard very little speech. Please read the whole text aloud.",
  quiet: "We can hardly hear you. Move closer to the microphone, speak up, or choose another microphone in your browser’s settings.",
  loud: "Your voice is too loud for the microphone and sounds distorted. Move a little further away.",
  noisy: "There is a lot of background noise. Find a quieter place, or use a headset.",
  dropouts: "Your sound is cutting in and out, so your pronunciation could not be graded. Use a headset or sit closer, and turn off noise removal such as Voice Isolation. On a Mac, look under Mic Mode in the menu bar.",
};

$("sound-start").onclick = async () => {
  $("sound-start").disabled = true;
  $("sound-play").hidden = true;
  $("begin").hidden = true;
  $("sound-result").className = "";
  $("sound-result").textContent = "Listening. Please read the text aloud.";
  const chunks = [];
  await new Promise((resolve) => {
    let seconds = 0, spoken = 0, silent = 0;
    onSamples = (samples) => {
      chunks.push(samples);
      showLevel(samples);
      const length = samples.length / RATE;
      seconds += length;
      if (loudness(samples) > 0.01) { spoken += length; silent = 0; } else silent += length;
      if (seconds >= 15 || (spoken > 3 && silent > 2)) resolve();
    };
    setTimeout(resolve, 20000); // in case the microphone stops sending sound
  });
  onSamples = showLevel;
  const samples = new Float32Array(chunks.reduce((n, c) => n + c.length, 0));
  let at = 0;
  for (const chunk of chunks) { samples.set(chunk, at); at += chunk.length; }
  const { problem } = judgeSound(samples, RATE);
  $("sound-result").className = problem ? "note" : "good";
  $("sound-result").textContent = problem ? SOUND_ADVICE[problem] : "Your sound is clear. You are ready to start.";
  URL.revokeObjectURL($("sound-play").src);
  $("sound-play").src = URL.createObjectURL(encodeWav(chunks));
  $("sound-play").hidden = false;
  $("sound-start").textContent = "Check again";
  $("sound-start").classList.add("quiet");
  $("sound-start").disabled = false;
  // A poor microphone is a warning, but without speech there is nothing to grade.
  $("begin").hidden = problem === "quiet" || problem === "short";
  $("begin").textContent = problem ? "Start anyway" : "Start the test";
};

$("check").onclick = async () => {
  $("start-error").textContent = "";
  $("check").disabled = true;
  try {
    await openDevices();
    onSamples = showLevel;
    $("check").hidden = true;
    $("soundcheck").hidden = false;
  } catch (error) {
    $("check").disabled = false;
    $("start-error").textContent = error.name === "NotAllowedError"
      ? "Microphone access is blocked. Allow it in your browser’s address bar, then try again."
      : `Your microphone could not be started: ${error.message}`;
  }
};
$("begin").onclick = async () => {
  $("start-error").textContent = "";
  if (!$("consent").checked) {
    $("start-error").textContent = "Please agree to the recording before you start.";
    return;
  }
  $("begin").disabled = true;
  try {
    const mode = document.querySelector("input[name=mode]:checked").value;
    const session = await api("/sessions", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode, language: $("language").value, consent: true }),
    });
    sessionId = session.id;
    onSamples = () => {};
    await runExam(session.step);
  } catch (error) {
    inProgress = false;
    $("nav").hidden = false;
    show("start");
    $("begin").disabled = false;
    $("start-error").textContent = error.message;
  }
};
window.addEventListener("beforeunload", (event) => { if (inProgress) event.preventDefault(); });

/* Accounts */

let signingUp = true;
function showAuthForm() {
  $("auth-title").textContent = signingUp ? "Create your account" : "Log in";
  $("auth-submit").textContent = signingUp ? "Create account" : "Log in";
  $("auth-switch").textContent = signingUp ? "I already have an account" : "Create a new account";
  $("name-row").hidden = $("birth-row").hidden = !signingUp;
  $("auth-birth").required = signingUp;
  $("auth-password").autocomplete = signingUp ? "new-password" : "current-password";
  $("auth-error").textContent = "";
}
$("auth-switch").onclick = () => { signingUp = !signingUp; showAuthForm(); };
$("auth-form").onsubmit = async (event) => {
  event.preventDefault();
  $("auth-error").textContent = "";
  $("auth-submit").disabled = true;
  try {
    await sendJson(signingUp ? "/signup" : "/login", "POST", {
      email: $("auth-email").value, password: $("auth-password").value, ...(signingUp && { name: $("auth-name").value, birth_date: $("auth-birth").value }),
    });
    $("auth-password").value = "";
    await route();
  } catch (error) {
    $("auth-error").textContent = error.message;
  }
  $("auth-submit").disabled = false;
};
function sendJson(path, method, body) {
  return api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

$("link-make").onclick = async () => {
  try {
    $("link").value = `${location.origin}/parent.html#${(await api("/parent-link", { method: "POST" })).token}`;
    $("link-make").hidden = true;
    $("link-row").hidden = false;
  } catch (error) { alert(error.message); }
};
$("link-copy").onclick = async () => {
  $("link").select();
  await navigator.clipboard.writeText($("link").value).then(() => { $("link-copy").textContent = "Copied"; }, () => {});
};

/* Tests, school and account pages */

const SHORT_NAMES = { fluency_coherence: "Fluency", lexical_resource: "Vocabulary", grammatical_range_accuracy: "Grammar", pronunciation: "Pronunciation" };
const STATUS = { scoring: "Being graded", failed: "Not graded" };

function testTable(tests) {
  if (!tests.length) return el("p", "No tests yet.");
  const wrap = el("div", null, "table"), table = el("table"), head = el("tr");
  head.append(...["Date", "Type", "Overall", ...Object.values(SHORT_NAMES), ""].map((h) => el("th", h)));
  table.append(head);
  for (const t of tests) {
    const row = el("tr"), link = el("a", t.status === "done" ? "Open report" : STATUS[t.status]), last = el("td");
    link.href = `#report=${t.id}`;
    last.append(link);
    row.append(el("td", new Date(t.created * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })),
      el("td", t.mode === "full" ? "Full" : "Short"), el("td", t.overall == null ? "–" : t.overall.toFixed(1)),
      ...Object.keys(SHORT_NAMES).map((k) => el("td", t.bands[k] ?? "–")), last);
    table.append(row);
  }
  wrap.append(table);
  return wrap;
}

function testTicket(t) {
  const ticket = el("a", null, "ticket"), day = new Date(t.created * 1000), bars = el("dl", null, "mini");
  ticket.href = `#report=${t.id}`;
  for (const [key, name] of Object.entries(SHORT_NAMES)) {
    const cell = el("div");
    cell.style.setProperty("--b", t.bands[key] ?? 0);
    cell.append(el("dt", name), el("dd", t.bands[key] ?? "–"));
    bars.append(cell);
  }
  ticket.append(box("day", el("b", day.getDate()), el("span", day.toLocaleDateString("en-GB", { month: "short", year: "numeric" }))),
    box("what", el("h3", t.mode === "full" ? "Full test" : "Short practice"), el("span", t.status === "done" ? "Open report" : STATUS[t.status] || "Not finished", "open")),
    bars, el("b", t.overall == null ? "–" : t.overall.toFixed(1), "ticket-band"));
  return ticket;
}

async function historyPage() {
  const tests = await api("/sessions"), bands = tests.map((t) => t.overall).filter((b) => b != null), best = Math.max(...bands);
  return [band({ title: "My tests", text: tests.length ? `${plural(tests.length, "test")} so far. Open one to hear your answers and see what to fix.` : "Your reports will be kept here.",
    say: bands.length ? `Your best band so far is ${best.toFixed(1)}.` : "Take your first test, and we will look at it together.", extra: tests.length ? [] : [box("actions", linkButton("Take a mock test", "#test"))] }),
  content(box("tickets", ...tests.map(testTicket)))];
}

function permissionRow(student) {
  if (!student.under_18) return [];
  if (student.permission === "parent") return [el("p", "Under 18. A parent has agreed online.")];
  const path = `/school/students/${student.id}/permission`;
  if (student.permission === "school") {
    return [el("p", "Under 18. Your school has confirmed a signed parent form."),
      act("Undo this confirmation", "quiet", () => api(path, { method: "DELETE" }))];
  }
  return [el("p", "Under 18. This student cannot take a test until a parent agrees.", "note"),
    act("We have a signed parent form", "", async () => {
      if (confirm(`Confirm that your school holds a form signed by a parent or guardian of ${student.name}, allowing voice recording and AI grading?`)) await api(path, { method: "PUT" });
    })];
}

async function schoolPage() {
  const students = await api("/school/students");
  return [band({ title: me.school, text: "Students join with this code, on their Account page.", say: `${plural(students.length, "student")} in your school. ${plural(me.school_tests_left, "test")} left.`, extra: [el("p", me.join_code, "code")] }),
    content(...students.map((s) => box("panel student", el("h2", s.name), el("p", s.email, "soft"), ...permissionRow(s), testTable(s.tests))),
      students.length ? null : el("p", "No students have joined yet."))];
}

function act(label, className, action) {
  return button(label, className, async () => {
    try { await action(); } catch (error) { alert(error.message); return; }
    await route();
  });
}

async function accountPage() {
  const cards = [box("panel tests-left", el("h2", "Tests left"), el("b", me.tests_available), el("p", "Practice and games are always free."))];
  const nodes = { push: (node) => { node.className = "panel"; cards.push(node); } };
  if (me.role === "student" && me.school) {
    nodes.push(section("Your school", el("p", `You are a student at ${me.school}. Its teachers can see your graded tests and listen to your recordings.`),
      act("Leave this school", "quiet", () => api("/school", { method: "DELETE" }))));
  } else if (me.role === "student") {
    const label = el("label", "School code"), input = el("input"), row = el("div", null, "inline");
    input.id = "school-code";
    label.append(input);
    row.append(label, act("Join school", "", () => sendJson("/school", "PUT", { code: input.value })));
    nodes.push(section("Join your school", el("p", "If you join, teachers at the school can see all your graded tests and listen to your recordings."), row));
  }
  const actions = el("div", null, "actions");
  nodes.push(section("Your account", el("p", "Deleting your account also deletes every report and recording."), actions));
  actions.append(act("Log out", "", async () => { await api("/logout", { method: "POST" }); location.hash = ""; }),
    act("Delete my account", "quiet", async () => {
      if (!confirm("Delete your account, all your reports and all your recordings? This cannot be undone.")) return;
      await api("/me", { method: "DELETE" });
      location.hash = "";
    }));
  return [band({ title: me.name, text: me.email, say: me.tests_available ? "You still have tests to take with me." : "No tests left, but we can still practise." }), content(box("cards", ...cards))];
}

$("language").value = localStorage.getItem("language") || "en";
$("language").onchange = () => localStorage.setItem("language", $("language").value);
const feedbackLanguage = () => $("language").value;

const PAGES = { "": homePage, "#practice": practicePage, ...Object.fromEntries(Object.entries(PRACTICE).map(([k, page]) => [`#practice=${k}`, page])),
  "#history": historyPage, "#school": schoolPage, "#account": accountPage };

async function route() {
  if (inProgress) return;
  // The microphone and camera are only on while a page that needs them is open.
  closeDevices();
  $("soundcheck").hidden = true;
  try {
    me = await api("/me");
  } catch (error) {
    me = null;
    await configured;
    $("nav").hidden = true;
    showAuthForm();
    show("auth");
    buildFrontPage();
    return;
  }
  await configured;
  $("nav").hidden = false;
  for (const link of $("nav").querySelectorAll("a")) {
    if (location.hash.split("=")[0] === link.hash) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  }
  $("school-link").hidden = me.role !== "teacher";
  const report = location.hash.match(/^#report=([\w-]+)$/);
  if (report) return openReport(report[1]);
  const page = PAGES[location.hash];
  if (page) {
    const wanted = location.hash;
    let nodes;
    try { nodes = await page(); } catch (error) { nodes = [band({ title: "This page could not be opened", text: error.message })]; }
    if (location.hash !== wanted) return;
    await change(() => { $("page").replaceChildren(...nodes); window.scrollTo(0, 0); show("page"); });
    return;
  }
  $("tests-left").textContent = me.tests_available
    ? `Tests left: ${me.tests_available}`
    : "You have no tests left. If your school uses SpeakingMock, join it on your Account page.";
  $("permission").hidden = !me.needs_permission;
  $("link-make").hidden = false;
  $("link-row").hidden = true;
  $("link-copy").textContent = "Copy";
  const blocked = me.needs_permission || me.tests_available < 1;
  $("check").disabled = blocked;
  $("check").hidden = false;
  $("begin").hidden = true;
  $("begin").disabled = blocked;
  $("start-band").replaceChildren(band({ title: "Take a mock test", text: "Three parts, 11 to 14 minutes, just like the real interview. Then you get your bands and your mistakes.", say: "I am ready when you are." }));
  await change(() => { window.scrollTo(0, 0); show("start"); });
}
window.addEventListener("hashchange", () => { stopReading(); route(); });
const configured = api("/config").then((c) => {
  settings = c;
  $("pron-note").hidden = c.pronunciation;
  setUpIdle(c.idle_clip);
}).catch(() => {});
route();
if (!(window.SpeechRecognition || window.webkitSpeechRecognition)) {
  $("start-error").textContent = "Please use Google Chrome on a laptop. This browser does not support live speech recognition.";
}
