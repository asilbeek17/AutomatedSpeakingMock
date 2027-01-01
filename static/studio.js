"use strict";
/* The studio scene on the front page and the home page: the examiner asks a real question, and the sound moves the scene. */

const calm = matchMedia("(prefers-reduced-motion: reduce)");

// Moves the logo behind him with a sound. Returns a function that stops it.
function moveWith(scene, level) {
  let running = true, shown = 0;
  const step = () => {
    if (!running) { scene.style.setProperty("--v", 0); return; }
    shown += (level() - shown) * 0.25;
    scene.style.setProperty("--v", shown.toFixed(3));
    requestAnimationFrame(step);
  };
  if (!calm.matches) step();
  return () => { running = false; };
}

async function playInStudio(scene, url, started = () => {}) {
  await wakeSpeakers();
  if (!scene.isConnected) return true;
  return new Promise((resolve) => {
    const audio = playing = new Audio(url), meter = speakers.createAnalyser(), data = new Uint8Array(512);
    speakers.createMediaElementSource(audio).connect(meter).connect(speakers.destination);
    meter.fftSize = 1024;
    const still = moveWith(scene, () => {
      meter.getByteTimeDomainData(data);
      let sum = 0;
      for (const d of data) sum += ((d - 128) / 128) ** 2;
      return Math.min(1, Math.sqrt(sum / data.length) * 5);
    });
    const end = (ok) => { still(); resolve(ok); };
    audio.onplaying = () => started(audio);
    audio.onended = audio.onpause = () => end(true);
    audio.onerror = () => end(Boolean(audio.stopped));
    playAwake(audio).catch(() => end(Boolean(audio.stopped)));
  });
}

// The words appear as they are said. `starts` holds the measured time of each word in the recording. Without it, or when the
// browser's own voice speaks, the words are spread over the time the sentence should take.
const SPEECH_RATE = 14; // letters a second
function captions(node, text, audio, starts) {
  const words = text.split(" ").map((word) => el("span", word, "word"));
  node.replaceChildren(...words.flatMap((word) => [word, " "]));
  if (!audio || starts?.length !== words.length) {
    const seconds = audio?.duration || text.length / SPEECH_RATE;
    let at = 0;
    for (const word of words) { word.style.animationDelay = `${(at / text.length) * seconds}s`; at += word.textContent.length + 1; }
    return;
  }
  for (const word of words) word.classList.add("unsaid");
  let next = 0;
  const follow = () => {
    // The speakers are a little behind the player, most of all with wireless headphones.
    const heard = audio.currentTime - (speakers.outputLatency || 0), over = audio.ended || audio.paused;
    while (next < words.length && (over || heard >= starts[next] - (next ? 0.06 : 0))) words[next++].classList.remove("unsaid");
    if (next < words.length && node.isConnected) requestAnimationFrame(follow);
  };
  follow();
}

