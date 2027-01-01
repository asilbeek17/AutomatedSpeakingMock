"use strict";
/* The home page, and practice between tests. Loaded before app.js, whose helpers it uses once the page is running. */

const KINDS = {
  part1: ["Quick question", "An easy question about your life. About 30 seconds."],
  part3: ["Opinion question", "A harder question about ideas, as in Part 3. About a minute."],
  part2: ["Topic card", "One minute to prepare, then speak for up to two minutes."],
};
const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
function linkButton(label, href, className = "") {
  const node = el("a", label, `button ${className}`);
  node.href = href;
  return node;
}
function box(className, ...children) {
  const node = el("div", null, className);
  node.append(...children.filter(Boolean));
  return node;
}

/* The examiner's photo or video. Empty when the server has neither. */
function examinerPicture() {
  if (!settings.idle_clip) return null;
  const photo = /\.(jpg|png)$/.test(settings.idle_clip), node = el(photo ? "img" : "video");
  node.src = settings.idle_clip;
  if (photo) node.alt = "Your examiner"; else node.autoplay = node.loop = node.muted = node.playsInline = true;
  return node;
}
/* Home */

const SVG = "http://www.w3.org/2000/svg";
function svg(tag, attributes, text) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text != null) node.textContent = text;
  return node;
}
const shortDate = (seconds) => new Date(seconds * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short" });

function bandChart(tests, goal) {
  const wrap = el("div", null, "chart"), tip = el("p", null, "tip");
  const values = [...tests.map((t) => t.overall), ...(goal ? [goal] : [])];
  const low = Math.max(0, Math.floor(Math.min(...values)) - 1), high = Math.min(9, Math.ceil(Math.max(...values)) + 1);
  tip.hidden = true;
  const draw = () => {
    const width = wrap.clientWidth, height = 210, left = 26, right = 22, top = 14, bottom = 28;
    if (!width) return;
    const x = (i) => tests.length === 1 ? (left + width - right) / 2 : left + 12 + (width - left - right - 12) * i / (tests.length - 1);
    const y = (band) => top + (height - top - bottom) * (high - band) / (high - low);
    const picture = svg("svg", { width, height, role: "img", "aria-label": `Overall band in ${plural(tests.length, "test")}: ${tests.map((t) => t.overall).join(", ")}` });
    for (let band = low; band <= high; band++) {
      picture.append(svg("line", { x1: left, x2: width, y1: y(band), y2: y(band), class: "grid" }), svg("text", { x: 0, y: y(band) + 5 }, band));
    }
    if (goal) picture.append(svg("line", { x1: left, x2: width, y1: y(goal), y2: y(goal), class: "goal" }), svg("text", { x: width, y: y(goal) - 7, "text-anchor": "end" }, `Target ${goal.toFixed(1)}`));
    picture.append(svg("polyline", { points: tests.map((t, i) => `${x(i)},${y(t.overall)}`).join(" "), class: "line" }));
    tests.forEach((t, i) => {
      const dot = svg("a", { href: `#report=${t.id}`, "aria-label": `${shortDate(t.created)}: band ${t.overall.toFixed(1)}. Open report` });
      dot.append(svg("circle", { cx: x(i), cy: y(t.overall), r: 20, class: "target" }), svg("circle", { cx: x(i), cy: y(t.overall), r: 6, class: "dot" }));
      const open = () => {
        tip.textContent = `${t.overall.toFixed(1)} · ${shortDate(t.created)} · ${t.mode === "full" ? "full test" : "short practice"}`;
        tip.hidden = false;
        tip.style.left = `${Math.min(Math.max(x(i), 90), width - 90)}px`;
        tip.style.top = `${y(t.overall) - 14}px`;
      };
      dot.onpointerenter = dot.onfocus = open;
      dot.onpointerleave = dot.onblur = () => { tip.hidden = true; };
      picture.append(dot);
    });
    const last = tests.length - 1;
    picture.append(svg("text", { x: x(0), y: height - 4, "text-anchor": last ? "start" : "middle" }, shortDate(tests[0].created)));
    if (last) picture.append(svg("text", { x: x(last) + 6, y: height - 4, "text-anchor": "end" }, shortDate(tests[last].created)));
    wrap.replaceChildren(picture, tip);
  };
  new ResizeObserver(draw).observe(wrap);
  return wrap;
}

function goalPicker() {
  const label = el("label", "Your target band", "goal-picker"), select = el("select");
  select.id = "goal";
  select.append(new Option("Not set", ""), ...Array.from({ length: 11 }, (_, i) => new Option((4 + i / 2).toFixed(1), 4 + i / 2)));
  select.value = me.goal ?? "";
  select.onchange = async () => {
    try { await sendJson("/me/goal", "PUT", { goal: select.value ? Number(select.value) : null }); } catch (error) { alert(error.message); }
    route();
  };
  label.append(select);
  return label;
}

function progressPanel(tests) {
  const panel = el("section", null, "progress"), graded = tests.filter((t) => t.overall != null).reverse().slice(-12);
  panel.append(box("panel-head", el("h2", "Your progress"), goalPicker()));
  if (!graded.length) {
    panel.append(el("p", tests.length ? "Your tests have no overall band yet, because one of the four criteria was not graded."
      : "Your bands will appear here after your first test. Choose a target now, so you can see how close you are."));
    return panel;
  }
  const now = graded.at(-1).overall, gap = me.goal ? me.goal - now : null;
  const summary = gap == null ? "Your latest overall band" : gap > 0 ? `${gap.toFixed(1)} below your target` : "You have reached your target";
  panel.append(box("latest", el("b", now.toFixed(1)), el("span", summary)), bandChart(graded, me.goal));
  const latest = tests.find((t) => t.overall != null), before = tests.filter((t) => t.overall != null)[1];
  const row = el("dl", null, "skills"), bands = Object.values(latest.bands), worst = Math.min(...bands);
  for (const [key, name] of Object.entries(SHORT_NAMES)) {
    const change = before ? latest.bands[key] - before.bands[key] : 0, cell = el("div");
    cell.append(el("dt", name), el("dd", latest.bands[key]));
    cell.append(el("small", change ? `${change > 0 ? "Up" : "Down"} ${Math.abs(change)}` : latest.bands[key] === worst && worst < Math.max(...bands) ? "Work on this" : before ? "No change" : ""));
    row.append(cell);
  }
  panel.append(row);
  return panel;
}

function streakPanel(activity) {
  const panel = el("section", null, "streak"), days = el("ol");
  for (const day of activity.week) {
    const name = new Date(`${day.date}T12:00`), item = el("li", name.toLocaleDateString("en-GB", { weekday: "short" }), day.done ? "done" : "");
    item.setAttribute("aria-label", `${name.toLocaleDateString("en-GB", { weekday: "long" })}: ${day.done ? "practised" : "no practice"}`);
    days.append(item);
  }
  panel.append(el("h2", activity.streak ? `${plural(activity.streak, "day")} in a row` : "Start a streak today"), days,
    el("p", activity.today ? "You have practised today." : activity.streak ? "One question today keeps it going." : "One question a day is enough."));
  return panel;
}

async function homePage() {
  const { tests, activity, phrases, question, best } = await api(`/home?offset=${-new Date().getTimezoneOffset()}`);
  const name = me.name.split(" ")[0];
  const line = tests.length ? "Take a full mock test, or warm up with the question he has for you." : "Start with his question to get used to speaking. It is free and does not use up a test.";
  const mend = el("section", null, "mend");
  mend.append(el("h2", phrases.due ? `${plural(phrases.due, "phrase")} to say better` : "Say it better"),
    el("p", phrases.due ? "These are mistakes from your own answers. Say each one correctly to learn it."
      : phrases.later ? `Nothing to repeat today. ${plural(phrases.later, "phrase")} will come back in the next days.`
        : "When you make a mistake in a test, it comes here so you can practise saying it correctly."));
  if (phrases.learned) mend.append(el("p", `${plural(phrases.learned, "phrase")} learned so far.`));
  if (phrases.due) mend.append(linkButton("Practise now", "#practice=phrases"));
  return [homeStudio(name, question, line), content(box("home-grid", progressPanel(tests), box("side", mend, streakPanel(activity))), el("h2", "Got two minutes? Play a speaking game", "title"), gameTiles(best))];
}

/* Recording for practice: only the microphone, and only while it is needed */

// Resolves to { audio, text, seconds }, or null if the student left the page.
async function capture({ max, silence, meter, time, stop, words = true, scene = null, tick = () => false }) {
  const here = location.hash;
  if (!stream) await openDevices(false);
  if (location.hash !== here) { closeDevices(); return null; }
  const transcript = settings.listens || !words ? { stop: async () => "" } : startTranscript();
  return new Promise((resolve) => {
    const chunks = [];
    let seconds = 0, spoken = 0, quiet = 0, noise = 0.01, pauses = 0, first = null, done = false;
    const end = async (left) => {
      if (done) return;
      done = true;
      window.removeEventListener("hashchange", leave);
      onSamples = () => {};
      meter.style.setProperty("--level", 0);
      scene?.style.setProperty("--v", 0);
      const text = await transcript.stop();
      resolve(left ? null : { audio: encodeWav(chunks), text, seconds, spoken, pauses, first });
    };
    const leave = () => end(true);
    window.addEventListener("hashchange", leave);
    stop.onclick = () => end(false);
    onSamples = (samples) => {
      chunks.push(samples);
      const length = samples.length / RATE, level = loudness(samples);
      seconds += length;
      noise = level < noise ? noise * 0.9 + level * 0.1 : Math.min(0.03, noise * 1.0005);
      if (level > Math.max(0.008, noise * 3)) {
        if (spoken > 0.4 && quiet >= 1) pauses++;
        first ??= seconds;
        spoken += length;
        quiet = 0;
      } else quiet += length;
      meter.style.setProperty("--level", Math.min(1, level * 8).toFixed(2));
      if (time) time.textContent = `${formatTime(seconds)} of ${formatTime(max)}`;
      scene?.style.setProperty("--v", Math.min(1, level * 6).toFixed(2));
      if (tick({ seconds, spoken, quiet }) || seconds >= max || (silence && spoken > 0.4 && quiet >= silence)) end(false);
    };
  });
}
function micProblem(error) {
  return error.name === "NotAllowedError" ? "Microphone access is blocked. Allow it in your browser’s address bar, then try again." : error.message;
}
function form(fields) {
  const data = new FormData();
  for (const [name, value] of Object.entries(fields)) value instanceof Blob ? data.append(name, value, "answer.wav") : data.append(name, value);
  return { method: "POST", body: data };
}
function listenButton(label, play) {
  const node = button(label, "quiet", async () => {
    node.disabled = true;
    const waiting = setTimeout(() => { node.textContent = "One moment"; }, 500);
    const started = () => { clearTimeout(waiting); node.textContent = label; };
    await play(started);
    started();
    node.disabled = false;
  });
  return node;
}
// Headphones and speakers sleep when nothing plays, and need a moment to wake up. Without this, the first short word ("Is",
// "What") is lost. A sound far too quiet to hear keeps them awake until a minute after the last time he spoke.
const WAKE_MS = 500;
let speakers, asleep = true, sleepTimer;
async function wakeSpeakers() {
  clearTimeout(sleepTimer);
  sleepTimer = setTimeout(() => { asleep = true; speakers.suspend(); }, 60000);
  if (!speakers) {
    speakers = new AudioContext();
    const hush = speakers.createBufferSource(), noise = speakers.createBuffer(1, speakers.sampleRate, speakers.sampleRate);
    noise.getChannelData(0).forEach((_, i, all) => { all[i] = (Math.random() - 0.5) * 0.0006; });
    hush.buffer = noise;
    hush.loop = true;
    hush.connect(speakers.destination);
    hush.start();
  }
  if (!asleep && speakers.state === "running") return;
  await Promise.race([speakers.resume(), sleep(1000)]); // a browser that does not allow sound yet never answers
  await sleep(WAKE_MS);
  asleep = false;
}

let playing = null;
function stopSound() { if (playing) { playing.stopped = true; playing.pause(); playing.src = ""; } }
// Plays once the speakers are awake, unless it was stopped while waiting.
async function playAwake(audio) {
  audio.preload = "auto";
  await wakeSpeakers();
  if (!audio.stopped) await audio.play();
}
function playSound(url, started = () => {}) {
  return new Promise((resolve) => {
    const audio = playing = new Audio(url);
    audio.onpause = () => { if (!audio.ended) resolve(true); }; // stopped by stopSound()
    audio.onplaying = started;
    audio.onended = () => resolve(true);
    audio.onerror = () => resolve(Boolean(audio.stopped));
    playAwake(audio).catch(() => resolve(Boolean(audio.stopped)));
    window.addEventListener("hashchange", () => { audio.stopped = true; audio.pause(); resolve(true); }, { once: true });
  });
}

// Asks for the next sound once this one is playing, so that it is ready in time but is not made first.
function playThenLoad(url, next, started) {
  return playSound(url, () => { started(); if (next) fetch(next).catch(() => {}); });
}
async function playAll(urls, started) {
  const here = location.hash;
  for (let i = 0; i < urls.length; i++) {
    if (!await playThenLoad(urls[i], urls[i + 1], started) || location.hash !== here) return location.hash !== here;
  }
  return urls.length > 0;
}

/* Choosing what to practise */

async function practicePage() {
  if (me.needs_permission) {
    return [band({ title: "Practice", text: "A parent needs to agree before we can listen to your voice.", say: "Ask at home first. I will wait for you.", extra: [box("actions", linkButton("See how to ask", "#test"))] })];
  }
  const [{ due, later, learned }, best] = await Promise.all([api("/practice/phrases"), api("/practice/scores")]);
  const mend = el("a", null, "choice strong"), stack = el("div", null, "stack");
  mend.href = "#practice=phrases";
  for (const phrase of due.slice(0, 3)) { const slip = el("p"); slip.append(el("del", phrase.quote)); stack.append(slip); }
  mend.append(box("", el("h3", "Say it better"), el("p", due.length ? `${plural(due.length, "phrase")} from your own mistakes to say correctly.`
    : later || learned ? "Nothing to repeat today. Well done." : "Your mistakes will appear here after a test or a question.")), stack);
  const choices = Object.entries(KINDS).map(([kind, [title, text]], i) => {
    const card = el("a", null, "choice");
    card.href = `#practice=${kind}`;
    card.append(el("span", ["Part 1", "Part 3", "Part 2"][i], "tag"), el("h3", title), el("p", text));
    return card;
  });
  choices.sort((a, b) => a.textContent.localeCompare(b.textContent));
  return [band({ title: "Practise as often as you like", text: "It never uses up your tests. Your recordings are checked and then deleted.", say: due.length ? "Shall we fix your mistakes, or play a game?" : "Pick a game. I will start." }),
    content(el("h2", "Play", "title"), gameTiles(best), el("h2", "Train for the exam", "title"), box("choices", mend, ...choices))];
}

/* One question */

let questionSeen = "";
async function questionPage(kind) {
  const chosen = chosenQuestion, question = chosen || await api(`/practice/question?kind=${kind}&previous=${questionSeen}`);
  chosenQuestion = null;
  questionSeen = question.id;
  const room = talkRoom(KINDS[kind][0]), { controls, message } = room, below = content();
  const ring = el("div", null, "mic"), time = el("span", null, "time"), stop = button("I’ve finished", "", null);
  room.title.textContent = question.text;
  if (question.card) room.extra.append(box("topic-card", el("p", "You should say:"), list(question.card.points), el("p", question.card.final)));
  const again = () => button("Another question", "quiet", route);
  const hear = () => room.ask(question);
  const ready = (label) => controls.replaceChildren(button(label, "", start), question.clip ? button("Hear it again", "quiet", hear) : "", again());
  const fail = (text) => { message.className = "verdict error"; message.textContent = text; ready("Try again"); };
  async function start() {
    stopReading();
    room.title.textContent = question.text;
    message.textContent = "";
    message.className = "verdict";
    controls.replaceChildren(ring, time, stop);
    time.textContent = "Starting";
    let answer;
    try { answer = await capture({ max: question.max_seconds, silence: kind === "part2" ? 0 : 4, meter: ring, time, stop, scene: room.picture }); } catch (error) { fail(micProblem(error)); return; }
    if (!answer) return;
    closeDevices();
    controls.replaceChildren(el("p", "Listening to your answer", "working"));
    try {
      const result = await api("/practice/answers", form({ question: question.id, audio: answer.audio, transcript: answer.text.slice(0, 10000) }));
      if (!room.node.isConnected) return;
      showAnswer(below, question, result, answer, ready);
    } catch (error) { fail(error.message); }
  }
  async function getReady() {
    stopReading();
    const notes = el("textarea"), here = location.hash;
    notes.placeholder = "Make notes here";
    notes.setAttribute("aria-label", "Your notes");
    room.extra.querySelector("textarea")?.remove();
    room.extra.append(notes);
    controls.replaceChildren(time, stop);
    stop.textContent = "I’m ready to speak";
    await new Promise((resolve) => {
      const ends = Date.now() + question.prep_seconds * 1000;
      const tick = setInterval(() => {
        time.textContent = `${formatTime((ends - Date.now()) / 1000)} to prepare`;
        if (Date.now() >= ends || location.hash !== here) finish();
      }, 200);
      const finish = () => { clearInterval(tick); resolve(); };
      stop.onclick = finish;
    });
    stop.textContent = "I’ve finished";
    if (location.hash === here && room.node.isConnected) start();
  }
  if (kind === "part2") controls.replaceChildren(button("Start preparing", "", getReady), again()); else ready("Answer now");
  // He asks at once. A question the student has already heard on the home page starts with the answer.
  if (chosen) whenShown(room.node, start);
  else if (question.clip && navigator.userActivation?.hasBeenActive) whenShown(room.node, hear);
  return [room.node, below];
}

function paceAdvice(r, kind) {
  const advice = [];
  const short = { part1: 20, part2: 130, part3: 45 }[kind];
  if (r.words < short) advice.push("Your answer was short. Add a reason or an example.");
  if (r.words_per_minute > 180) advice.push("You spoke very fast. Slow down a little so every word is clear.");
  else if (r.words_per_minute < 90 && r.words >= 15) advice.push("You spoke slowly. Practise the same answer again, and it will flow better.");
  if (r.long_pauses >= 3) advice.push("You stopped often. Say “Let me think” or “What I mean is” while you look for a word.");
  if (r.fillers_transcribed >= 4) advice.push("You said “um” or “uh” often. A short silence sounds better.");
  return advice.length ? advice : ["Good pace and length. Try a harder question next."];
}

function showAnswer(stage, question, r, answer, ready) {
  stage.querySelector(".result")?.remove();
  const result = el("section", null, "result"), facts = el("dl", null, "facts"), sound = el("audio");
  for (const [name, value] of [["Words", r.words], ["Words per minute", r.words_per_minute], ["Long pauses", r.long_pauses], ["“Um” and “uh”", r.fillers_transcribed]]) {
    const cell = el("div");
    cell.append(el("dt", name), el("dd", value));
    facts.append(cell);
  }
  sound.controls = true;
  sound.src = URL.createObjectURL(answer.audio);
  window.addEventListener("hashchange", () => URL.revokeObjectURL(sound.src), { once: true });
  const tips = el("div", null, "tips panel");
  async function loadTips() {
    tips.replaceChildren(el("p", "Writing tips on your answer. This can take up to a minute.", "working"));
    try {
      const t = await sendJson("/practice/tips", "POST", { question: question.id, answer: r.text.slice(0, 6000), language: feedbackLanguage() });
      const stronger = t.stronger_answer;
      tips.replaceChildren(el("h2", "Tips on your answer"), el("p", t.good), ...t.mistakes.map(mistakeBlock),
        el("h2", "A stronger version of your answer"), el("blockquote", stronger));
      tips.append(listenButton("Hear this version", async (started) => {
        if (!await playAll(t.voice, started)) { started(); await readAloud([tips.querySelector("blockquote")], "en"); }
      }));
      if (t.mistakes.length) tips.append(linkButton("Practise saying these correctly", "#practice=phrases", "quiet"));
    } catch (error) { tips.replaceChildren(el("p", error.message, "error"), button("Try again", "quiet", loadTips)); }
  }
  result.append(box("panel", el("h2", "How you spoke"), facts, list(paceAdvice(r, question.kind))), box("panel", el("h2", "What we heard"), el("p", r.text, "said"), sound), tips);
  stage.append(result);
  ready("Answer again");
  result.scrollIntoView({ behavior: calm.matches ? "auto" : "smooth", block: "start" });
  loadTips();
}
function mistakeBlock(m) {
  const block = el("div", null, "mistake"), before = el("p"), after = el("p");
  before.append("You said: ", el("del", m.quote));
  after.append("Better: ", el("ins", m.correction));
  block.append(before, after, el("p", m.explanation));
  return block;
}

/* Say it better */

async function phrasesPage() {
  const { due, later, learned } = await api("/practice/phrases");
  if (!due.length) {
    return [band({ title: "Say it better", text: later ? `Nothing to repeat today. ${plural(later, "phrase")} will come back in the next days, and ${learned} learned so far.`
      : "No phrases yet. Your mistakes from tests and practice questions come here, so you can say them correctly.", say: later ? "Well done. Come back tomorrow." : "Answer a question first.",
    extra: [box("actions", linkButton("Answer one question", "#practice=part1"))] })];
  }
  const round = due.slice(0, 10), total = round.length, room = talkRoom("Say it better"), { controls, message } = room;
  let right = 0, done = 0;
  const bar = el("progress");
  bar.max = total;
  bar.setAttribute("aria-label", "Phrases finished");
  const turn = (auto) => {
    const phrase = round[0];
    message.textContent = "";
    message.className = "verdict";
    bar.value = done;
    if (!phrase) {
      closeDevices();
      room.title.textContent = right === total ? "All correct" : "Round finished";
      room.extra.replaceChildren(el("p", `You said ${right} of ${plural(total, "phrase")} correctly the first time. They will come back in a few days, so you don’t forget them.`));
      controls.replaceChildren(...(due.length > total ? [button("Next round", "", route)] : []), linkButton("Back to practice", "#practice", due.length > total ? "quiet" : ""));
      return;
    }
    const before = el("p", null, "before");
    before.append("You said: ", el("del", phrase.quote));
    room.title.textContent = phrase.better;
    room.extra.replaceChildren(before, el("p", phrase.why), bar);
    const next = () => { round.shift(); done++; turn(true); };
    const hear = async () => {
      stopReading();
      if (!await playInStudio(room.picture, `/api/practice/phrases/${phrase.id}/voice`)) { if (room.node.isConnected && round[0] === phrase) await speakSentence(phrase.better); }
    };
    const idle = (label) => controls.replaceChildren(button(label, "", say), button("Hear it", "quiet", hear), button("Skip this phrase", "quiet", async () => {
      stopReading();
      try { await api(`/practice/phrases/${phrase.id}/skip`, { method: "POST" }); } catch (error) { message.textContent = error.message; return; }
      next();
    }));
    async function say() {
      stopReading();
      message.textContent = "";
      message.className = "verdict";
      const ring = el("div", null, "mic"), stop = button("I’ve finished", "", null);
      controls.replaceChildren(ring, el("span", "Say the phrase", "time"), stop);
      try {
        const answer = await capture({ max: 15, silence: 1.2, meter: ring, stop, scene: room.picture });
        if (!answer) return;
        controls.replaceChildren(el("p", "Checking", "working"));
        const r = await api(`/practice/phrases/${phrase.id}`, form({ audio: answer.audio, transcript: answer.text.slice(0, 1000) }));
        room.title.replaceChildren(...r.words.flatMap((w) => [el("span", w.word, w.heard ? "heard" : "missed"), " "]));
        message.classList.add(r.ok ? "good" : "error");
        if (r.ok) {
          if (!phrase.missed) right++;
          message.textContent = r.learned ? "Correct. You have learned this phrase." : `Correct. It will come back in ${plural(r.days, "day")}.`;
          const go = button("Next", "", next);
          controls.replaceChildren(go);
          go.focus();
        } else {
          phrase.missed = true;
          message.textContent = r.said ? `We heard: “${r.said.replace(/[.!?]+$/, "")}”. Try again and say the underlined words clearly.` : "We did not hear you. Try again, a little louder.";
          idle("Try again");
        }
      } catch (error) { message.classList.add("error"); message.textContent = micProblem(error); idle("Try again"); }
    }
    idle("Say it now");
    if (auto) whenShown(room.node, hear);
  };
  turn(navigator.userActivation?.hasBeenActive);
  return [room.node];
}

const PRACTICE = { part1: () => questionPage("part1"), part2: () => questionPage("part2"), part3: () => questionPage("part3"), phrases: phrasesPage };
