const musicPaths = {
  ambience: "/audio/ambience.mp3?v=20261122-sound",
  level1: "/audio/level-1.mp3?v=20261122-sound",
  level2: "/audio/level-2.mp3?v=20261122-sound",
  level3: "/audio/level-3.mp3?v=20261122-sound",
  level4: "/audio/level-4.mp3?v=20261122-sound",
  level5: "/audio/level-5.mp3?v=20261122-sound",
  level6: "/audio/level-6.mp3?v=20261122-sound"
};
const questionVolume = .4;
const ambienceVolume = .85;
const voiceDuckVolume = .12;

export function intensityLevel(remaining) {
  return Math.max(1, Math.min(6, 1 + Math.floor((60 - remaining) / 10)));
}

export function createHostAudio() {
  let enabled = localStorage.getItem("trivia-host-sound") !== "off";
  let context = null;
  let music = null;
  let voice = null;
  let musicGeneration = 0;
  let voiceGeneration = 0;
  let requestedMusic = null;
  const musicBuffers = new Map();

  function ready() {
    return context?.state === "running";
  }

  let christmas = false;
  const samples = new Map();

  function loadMusic(kind) {
    if (christmas) {
      const key = "christmas-" + kind;
      if (!musicBuffers.has(key)) musicBuffers.set(key, christmasLoop(context, kind, samples).catch(error => {
        musicBuffers.delete(key);
        throw error;
      }));
      return musicBuffers.get(key);
    }
    if (!musicBuffers.has(kind)) {
      musicBuffers.set(kind, fetch(musicPaths[kind])
        .then(response => {
          if (!response.ok) throw new Error(`Music unavailable (${response.status}).`);
          return response.arrayBuffer();
        })
        .then(bytes => context.decodeAudioData(bytes)));
    }
    return musicBuffers.get(kind);
  }

  function unlock() {
    if (!enabled) return Promise.resolve();
    const AudioContextType = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextType) return Promise.resolve();
    context ||= new AudioContextType();
    if (!christmas) {
      for (const kind of Object.keys(musicPaths)) void loadMusic(kind).catch(() => musicBuffers.delete(kind));
    }
    return context.resume().catch(() => {});
  }

  function fadeOut(active, duration = .08) {
    if (!active || !context) return;
    active.gain.gain.setTargetAtTime(0, context.currentTime, duration);
    setTimeout(() => { try { active.source.stop(); } catch {} }, duration * 5000);
  }

  function stopMusic() {
    musicGeneration += 1;
    requestedMusic = null;
    fadeOut(music);
    music = null;
  }

  function stopVoice() {
    voiceGeneration += 1;
    fadeOut(voice);
    voice = null;
  }

  function tone(frequency, delay, duration, volume, wave = "sine") {
    if (!enabled || !ready()) return;
    const start = context.currentTime + delay;
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    oscillator.type = wave;
    oscillator.frequency.value = frequency;
    gain.gain.setValueAtTime(.0001, start);
    gain.gain.exponentialRampToValueAtTime(volume, start + .012);
    gain.gain.exponentialRampToValueAtTime(.0001, start + duration);
    oscillator.connect(gain).connect(context.destination);
    oscillator.start(start);
    oscillator.stop(start + duration + .02);
  }

  function newQuestion() {
    tone(523, 0, .16, .085);
    tone(659, .11, .19, .085);
    tone(784, .22, .3, .1);
  }

  function tick(urgent, remaining) {
    if (urgent) {
      tone(remaining <= 3 ? 1100 : 880, 0, remaining <= 3 ? .19 : .12, .09, "triangle");
      if (remaining <= 3) tone(660, .11, .11, .055, "triangle");
    } else {
      tone(620, 0, .055, .035, "triangle");
    }
  }

  async function startMusic(kind) {
    if (!enabled || !ready()) return;
    if (requestedMusic === kind) return;
    requestedMusic = kind;
    const generation = ++musicGeneration;
    try {
      const buffer = await loadMusic(kind);
      if (generation !== musicGeneration || !enabled || !ready()) return;
      const previous = music;
      const source = context.createBufferSource();
      const gain = context.createGain();
      source.buffer = buffer;
      source.loop = true;
      gain.gain.value = 0;
      source.connect(gain).connect(context.destination);
      source.start();
      music = { source, gain, kind };
      gain.gain.setTargetAtTime(kind === "ambience" ? ambienceVolume : voice ? voiceDuckVolume : questionVolume, context.currentTime, .3);
      fadeOut(previous, .3);
    } catch (error) {
      musicBuffers.delete(kind);
      if (generation === musicGeneration) requestedMusic = null;
      console.warn(error.message);
    }
  }

  async function speak(code, token) {
    if (!enabled || !ready()) return;
    const generation = ++voiceGeneration;
    try {
      const response = await fetch(`/api/games/${code}/voice`, { headers: { authorization: `Bearer ${token}` }, cache: "no-store" });
      if (!response.ok) throw new Error(`Question voice unavailable (${response.status}).`);
      const buffer = await context.decodeAudioData(await response.arrayBuffer());
      if (generation !== voiceGeneration || !enabled || !ready()) return;
      const source = context.createBufferSource();
      const gain = context.createGain();
      source.buffer = buffer;
      gain.gain.value = .8;
      source.connect(gain).connect(context.destination);
      source.onended = () => {
        if (voice?.source !== source) return;
        voice = null;
        if (music?.kind !== "ambience") music?.gain.gain.setTargetAtTime(questionVolume, context.currentTime, .2);
      };
      voice = { source, gain };
      source.start();
    } catch (error) {
      console.warn(error.message);
    }
  }

  function intensity(remaining) {
    if (!enabled || !ready()) return;
    void startMusic(`level${intensityLevel(remaining)}`);
  }

  async function prepareChristmas(seconds) {
    for (let level = intensityLevel(seconds); level <= 6; level++) {
      if (!enabled || !christmas) return;
      await loadMusic(`level${level}`);
    }
    if (enabled && christmas) await loadMusic("ambience");
  }

  function phase(state, token, remaining) {
    const nextChristmas = state.theme === "christmas";
    if (christmas !== nextChristmas) {
      stopMusic();
      christmas = nextChristmas;
    }
    if (state.phase === "reading") {
      stopMusic();
      stopVoice();
      newQuestion();
      if (christmas && enabled && context) void prepareChristmas(state.seconds).catch(console.warn);
      if (state.voiceAvailable) void speak(state.code, token);
    } else if (state.phase === "question") {
      if (!voice) voiceGeneration += 1;
      intensity(remaining);
    } else if (["reveal", "leaderboard", "finished"].includes(state.phase)) {
      stopVoice();
      void startMusic("ambience");
    } else {
      stopVoice();
      stopMusic();
    }
  }

  async function toggle(state, token, remaining) {
    if (enabled && ready()) {
      enabled = false;
      stopVoice();
      stopMusic();
    } else {
      enabled = true;
      await unlock();
      phase(state, token, remaining);
      if (state.phase === "lobby") newQuestion();
    }
    localStorage.setItem("trivia-host-sound", enabled ? "on" : "off");
  }

  function label() {
    return !enabled ? "🔇 Sound off" : ready() ? "🔊 Sound on" : "🔊 Enable sound";
  }

  return { unlock, phase, intensity, tick, toggle, label };
}