const MICROPHONE = '<svg viewBox="0 0 60 130" aria-hidden="true"><path d="M30 78v40M12 122h36" stroke="#08264a" stroke-width="6" stroke-linecap="round"/><path d="M10 44a20 20 0 0 0 40 0" fill="none" stroke="#08264a" stroke-width="5" stroke-linecap="round"/><rect x="17" y="6" width="26" height="54" rx="13" fill="#08264a"/><path d="M23 22h14M23 30h14M23 38h14" stroke="#8dbdec" stroke-width="2.5" stroke-linecap="round"/><circle class="lamp" cx="30" cy="70" r="5"/></svg>';
// The same shapes as in logo.svg, in pieces that can move.
const LOGO = '<svg class="mark" viewBox="68 156 344 327" aria-hidden="true"><path d="M68 156H208C320 156 376 181 402.500 248.500C300 289 180 328 68 350Z"/><path d="M407.500 266C415 300 412 322 411 340C406 430 350 483 205 483H68C175 394 290 320 407.500 266Z"/></svg>'
  + '<svg class="bird" viewBox="424 153 150 104" aria-hidden="true"><path fill-rule="evenodd" d="M567.2 173.5C566.7 172.4 565.9 171.5 565.0 170.8C564.4 170.2 563.6 169.7 562.8 169.5C560.5 168.9 558.1 168.4 555.8 168.5C553.6 168.6 551.5 169.1 549.5 170.0C545.4 171.8 541.8 174.6 537.8 176.5C536.4 177.1 534.9 177.4 533.5 177.5C532.3 177.6 530.9 177.6 529.8 177.2C527.2 176.4 524.7 175.5 522.5 174.0C516.1 169.8 510.3 164.7 504.0 160.2C502.8 159.4 501.4 158.7 500.0 158.2C498.2 157.6 496.4 157.2 494.5 157.0C492.1 156.8 489.7 156.8 487.2 157.0C483.1 157.4 479.0 157.9 475.0 159.0C462.7 162.3 438.5 170.0 438.5 170.0C438.5 170.0 438.2 170.8 438.2 170.8C438.2 170.8 457.2 174.7 466.5 177.5C471.8 179.1 477.0 181.2 481.8 184.0C485.2 186.1 488.2 188.9 490.8 192.0C492.2 193.7 492.9 195.9 493.5 198.0C493.9 199.5 494.0 201.2 493.8 202.8C493.5 204.4 492.2 207.5 492.2 207.5C492.2 207.5 492.4 202.6 492.0 200.2C491.8 198.7 491.3 197.1 490.5 195.8C489.4 193.9 487.9 192.2 486.2 190.8C484.9 189.5 483.4 188.4 481.8 187.8C479.4 186.9 476.8 186.5 474.2 186.2C471.0 185.9 467.7 185.9 464.5 186.0C460.0 186.1 451.0 187.0 451.0 187.0C451.0 187.0 461.6 190.1 466.8 192.0C471.1 193.6 475.5 195.4 479.5 197.8C482.4 199.4 484.8 201.8 487.2 204.0C488.4 205.0 490.2 207.5 490.2 207.5C490.2 207.5 492.0 207.5 492.0 207.5C492.0 207.5 492.3 208.2 492.2 208.5C491.9 209.7 491.5 211.0 490.8 212.0C489.4 214.0 487.7 215.8 486.0 217.5C484.5 219.0 483.0 220.3 481.2 221.5C477.5 224.0 473.7 226.4 469.8 228.5C469.4 228.7 468.5 228.2 468.5 228.2C468.5 228.2 469.2 225.8 469.2 225.8C469.2 225.8 466.4 225.4 465.0 225.8C453.5 228.7 430.8 235.8 430.8 235.8C430.8 235.8 443.9 234.4 450.5 234.0C452.9 233.8 455.3 233.8 457.8 234.0C458.2 234.0 459.0 234.8 459.0 234.8C459.0 234.8 456.6 236.9 455.2 237.8C446.7 243.0 429.2 253.0 429.2 253.0C429.2 253.0 434.0 251.5 436.2 250.5C447.3 245.5 458.0 239.9 469.0 235.0C472.7 233.3 476.6 231.9 480.5 230.8C484.3 229.6 488.1 228.8 492.0 228.2C501.7 226.8 511.6 226.3 521.2 224.8C524.0 224.3 526.6 223.3 529.2 222.2C531.3 221.4 533.4 220.5 535.2 219.2C539.2 216.4 543.1 213.5 546.5 210.0C552.4 203.8 557.2 196.6 563.0 190.2C563.6 189.6 564.4 189.4 565.2 189.2C567.1 189.0 571.0 189.0 571.0 189.0C571.0 189.0 570.4 183.3 569.8 180.5C569.2 178.1 568.3 175.7 567.2 173.5ZM562.300 179a1.700 1.700 0 1 0 3.400 0a1.700 1.700 0 1 0 -3.400 0Z"/></svg>';
