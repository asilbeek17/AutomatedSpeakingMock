"use strict";
/* Speaking games. The examiner speaks first, and the student answers out loud. */

const GAMES = {
  rapid: ["Rapid fire", "Six questions, one after another. Start fast and keep going.", "points"],
  talk: ["Don’t stop", "One topic, three lives. Every long silence costs you one.", "seconds"],
  echo: ["Echo", "He says a useful sentence. You say it back from memory.", ""],
};

// A small moving picture for each game.
function gameArt(game) {
  const art = el("div", null, `art art-${game}`);
  art.setAttribute("aria-hidden", "true");
  const count = { rapid: 6, talk: 24, echo: 18 }[game];
  for (let i = 0; i < count; i++) {
    const bar = el("i");
    bar.style.setProperty("--i", i);
    bar.style.setProperty("--h", (0.3 + 0.7 * Math.abs(Math.sin(i * 1.7) * Math.cos(i * 0.6))).toFixed(2));
    art.append(bar);
  }
  return art;
}
function gameTiles(best = {}, open) {
  const row = el("div", null, "games");
  for (const [game, [title, text, unit]] of Object.entries(GAMES)) {
    const tile = el(open ? "button" : "a", null, `game game-${game}`);
    if (open) { tile.type = "button"; tile.onclick = open; } else tile.href = `#practice=${game}`;
    tile.append(gameArt(game), el("h3", title), el("p", text));
    if (best[game]) tile.append(el("p", `Your best: ${best[game]} ${unit}`, "best"));
    row.append(tile);
  }
  return row;
}

async function saveScore(game, score) {
  try { return await sendJson("/practice/scores", "POST", { game, score }); } catch { return { score, before: null, record: false, lost: true }; }
}
function scoreLine(r, unit) {
  if (r.lost) return "This score could not be saved.";
  if (r.record) return r.before ? `A new record. Your best was ${r.before} ${unit}.` : "Your first score. Now try to beat it.";
  return `Your best is ${r.before} ${unit}.`;
}
function gameOver(room, title, score, unit, line, ...details) {
  room.title.textContent = title;
  room.extra.replaceChildren(box("game-score", el("b", score), el("span", unit)), el("p", line), ...details);
  room.controls.replaceChildren(button("Play again", "", route), linkButton("All practice", "#practice", "quiet"));
}

/* Rapid fire: up to 15 points for a quick start and 45 for 15 seconds of speech, for each question */

const ANSWER_SECONDS = 15;
const points = (answer) => Math.round(Math.max(0, 15 - Math.max(0, (answer.first ?? 99) - 0.5) * 5) + Math.min(ANSWER_SECONDS, answer.spoken) * 3);

async function rapidPage() {
  const questions = await api("/practice/rapid"), room = talkRoom("Rapid fire"), steps = el("ol", null, "rounds");
  for (let i = 0; i < questions.length; i++) steps.append(el("li"));
  steps.setAttribute("aria-hidden", "true");
  room.title.textContent = "Six questions. No time to think.";
  room.extra.append(el("p", "Answer as soon as he stops talking, and speak for about 15 seconds. This game counts speed and length. It does not check grammar."));
  room.controls.append(button("Start", "", play), linkButton("All practice", "#practice", "quiet"));
  async function play() {
    room.message.textContent = "";
    room.controls.replaceChildren();
    try { if (!stream) await openDevices(false); } catch (error) { room.message.textContent = micProblem(error); room.controls.append(button("Try again", "", play)); return; }
    const scores = [];
    room.extra.replaceChildren(steps);
    for (const [i, question] of questions.entries()) {
      steps.children[i].className = "now";
      room.controls.replaceChildren(el("span", "He is asking", "asking"));
      await room.ask(question);
      if (!room.node.isConnected) { return; }
      const time = el("span", null, "count"), meter = el("div", null, "mic"), stop = button("Next", "quiet");
      room.controls.replaceChildren(meter, time, stop);
      let answer;
      try {
        answer = await capture({ max: ANSWER_SECONDS + 4, meter, stop, words: false, scene: room.picture,
          tick: ({ seconds, spoken, quiet }) => {
            time.textContent = spoken > 0.4 ? `${Math.min(ANSWER_SECONDS, Math.round(spoken))} of ${ANSWER_SECONDS} seconds` : "Speak now";
            return spoken >= ANSWER_SECONDS || (spoken > 0.4 && quiet > 2) || (spoken <= 0.4 && seconds > 6);
          } });
      } catch (error) { room.message.textContent = micProblem(error); room.controls.replaceChildren(button("Start again", "", route)); return; }
      if (!answer) return;
      scores.push(points(answer));
      steps.children[i].className = "done";
      steps.children[i].style.setProperty("--p", scores[i] / 60);
      steps.children[i].textContent = scores[i];
    }
    closeDevices();
    const total = scores.reduce((a, b) => a + b, 0), result = await saveScore("rapid", total), weak = scores.indexOf(Math.min(...scores));
    if (!room.node.isConnected) return;
    gameOver(room, result.record && result.before ? "New record" : total > 240 ? "That was quick" : total > 100 ? "Good warm-up" : "Say a little more next time", total, "of 360 points", scoreLine(result, "points"), steps,
      el("p", `Your lowest score was for question ${weak + 1}: “${questions[weak].text}”`));
  }
  return [room.node];
}