// Original instrumental arrangement of the Ukrainian folk tune Shchedryk.
// Eight bars of 3/4 at 144 bpm fit one ten-second timer interval.
export async function christmasLoop(context, kind, samples = new Map()) {
  const ambient = kind === "ambience";
  const level = ambient ? 0 : Number(kind.slice(-1));
  const rate = 24000;
  const bar = ambient ? 2.5 : 1.25;
  const buffer = context.createBuffer(1, rate * bar * 8, rate);
  const mix = buffer.getChannelData(0);

  // Wrap ringing tails into the next pass so the loop boundary stays smooth.
  function play(instrument, note, position, volume) {
    const key = bar + instrument + note;
    if (!samples.has(key)) {
      const frequency = 440 * 2 ** ((note - 69) / 12);
      const duration = { bell: 1.7, strings: bar * 1.5, bass: .65, pluck: .32, drum: .28, sleigh: .16 }[instrument];
      const sound = new Float32Array(Math.round(rate * duration));
      const sin = Math.sin;
      for (let i = 0; i < sound.length; i++) {
        const t = i / rate;
        const x = 2 * Math.PI * frequency * t;
        let value;
        switch (instrument) {
          case "bell":
            value = Math.exp(-3.2*t) * (sin(x) + .34*sin(2.002*x) + .22*Math.exp(-6*t)*sin(4.18*x));
            break;
          case "strings":
            value = sin(Math.PI*t/duration) ** 2 * (sin(.996*x) + sin(1.004*x) + .45*sin(2*x) + .18*sin(3*x));
            break;
          case "bass":
            value = Math.exp(-6*t) * (sin(x) + .32*sin(2*x));
            break;
          case "pluck":
            value = Math.exp(-16*t) * (sin(x) + .55*sin(2*x) + .25*sin(3*x));
            break;
          case "drum":
            value = Math.exp(-17*t) * sin(310*t + 8*(1-Math.exp(-45*t)));
            break;
          case "sleigh":
            value = Math.exp(-32*t) * (sin(x + 2*sin(1.41*x)) + sin(1.53*x + 3*sin(.73*x)));
            break;
        }
        sound[i] = value * Math.min(1, i/96, (sound.length-i)/240);
      }
      samples.set(key, sound);
    }
    const sound = samples.get(key);
    const start = Math.round(position * bar * rate);
    for (let i = 0; i < sound.length; i++) mix[(start+i) % mix.length] += volume * sound[i];
  }

  // Bass and upper chord tones, in MIDI notes. The slower reprise resolves in major.
  const chords = ambient
    ? [[36,55,64,67], [43,59,62,67], [45,57,60,64], [40,55,59,64],
       [41,57,60,65], [36,55,60,64], [38,57,62,65], [43,55,59,62]]
    : [[45,57,60,64], [43,55,59,62], [41,57,60,65], [40,56,59,64],
       [45,57,60,64], [41,57,60,65], [38,57,62,65], [40,56,59,64]];
  for (const [b, [root, low, mid, high]] of chords.entries()) {
    // Yield between bars so rendering never monopolizes the host screen.
    await new Promise(resolve => setTimeout(resolve, 0));
    for (const pitch of [low, mid, high]) play("strings", pitch, b, .11);
    const melody = ambient ? [76,74,76,72] : [72,71,72,69];
    if (!ambient && (b === 3 || b === 7)) melody.splice(0, 4, 71, 69, 71, 68);
    if (ambient && b % 2) melody.splice(0, 4, high+12, mid+12, low+12, mid+12);
    melody.forEach((pitch, i) => play("bell", pitch, b+[0, 1/6, 1/3, 2/3][i], i ? .19 : .25));
    play("bass", root, b, .35);
    if (level >= 2) {
      for (const beat of [1, 2]) play("pluck", mid, b+beat/3, .22);
    }
    if (level >= 3) {
      play("drum", 0, b, .48);
      play("bass", root+12, b+2/3, .29);
    }
    if (level >= 4) {
      [low, mid, high, mid, low, mid].forEach((pitch, i) => play("pluck", pitch+12, b+i/6, .18));
    }
    if (level >= 5) {
      for (let i = 0; i < 6; i++) play("sleigh", 94+i%2, b+i/6, i%2 ? .065 : .04);
      play("drum", 0, b+2/3, .4);
    }
    if (level >= 6) {
      play("drum", 0, b+1/3, .42);
      for (let i = 0; i < 12; i++) play("pluck", i%2 ? low : root+12, b+i/12, .19);
      play("bell", high+24, b, .13);
    }
  }
  const gain = ambient ? .42 : 1.4 - .07 * level;
  for (let i = 0; i < mix.length; i++) mix[i] = Math.tanh(mix[i] * gain);
  return buffer;
}