function scene() {
  const node = el("div", null, "scene"), desk = el("div", null, "desk");
  node.innerHTML = LOGO; // fixed text, never from a person
  const cut = el("img", null, "person");
  cut.alt = "Your examiner, smiling";
  if (settings.cutout) { cut.src = settings.cutout; node.append(cut); }
  else { const picture = examinerPicture(); if (picture) { picture.className = "framed"; node.append(picture); } }
  const microphone = el("div", null, "microphone");
  microphone.innerHTML = MICROPHONE; // fixed text, never from a person
  node.append(desk, microphone);
  new ResizeObserver(() => node.style.setProperty("--u", `${node.clientHeight / 100}px`)).observe(node);
  return node;
}

// The top of every page: the page's words on the left, and the examiner on the right with something to say.
function band({ title, text, say, extra = [], size = "small" }) {
  const node = el("section", null, `stage-band ${size}`), words = el("div", null, "stage-words"), picture = scene();
  words.append(el("h1", title), ...(text ? [el("p", text)] : []), ...extra);
  if (say) { const bubble = el("div", null, "bubble"); bubble.append(el("p", say, "says")); picture.append(bubble); }
  node.append(words, picture);
  node.picture = picture;
  return node;
}
const content = (...children) => box("content", ...children);

// Runs something once a page is on the screen, and never if the student has already left it.
function whenShown(node, run) {
  const here = location.hash;
  const look = () => { if (location.hash !== here) return; if (node.isConnected && node.offsetParent !== null) run(); else requestAnimationFrame(look); };
  requestAnimationFrame(look);
}

// The room for questions and games: he speaks, and his words appear in large letters as he says them.
function talkRoom(label) {
  const node = el("section", null, "stage-band talk"), words = el("div", null, "stage-words"), picture = scene();
  const title = el("h1"), extra = el("div", null, "extra"), controls = el("div", null, "controls"), message = el("p", null, "verdict");
  message.setAttribute("role", "status");
  words.append(el("p", label, "kind"), title, extra, controls, message);
  node.append(words, picture);
  async function ask({ text, clip: url, starts }) {
    stopReading();
    let shown = false;
    const show = (audio) => { if (!shown) { shown = true; captions(title, text, audio, starts); } };
    title.replaceChildren(el("span", text, "waiting"));
    if (url && await playInStudio(picture, url, show)) { if (!shown) title.textContent = text; return; }
    show();
    if (node.isConnected) await speakSentence(text);
  }
  return { node, title, extra, controls, message, picture, ask };
}

/* The bubble where the examiner asks and the visitor answers. `after` builds what follows an answer. */
function conversation(stage, questions, { answer, intro }) {
  const bubble = el("div", null, "bubble conversation"), text = el("p", intro, "says"), row = el("div", null, "bubble-actions"), note = el("p", null, "small");
  let at = 0, busy = false;
  text.setAttribute("aria-live", "polite");
  bubble.append(text, row, note);
  const question = () => questions[at % questions.length];
  async function ask() {
    if (busy) return;
    busy = true;
    const q = question();
    note.textContent = "";
    row.replaceChildren(el("span", "He is asking", "asking"));
    let shown = false;
    const show = (audio) => { if (!shown) { shown = true; captions(text, q.text, audio, q.starts); } };
    if (!q.clip || !await playInStudio(stage, q.clip, show)) { show(); await speakSentence(q.text); }
    busy = false;
    offer();
  }
  function offer() {
    row.replaceChildren(...answer(question(), { text, row, note, offer }),
      questions.length > 1 ? button("Next question", "quiet", () => { at++; ask(); }) : button("Hear it again", "quiet", ask));
  }
  bubble.ask = ask;
  row.append(button("Hear his question", "", ask));
  return bubble;
}