/* Don't stop: every silence of two seconds costs a life */

const LIVES = 3, HELP = ["because …", "for example …", "another thing is …", "what I mean is …", "on the other hand …", "the last time I …", "compared with …"];
async function talkPage() {
  const question = await api("/practice/question?kind=part3"), room = talkRoom("Don’t stop"), lives = el("div", null, "lives"), help = el("p", null, "lifeline");
  for (let i = 0; i < LIVES; i++) lives.append(el("i"));
  lives.setAttribute("role", "img");
  help.setAttribute("aria-live", "polite");
  room.title.textContent = "How long can you keep talking?";
  room.extra.append(el("p", "He gives you a topic. Keep talking about it for up to three minutes. Two seconds of silence costs one life, and you have three. Grammar is not checked."));
  room.controls.append(button("Give me a topic", "", play), linkButton("All practice", "#practice", "quiet"));
  async function play() {
    room.message.textContent = "";
    room.controls.replaceChildren(el("span", "He is asking", "asking"));
    try { if (!stream) await openDevices(false); } catch (error) { room.message.textContent = micProblem(error); room.controls.replaceChildren(button("Try again", "", play)); return; }
    room.extra.replaceChildren();
    await room.ask(question);
    if (!room.node.isConnected) return;
    const clock = el("b", "0"), meter = el("div", null, "mic"), stop = button("Stop here", "quiet");
    let left = LIVES, counted = 0, helped = false, at = Math.floor(Math.random() * HELP.length);
    const showLives = () => {
      [...lives.children].forEach((life, i) => { life.className = i < left ? "" : "lost"; });
      lives.setAttribute("aria-label", `${left} lives left`);
    };
    showLives();
    room.extra.replaceChildren(box("game-score", clock, el("span", "seconds")), lives, help);
    room.controls.replaceChildren(meter, stop);
    let answer;
    try {
      answer = await capture({ max: 200, meter, stop, words: false, scene: room.picture, tick: ({ seconds, spoken, quiet }) => {
        clock.textContent = Math.floor(spoken);
        if (spoken <= 0.4) { help.textContent = "Speak now"; return seconds > 8; }
        if (quiet < 0.5) { counted = 0; helped = false; help.textContent = ""; }
        if (quiet > 0.9 && !helped) { helped = true; help.textContent = `Try: ${HELP[at++ % HELP.length]}`; }
        if (quiet > 2 * (counted + 1)) { counted++; left--; helped = false; showLives(); } // one silence can cost every life
        return left === 0 || spoken >= 180;
      } });
    } catch (error) { room.message.textContent = micProblem(error); room.controls.replaceChildren(button("Start again", "", route)); return; }
    if (!answer) return;
    closeDevices();
    const seconds = Math.min(180, Math.round(answer.spoken)), result = await saveScore("talk", seconds);
    if (!room.node.isConnected) return;
    gameOver(room, seconds >= 180 ? "Three full minutes" : result.record && result.before ? "New record" : "Time", seconds, seconds === 1 ? "second of speech" : "seconds of speech", scoreLine(result, "seconds"),
      el("p", seconds >= 90 ? "That is long enough for Part 2 of the real exam." : "Part 2 of the exam needs one to two minutes. Add reasons, examples and a short story."));
  }
  return [room.node];
}

