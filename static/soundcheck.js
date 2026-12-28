"use strict";
/* Judges a short recording made before the test. The dropout limit is the same as in app/listening.py. */

const SOUND_LIMITS = { speechSeconds: 3, quiet: 0.006, noiseGap: 12, clipped: 0.005, dropouts: 0.16 };

function judgeSound(samples, rate) {
  const size = Math.round(rate * 0.03), levels = [];
  let clipped = 0;
  for (const s of samples) if (Math.abs(s) > 0.98) clipped++;
  for (let at = 0; at + size <= samples.length; at += size) {
    let sum = 0;
    for (let i = at; i < at + size; i++) sum += samples[i] * samples[i];
    levels.push(20 * Math.log10(Math.sqrt(sum / size) + 1 / 32768));
  }
  const ordered = [...levels].sort((a, b) => a - b), at = (share) => ordered[Math.floor((ordered.length - 1) * share)];
  const loud = at(0.95), background = at(0.05);
  const spoken = levels.filter((l) => l > Math.max(loud - 25, background + 6)).length * 0.03;
  const result = { loud: 10 ** (loud / 20), gap: loud - background, spoken, clipped: clipped / samples.length, dropouts: 0 };
  if (!levels.length || result.loud < SOUND_LIMITS.quiet) return { ...result, problem: "quiet" };
  if (spoken < SOUND_LIMITS.speechSeconds) return { ...result, problem: "short" };
  // Speech that disappears for less than a third of a second, again and again: too short to be a pause.
  const isSpeech = (l) => l > loud - 20;
  const from = levels.findIndex(isSpeech), to = levels.findLastIndex(isSpeech);
  let run = 0, lost = 0;
  for (let i = from; i <= to; i++) {
    if (levels[i] < loud - 25) run++;
    else { if (run < 10) lost += run; run = 0; }
  }
  result.dropouts = lost / (to - from + 1);
  if (result.clipped > SOUND_LIMITS.clipped) return { ...result, problem: "loud" };
  if (result.gap < SOUND_LIMITS.noiseGap) return { ...result, problem: "noisy" };
  if (result.dropouts > SOUND_LIMITS.dropouts) return { ...result, problem: "dropouts" };
  return { ...result, problem: null };
}

if (typeof module !== "undefined") module.exports = { judgeSound };
