// Run with: node --test tests/soundcheck.test.js
const test = require("node:test"), assert = require("node:assert");
const { judgeSound } = require("../static/soundcheck.js");
const RATE = 16000;
// Each part is [seconds, loudness]. A little noise is always there, as in a real room.
const sound = (...parts) => Float32Array.from(parts.flatMap(([seconds, level]) =>
  Array.from({ length: seconds * RATE }, (_, i) => Math.max(-1, Math.min(1, level * Math.sin(i * 0.2) + 0.0005 * Math.sin(i * 1.7))))));
const speech = (level) => sound([1, 0], [2, level], [0.6, 0], [2, level], [1, 0]);

test("clear speech passes", () => assert.equal(judgeSound(speech(0.2), RATE).problem, null));
test("silence and very quiet speech are caught", () => {
  assert.equal(judgeSound(sound([5, 0]), RATE).problem, "quiet");
  assert.equal(judgeSound(speech(0.004), RATE).problem, "quiet");
  assert.equal(judgeSound(new Float32Array(0), RATE).problem, "quiet");
});
test("one word is not enough", () => assert.equal(judgeSound(sound([1, 0], [0.6, 0.2], [3, 0]), RATE).problem, "short"));
test("distortion is caught", () => assert.equal(judgeSound(speech(1.5), RATE).problem, "loud"));
test("sound that cuts in and out is caught", () =>
  assert.equal(judgeSound(sound([1, 0], ...Array(20).fill([[0.2, 0.2], [0.1, 0]]).flat(), [1, 0]), RATE).problem, "dropouts"));
test("background noise is caught", () => {
  const noisy = speech(0.2).map((s, i) => s + 0.08 * Math.sin(i * 0.9));
  assert.equal(judgeSound(noisy, RATE).problem, "noisy");
});