/* Echo: listen, remember, repeat */

let echoSeen = "", echoStreak = 0;
async function echoPage() {
  const room = talkRoom("Echo");
  async function turn() {
    const sentence = await api(`/practice/echo?previous=${echoSeen}`), count = sentence.text.split(" ").length;
    echoSeen = sentence.id;
    const masked = () => {
      room.title.replaceChildren(...sentence.text.split(" ").flatMap((word) => { const bar = el("span", word, "masked"); return [bar, " "]; }));
      room.title.setAttribute("aria-label", `A sentence of ${count} words, hidden until you have said it`);
    };
    const reveal = () => { room.title.removeAttribute("aria-label"); room.title.textContent = sentence.text; };
    let open = false;
    masked();
    room.message.textContent = "";
    room.message.className = "verdict";
    room.extra.replaceChildren(el("p", echoStreak ? `${plural(echoStreak, "sentence")} in a row` : "Listen first. Then say the whole sentence from memory."));
    const hear = async () => {
      stopReading();
      room.controls.replaceChildren(el("span", "Listen", "asking"));
      if (!sentence.clip || !await playInStudio(room.picture, sentence.clip)) await speakSentence(sentence.text);
      if (room.node.isConnected) idle();
    };
    const idle = (label = "Say it") => room.controls.replaceChildren(button(label, "", say), button("Hear it again", "quiet", hear),
      open ? button("Another sentence", "quiet", next) : button("Show the words", "quiet", () => { open = true; reveal(); idle(label); }));
    async function say() {
      stopReading();
      room.message.textContent = "";
      room.message.className = "verdict";
      const meter = el("div", null, "mic"), stop = button("I’ve finished");
      room.controls.replaceChildren(meter, el("span", "Say the sentence", "time"), stop);
      try {
        const answer = await capture({ max: 15, silence: 1.3, meter, stop, scene: room.picture });
        if (!answer) return;
        room.controls.replaceChildren(el("p", "Checking", "working"));
        const { words, said } = await api(`/practice/echo/${sentence.id}`, form({ audio: answer.audio, transcript: answer.text.slice(0, 1000) }));
        if (!room.node.isConnected) return;
        if (!said) { room.message.textContent = "We did not hear you. Try again, a little louder."; idle("Try again"); return; }
        const right = words.filter((w) => w.heard).length, all = right === words.length, helped = open;
        open = true;
        room.title.removeAttribute("aria-label");
        room.title.replaceChildren(...words.flatMap((w) => [el("span", w.word, w.heard ? "heard" : "missed"), " "]));
        echoStreak = all ? echoStreak + (helped ? 0 : 1) : 0;
        room.extra.replaceChildren(el("p", echoStreak ? `${plural(echoStreak, "sentence")} in a row` : ""));
        room.message.textContent = all ? "Every word. Now use this sentence in your own answer." : `${right} of ${words.length} words. The underlined ones were missing or different.`;
        if (all) { closeDevices(); const go = button("Next sentence", "", next); room.controls.replaceChildren(go, button("Hear it again", "quiet", hear)); go.focus(); } else idle("Try again");
      } catch (error) { room.message.classList.add("error"); room.message.textContent = micProblem(error); idle("Try again"); }
    }
    const next = () => turn().catch((error) => { room.message.textContent = error.message; });
    if (navigator.userActivation?.hasBeenActive ?? true) whenShown(room.node, hear); else room.controls.replaceChildren(button("Listen", "", hear));
  }
  await turn();
  return [room.node];
}

Object.assign(PRACTICE, { rapid: rapidPage, talk: talkPage, echo: echoPage });
// Nothing may be recorded before a parent agrees, so every page here leads to the explanation until then.
for (const [name, page] of Object.entries(PRACTICE)) PRACTICE[name] = () => me.needs_permission ? practicePage() : page();
