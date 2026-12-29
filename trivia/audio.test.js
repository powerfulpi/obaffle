import test from "node:test";
import assert from "node:assert/strict";
import { christmasLoop, intensityLevel } from "./public/audio.js";

test("music intensity follows time remaining rather than question length", () => {
  assert.deepEqual([60, 50, 40, 30, 20, 10].map(intensityLevel), [1, 2, 3, 4, 5, 6]);
  assert.equal(intensityLevel(120), 1);
  assert.equal(intensityLevel(59), 1);
  assert.equal(intensityLevel(15), 5);
  assert.equal(intensityLevel(5), 6);
  assert.equal(intensityLevel(0), 6);
});

test("Christmas audio renders six distinct timer loops and a quieter reprise", async () => {
  const context = {
    createBuffer(channels, length, rate) {
      const data = new Float32Array(length);
      return { duration: length / rate, getChannelData: () => data };
    }
  };
  const samples = new Map();
  const levels = new Set();
  for (const kind of ["level1", "level2", "level3", "level4", "level5", "level6", "ambience"]) {
    const buffer = await christmasLoop(context, kind, samples);
    const data = buffer.getChannelData(0);
    assert.equal(buffer.duration, kind === "ambience" ? 20 : 10);
    assert.ok(data.every(value => Math.abs(value) < 1));
    const rms = Math.sqrt(data.reduce((sum, x) => sum + x*x, 0) / data.length);
    assert.ok(rms > .04);
    if (kind === "ambience") assert.ok(rms < Math.min(...levels));
    else levels.add(rms);
  }
  assert.equal(levels.size, 6);
});