/* Visitors can answer before they have an account. The sound is only measured here, and never leaves the page. */
function tryIt(stage) {
  return (q, { text, row, note, offer }) => [button("Answer out loud", "", async () => {
    const wave = el("div", null, "livewave"), stop = button("I’ve finished", "", null), bars = Array.from({ length: 28 }, () => el("i"));
    wave.append(...bars);
    row.replaceChildren(wave, stop);
    note.textContent = "Only measured on this page. Nothing is recorded or sent.";
    let result;
    const meter = { style: { setProperty: (_, level) => {
      bars.push(bars.shift());
      bars.at(-1).style.height = `${8 + level * 92}%`;
      wave.append(bars.at(-1));
      stage.style.setProperty("--v", level);
    } } };
    try { result = await capture({ max: 40, silence: 2.5, meter, stop, words: false }); } catch (error) { note.textContent = micProblem(error); offer(); return; }
    if (!result) return;
    closeDevices();
    stage.style.setProperty("--v", 0);
    const said = Math.round(result.spoken);
    note.textContent = "";
    if (said < 2) {
      text.textContent = "I could not hear you. Shall we try again?";
      offer();
      return;
    }
    text.textContent = `You spoke for ${plural(said, "second")}${result.pauses ? ` and stopped ${plural(result.pauses, "time")} to think` : " without a long pause"}. ${said < 8 ? "In the exam, add a reason or an example." : "That is a good length for Part 1."}`;
    row.replaceChildren(button("See what to correct", "", () => openForm(true)), button("Another question", "quiet", () => offer()));
    note.textContent = "With a free account, you also get your words, your mistakes and a stronger answer.";
  })];
}

/* The front page */

// A whole test as a sound wave: the examiner's short questions in yellow, the student's answers in white.
function testWave() {
  const wave = el("div", null, "testwave");
  const turns = { 1: Array(12).fill([1, 3]).flat(), 2: [3, 26, 1, 2], 3: Array(6).fill([2, 5]).flat() };
  let seed = 7;
  const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (const [part, lengths] of Object.entries(turns)) {
    const group = el("div", null, "wavepart");
    lengths.forEach((length, turn) => {
      for (let i = 0; i < length; i++) {
        const bar = el("i", null, turn % 2 ? "you" : "him");
        bar.style.height = `${Math.round(18 + 78 * random() * Math.sin(Math.PI * (i + 0.7) / (length + 0.4)))}%`;
        group.append(bar);
      }
    });
    group.style.flexGrow = lengths.reduce((a, b) => a + b);
    wave.append(group);
  }
  wave.setAttribute("role", "img");
  wave.setAttribute("aria-label", "A test as a sound wave: short turns in Part 1, one long answer in Part 2, longer turns in Part 3");
  return wave;
}

function openForm(newAccount) {
  signingUp = newAccount;
  showAuthForm();
  $("join").scrollIntoView({ behavior: calm.matches ? "auto" : "smooth" });
  setTimeout(() => $(newAccount ? "auth-name" : "auth-email").focus({ preventScroll: true }), calm.matches ? 0 : 600);
}

async function buildFrontPage() {
  const place = $("studio");
  if (place.childElementCount) return;
  const picture = scene();
  place.append(picture);
  $("test-wave").append(testWave());
  $("front-games").append(gameTiles({}, () => openForm(true)));
  $("log-in").onclick = () => openForm(false);
  for (const start of document.querySelectorAll(".start-free")) start.onclick = () => openForm(true);
  const questions = await api("/welcome").catch(() => []);
  if (questions.length) picture.append(conversation(picture, questions, { answer: tryIt(picture), intro: "Hello. Shall we try one question together?" }));
}

/* The top of the home page, with a question waiting */
let chosenQuestion = null; // the one the student decided to answer, which the question page then starts with
function homeStudio(name, question, line) {
  const node = band({ title: `Ready to speak, ${name}?`, text: line, size: "", extra: [box("actions", linkButton("Take a mock test", "#test"), linkButton("Practise", "#practice", "quiet"))] }), picture = node.picture;
  if (question) {
    picture.append(conversation(picture, [question], { intro: "I have a question for you. Are you ready?", answer: (q) => [button("Answer it", "", () => { chosenQuestion = q; location.hash = "practice=part1"; })] }));
  }
  return node;
}
