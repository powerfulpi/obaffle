import { createHostAudio } from "./audio.js?v=20261221-christmas";

const app = document.querySelector("#app");
const queryCode = new URLSearchParams(location.search).get("code")?.toUpperCase() || "";
const saved = JSON.parse(sessionStorage.getItem("trivia-session") || "null");
let session = saved?.code === queryCode || !queryCode ? saved : null;
let currentState = null;
let generatedQuestions = null;
let polling = null;
let timerPolling = null;
let busy = false;
let serverClock = { time: Date.now(), observedAt: performance.now() };
let lastTickSecond = null;
let playerResultKey = null;
let playerResultDetails = false;
let playerResultTimer = null;
const hostAudio = createHostAudio();
const escape = value => String(value ?? "").replace(/[&<>"']/g, character => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]);

function applyTheme(theme) {
  document.querySelector('meta[name="theme-color"]').content = theme === "christmas" ? "#062a26" : "#080706";
  document.body.classList.remove("theme-thanksgiving", "theme-christmas");
  if (theme === "thanksgiving" || theme === "christmas") document.body.classList.add(`theme-${theme}`);
}

async function api(path, method = "GET", data = null, token = session?.token) {
  const response = await fetch(path, {
    method,
    headers: { ...(data ? { "content-type": "application/json" } : {}), ...(token ? { authorization: `Bearer ${token}` } : {}) },
    body: data ? JSON.stringify(data) : undefined
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Something went wrong.");
  return result;
}

function errorMessage(message) {
  const existing = document.querySelector(".notice");
  if (existing) existing.remove();
  const notice = document.createElement("div");
  notice.className = "notice";
  notice.setAttribute("role", "alert");
  notice.textContent = message;
  (app.querySelector("form") || app).prepend(notice);
  notice.scrollIntoView({ block: "nearest" });
}

function updateFullscreenButton() {
  const button = document.querySelector("#fullscreen-toggle");
  if (!button) return;
  const active = Boolean(document.fullscreenElement || document.webkitFullscreenElement);
  const label = active ? "Exit full screen" : "Full screen";
  button.setAttribute("aria-label", label);
  button.title = label;
  button.querySelector(".fullscreen-label").textContent = label;
  button.classList.toggle("is-fullscreen", active);
}

async function toggleFullscreen() {
  try {
    if (document.fullscreenElement || document.webkitFullscreenElement) {
      if (document.exitFullscreen) await document.exitFullscreen();
      else await document.webkitExitFullscreen();
    } else if (document.documentElement.requestFullscreen) {
      await document.documentElement.requestFullscreen();
    } else if (document.documentElement.webkitRequestFullscreen) {
      await document.documentElement.webkitRequestFullscreen();
    } else {
      throw new Error("Full screen is not available in this browser.");
    }
    updateFullscreenButton();
  } catch (error) {
    errorMessage("Full screen is not available here. Try your browser's full-screen option.");
  }
}

function saveSession(code, token, role) {
  session = { code, token, role };
  sessionStorage.setItem("trivia-session", JSON.stringify(session));
  history.replaceState(null, "", role === "host" ? "/" : `/join?code=${code}`);
  startPolling();
}

function home() {
  clearInterval(polling);
  clearInterval(timerPolling);
  resetPlayerResult();
  applyTheme("starter");
  hostAudio.phase({ phase: "lobby" });
  document.body.classList.remove("game-active", "player-game-active", "final-countdown");
  app.innerHTML = `<section class="hero">
    <svg class="oracle" aria-hidden="true" viewBox="0 0 200 153"><use href="#oracle"/></svg>
    <div class="billing">Shantry presents</div>
    <h1>TRIVIA</h1>
    ${document.querySelector("#flourish").innerHTML}
    <div class="actions">
      <button class="button" id="host-button">
        <svg viewBox="0 0 32 32" aria-hidden="true"><rect x="10" y="2" width="12" height="19" rx="6"/><path d="M6 13v2a10 10 0 0 0 20 0v-2M16 25v5m-6 0h12M10 8h4m4 0h4m-12 4h4m4 0h4"/></svg>
        Host a game
      </button>
      <button class="button secondary" id="join-button">
        <svg viewBox="0 0 32 32" aria-hidden="true"><g transform="rotate(-25 16 16)"><path d="M2 7h28v6a3 3 0 0 0 0 6v6H2v-6a3 3 0 0 0 0-6Z"/><path d="M21 7v18" stroke-dasharray="3 2"/><path d="M8 13h8m-8 5h8"/></g></svg>
        Join a game
      </button>
    </div>
    <p>Please silence your phones. Then take them out.</p>
  </section>`;
  document.querySelector("#host-button").onclick = hostForm;
  document.querySelector("#join-button").onclick = () => joinForm("");
}

async function hostForm() {
  clearInterval(polling);
  clearInterval(timerPolling);
  resetPlayerResult();
  applyTheme("starter");
  hostAudio.phase({ phase: "lobby" });
  document.body.classList.remove("game-active", "player-game-active", "final-countdown");
  let sets = [];
  try { ({ sets } = await api("/api/sets")); }
  catch (error) { errorMessage(error.message); return; }
  const designs = { starter: "Original", thanksgiving: "Thanksgiving", christmas: "Christmas" };
  const designChoices = Object.entries(designs).map(([id, title]) => `
    <label class="theme-option theme-option-${id}">
      <input type="radio" name="theme" value="${id}" ${id === "starter" ? "checked" : ""}>
      ${title}
    </label>`).join("");
  app.innerHTML = `<section class="form-wrap">
    <div class="eyebrow">Set the stage</div><h2>Host a game</h2>
    <form class="panel" id="create-form">
      <div class="field design-field">
        <span>Stage design</span>
        <div class="theme-options" role="radiogroup" aria-label="Stage design">${designChoices}</div>
        <small class="music-note">Christmas includes its own music.</small>
      </div>
      <div class="field">
        <span>Question source</span>
        <div class="source-cards">
          <label><input type="radio" name="source" value="set" checked>Ready-made set</label>
          <label><input type="radio" name="source" value="ai">Write with Gemini</label>
        </div>
      </div>
      <div id="source-fields"></div>
      <div class="two-fields">
        <div class="field"><label for="count">Questions</label><input id="count" type="number" min="1" max="30" value="8" required></div>
        <div class="field"><label for="seconds">Seconds per question</label><input id="seconds" type="number" min="5" max="120" value="20" required></div>
      </div>
      <div class="field"><label for="auto-end">When everyone has answered</label>
        <select id="auto-end"><option value="no">Keep the timer running</option><option value="yes">Reveal answers immediately</option></select>
      </div>
      <div class="field"><label for="host-pin">Host PIN</label><input id="host-pin" type="password" autocomplete="off" placeholder="If required"></div>
      <div id="review-area"></div>
      <button class="button" id="create-button" type="submit">Create game</button>
    </form>
  </section>`;
  const form = document.querySelector("#create-form");
  const countInput = form.querySelector("#count");
  const sourceFields = form.querySelector("#source-fields");
  form.querySelectorAll('input[name="theme"]').forEach(input => input.onchange = () => applyTheme(input.value));
  function drawSource() {
    generatedQuestions = null;
    form.querySelector("#review-area").innerHTML = "";
    const source = form.elements.source.value;
    if (source === "set") {
      sourceFields.innerHTML = `<div class="field"><label for="set-id">Question set</label><select id="set-id">${sets.map(set => `<option value="${escape(set.id)}">${escape(set.title)} · ${set.count} questions</option>`).join("")}</select><small id="set-description"></small></div>`;
      const select = form.querySelector("#set-id");
      const updateSet = () => { const set = sets.find(item => item.id === select.value); countInput.max = set.count; countInput.value = set.count; form.querySelector("#set-description").textContent = set.description; };
      select.onchange = updateSet;
      updateSet();
    } else {
      countInput.max = 20;
      countInput.value = 8;
      sourceFields.innerHTML = `<div class="field"><label for="topic">Topic prompt</label><input id="topic" maxlength="200" placeholder="e.g. 90s movies, space, state capitals" required><small>Your topic is sent to Google Gemini. Keep personal details out of the prompt.</small></div><button class="button secondary small" id="generate-button" type="button">Generate &amp; review questions</button>`;
      form.querySelector("#generate-button").onclick = generate;
    }
  }
  form.querySelectorAll('input[name="source"]').forEach(input => input.onchange = drawSource);
  drawSource();
  form.onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    const source = form.elements.source.value;
    const questionCount = Number(countInput.value);
    if (source === "ai" && (!generatedQuestions || generatedQuestions.length !== questionCount)) { errorMessage("Generate and review the questions first."); return; }
    busy = true;
    form.querySelector("#create-button").disabled = true;
    try {
      const data = await api("/api/games", "POST", {
        source, theme: form.querySelector('input[name="theme"]:checked')?.value,
        setId: form.querySelector("#set-id")?.value, topic: form.querySelector("#topic")?.value,
        questions: generatedQuestions, questionCount, seconds: Number(form.querySelector("#seconds").value),
        autoEndOnAllAnswers: form.querySelector("#auto-end").value === "yes",
        hostPin: form.querySelector("#host-pin").value
      }, null);
      saveSession(data.code, data.hostToken, "host");
      window.scrollTo(0, 0);
    } catch (error) { errorMessage(error.message); }
    finally { busy = false; form.querySelector("#create-button")?.removeAttribute("disabled"); }
  };
  async function generate() {
    if (busy) return;
    busy = true;
    const button = form.querySelector("#generate-button");
    button.disabled = true;
    button.innerHTML = '<span class="spinner"></span>Generating…';
    try {
      const data = await api("/api/generate", "POST", { topic: form.querySelector("#topic").value, count: Number(countInput.value), hostPin: form.querySelector("#host-pin").value }, null);
      generatedQuestions = data.questions;
      form.querySelector("#review-area").innerHTML = `<div class="review"><strong>Review your questions and answers</strong>${generatedQuestions.map((question, index) => `<p>${index + 1}. ${escape(question.question)} <span class="muted">(${question.type === "boolean" ? "True / False" : "Multiple choice"})</span><br><span class="accent">Answer: ${escape(question.options[question.answer])}</span></p>`).join("")}</div>`;
    } catch (error) { errorMessage(error.message); }
    finally { busy = false; button.disabled = false; button.textContent = "Regenerate questions"; }
  }
}

function joinForm(code) {
  clearInterval(polling);
  clearInterval(timerPolling);
  resetPlayerResult();
  applyTheme("starter");
  document.body.classList.remove("game-active", "player-game-active", "final-countdown");
  app.innerHTML = `<section class="form-wrap narrow"><div class="eyebrow">Contestant entrance</div><h2>Join the game</h2><p class="muted">Your nickname and score will be visible to the room.</p><form class="panel" id="join-form"><div class="field"><label for="join-code">Game code</label><input id="join-code" maxlength="6" autocapitalize="characters" autocomplete="off" value="${escape(code)}" placeholder="ABC123" required></div><div class="field"><label for="player-name">Your name</label><input id="player-name" maxlength="24" autocomplete="nickname" placeholder="Your name" required></div><button class="button" type="submit">Join game</button></form></section>`;
  document.querySelector("#join-form").onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      const result = await api("/api/join", "POST", { code: form.querySelector("#join-code").value.toUpperCase(), name: form.querySelector("#player-name").value }, null);
      saveSession(result.code, result.playerToken, "player");
    } catch (error) { errorMessage(error.message); button.disabled = false; }
  };
}

function rankedPlayers(state) {
  return [...state.players].sort((first, second) => second.score - first.score || first.name.localeCompare(second.name));
}

function podiumSlot(player, place) {
  if (!player) return `<div class="podium-slot podium-empty" aria-hidden="true"></div>`;
  const label = ["", "first", "second", "third"][place];
  return `<div class="podium-slot podium-${label}" role="listitem" aria-label="${place}${place === 1 ? "st" : place === 2 ? "nd" : "rd"} place: ${escape(player.name)}, ${player.score.toLocaleString()} points"><div class="podium-person"><span class="podium-crown" aria-hidden="true">${place === 1 ? "♛" : ""}</span><strong>${escape(player.name)}</strong><span>${player.score.toLocaleString()} pts</span></div><div class="podium-step"><strong>${place}</strong><span>PLACE</span></div></div>`;
}

function finalConfetti() {
  const pieces = Array.from({ length: 64 }, (unused, index) => {
    const position = (index * 47) % 100;
    const drift = (index * 29) % 51 - 25;
    const spin = 360 + (index * 73) % 720;
    const delay = (3.5 + ((index * 17) % 50) / 100).toFixed(2);
    return `<span class="confetti-piece" style="--confetti-x:${position}%;--confetti-drift:${drift}vw;--confetti-spin:${spin}deg;--confetti-delay:${delay}s"></span>`;
  }).join("");
  return `<div class="confetti-burst" aria-hidden="true">${pieces}</div>`;
}

function resultsView(state, isHost) {
  const ranked = rankedPlayers(state);
  const finished = state.phase === "finished";
  const action = isHost
    ? finished
      ? '<button class="button results-action" id="new-game">New game</button>'
      : '<button class="button results-action" id="next-button">Next question</button>'
    : `<p class="results-wait">${finished ? "Thanks for playing!" : "Waiting for the host to continue…"}</p>`;
  const rows = ranked.map((player, index) => `<div class="standings-row ${player.id === state.myId ? "you" : ""}" style="--row-delay:${(0.35 + Math.min(index, 8) * 0.13).toFixed(2)}s"><span class="standings-rank">${index + 1}</span><strong>${escape(player.name)}${player.id === state.myId ? ' <small>(you)</small>' : ""}</strong><span class="standings-gain">${player.lastPoints ? `+${player.lastPoints.toLocaleString()}` : ""}</span><b>${player.score.toLocaleString()}</b></div>`).join("");
  const podium = finished ? `<div class="podium" role="list" aria-label="Top three players">${podiumSlot(ranked[1], 2)}${podiumSlot(ranked[0], 1)}${podiumSlot(ranked[2], 3)}</div>` : "";
  return `<div class="results-screen ${isHost ? "host-results" : "player-results"} ${finished ? "final-results" : "round-results"}"><div class="results-heading"><div class="eyebrow">${finished ? "Final results" : `Question ${state.questionNumber} complete`}</div><h2>${finished ? "Curtain call" : "Round standings"}</h2><p>${finished ? "A round of applause, please." : "Fast correct answers earn more points."}</p></div>${podium}<div class="standings-list"><div class="standings-title">${finished ? "All players" : "Player"} <span>${finished ? "Points" : "Round · Total"}</span></div><div class="standings-rows">${rows}</div></div>${action}${finished && ranked.length ? finalConfetti() : ""}</div>`;
}

function playerChips(state) {
  return state.players.map(player => `<div class="player-chip"><span class="status-icon ${player.answered ? "done" : ""}" aria-label="${player.answered ? "Answered" : "Not answered"}">${player.answered ? "✓" : ""}</span>${escape(player.name)}</div>`).join("");
}

async function copyText(value) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(value);
    return;
  }
  const input = document.createElement("textarea");
  input.value = value;
  input.style.position = "fixed";
  input.style.opacity = "0";
  document.body.append(input);
  input.select();
  const copied = document.execCommand("copy");
  input.remove();
  if (!copied) throw new Error("Could not copy the link. Select it instead.");
}

function questionCard(state, isHost, animate = false) {
  const question = state.question;
  const reading = state.phase === "reading";
  const revealed = state.phase === "reveal" || state.phase === "finished";
  const answered = state.myAnswer !== null && state.myAnswer !== undefined;
  const answers = reading
    ? '<div class="reading-message">Answers appear shortly.</div>'
    : `<div class="answer-grid ${question.type}">${question.options.map((option, index) => `<button class="answer-tile ${revealed && question.answer === index ? "correct" : ""} ${!isHost && answered && state.myAnswer === index ? "selected" : ""}" data-choice="${index}" ${isHost || revealed || answered ? "disabled" : ""}><span class="letter">${String.fromCharCode(65 + index)}</span><span class="answer-text">${escape(option)}</span></button>`).join("")}</div>`;
  return `<div class="question-card ${question.question.length > 85 || question.options?.some(option => option.length > 35) ? "long" : ""} ${reading ? "reading" : ""} ${animate ? "enter" : ""}"><div class="eyebrow">Question ${state.questionNumber} of ${state.totalQuestions} · ${question.type === "boolean" ? "True or false" : "Multiple choice"}</div><h2><span class="question-text">${escape(question.question)}</span></h2>${answers}${revealed ? `<div class="reveal">✓ Correct answer: ${escape(question.options[question.answer])}</div>` : ""}</div>`;
}

function fitPlayerQuestion() {
  const view = document.querySelector(".player-view.active");
  if (!view) return;
  const title = view.querySelector(".question-card h2");
  if (!title) return;
  const questionText = title.querySelector(".question-text");
  const options = [...view.querySelectorAll(".answer-tile")];
  let questionSize = Math.min(48, Math.max(26, Math.round(innerWidth * .071)));
  let answerSize = Math.min(30, Math.max(18, Math.round(innerWidth * .05)));
  view.style.setProperty("--mobile-question-size", `${questionSize}px`);
  view.style.setProperty("--mobile-answer-size", `${answerSize}px`);
  for (let attempt = 0; attempt < 40; attempt += 1) {
    const questionClipped = questionText.offsetHeight > title.clientHeight + 1;
    const answerClipped = options.some(option => {
      const style = getComputedStyle(option);
      const available = option.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
      return option.querySelector(".answer-text").offsetHeight > available + 1;
    });
    if (!questionClipped && !answerClipped) break;
    if (questionClipped && questionSize > 14) view.style.setProperty("--mobile-question-size", `${--questionSize}px`);
    if (answerClipped && answerSize > 12) view.style.setProperty("--mobile-answer-size", `${--answerSize}px`);
  }
}

function timer(state) {
  if (state.phase !== "reading" && state.phase !== "question") return "";
  const remaining = remainingSeconds(state);
  return `<div class="timer-card ${state.phase === "reading" ? "reading-timer" : remaining <= 10 ? "urgent" : ""}" id="timer"><div class="timer-label">${state.phase === "reading" ? "Answers in" : "Time left"}</div><div class="timer-number" id="time-number">${remaining}</div><div>seconds</div></div>`;
}

function remainingSeconds(state) {
  const serverNow = serverClock.time + performance.now() - serverClock.observedAt;
  return Math.max(0, Math.ceil((state.endsAt - serverNow) / 1000));
}

function soundLabel() {
  return hostAudio.label().replace(/^\S+ /, "");
}

function soundButton() {
  return `<button class="button secondary small sound-toggle" type="button">${soundLabel()}</button>`;
}

// Player arrivals redraw the lobby, but the room link stays the same.
let lobbyQr;
function joinQrMarkup(link) {
  if (lobbyQr?.link !== link) {
    lobbyQr = { link, svg: joinQr.renderSVG(link, { ecc: "M", border: 4 }) };
  }
  return lobbyQr.svg;
}

function hostView(state, joinLink, animate) {
  const title = state.phase === "lobby" ? "Game lobby" : state.phase === "finished" ? "Final scores" : "On stage";
  const heading = `<div class="stage-head"><div><div class="eyebrow">${escape(state.title)}</div><h2>${title}</h2></div><span class="pill">${state.players.length} player${state.players.length === 1 ? "" : "s"}</span></div>`;
  let content;
  if (state.phase === "lobby") {
    content = `<div class="panel">
      <div class="join-options">
        <figure class="join-qr">
          <figcaption class="eyebrow">Scan to join</figcaption>
          <div role="img" aria-label="QR code for this game">${joinQrMarkup(joinLink)}</div>
        </figure>
        <div class="join-instructions">
          <div class="eyebrow">Or go to</div>
          <a class="join-address" href="${escape(joinLink)}" target="_blank" rel="noopener">${escape(location.host)}/join</a>
          <div class="eyebrow">Room code</div>
          <div class="code">${state.code}</div>
          <button class="button secondary small" id="copy-link">Copy link with code</button>
        </div>
      </div>${["localhost", "127.0.0.1"].includes(location.hostname) ? '<p class="muted">For phones to use the link, open this app through your computer’s LAN IP or public address first.</p>' : ""}<div class="players">${playerChips(state)}</div>${state.players.length ? "" : '<div class="empty">Waiting for the first brave soul…</div>'}<div class="lobby-actions"><button class="button" id="next-button" ${state.players.length ? "" : "disabled"}>Start game</button>${soundButton()}</div><p class="muted sound-note">Tap the sound button to enable and test host audio before starting. Players' phones stay silent.</p></div>`;
  } else if (state.phase === "leaderboard" || state.phase === "finished") {
    content = resultsView(state, true);
  } else {
    const status = `<div class="side-box answer-status"><strong>${state.phase === "reading" ? "Players" : "Answers in"}</strong><div class="players">${playerChips(state)}</div></div>`;
    const action = state.phase === "reading"
      ? ""
      : state.phase === "question"
        ? '<button class="button secondary" id="end-button">End question</button>'
        : `<button class="button" id="leaderboard-button">${state.questionNumber === state.totalQuestions ? "Show final results" : "Show leaderboard"}</button>`;
    content = `<div class="question-layout">${questionCard(state, true, animate)}<aside class="side-panel">${timer(state)}${status}${action}${soundButton()}</aside></div>`;
  }
  const overlay = state.phase === "question" ? '<div class="countdown-overlay" aria-hidden="true"><span class="countdown-label">Final seconds</span><strong id="big-time-number">10</strong><span class="countdown-subtitle">Lock in your answers</span></div>' : "";
  const menu = `<details class="host-menu"><summary aria-label="Game options" title="Game options">⋮</summary><div class="host-menu-popover"><button type="button" id="restart-game">Restart game</button>${state.phase === "finished" ? "" : '<button type="button" id="finish-game">End game</button>'}</div></details>`;
  const controls = `<div class="host-controls"><button class="fullscreen-toggle" id="fullscreen-toggle" type="button" aria-label="Full screen" title="Full screen"><span class="fullscreen-icon" aria-hidden="true"></span><span class="fullscreen-label">Full screen</span></button>${menu}</div>`;
  return `<section class="stage">${heading}${content}${controls}</section>${overlay}`;
}

function resetPlayerResult() {
  clearTimeout(playerResultTimer);
  playerResultTimer = null;
  playerResultKey = null;
  playerResultDetails = false;
}

function playerResult(state) {
  const key = `${state.code}:${state.questionNumber}`;
  if (playerResultKey !== key) {
    resetPlayerResult();
    playerResultKey = key;
    playerResultTimer = setTimeout(() => {
      if (currentState?.phase !== "reveal" || `${currentState.code}:${currentState.questionNumber}` !== key) return;
      playerResultDetails = true;
      renderGame(currentState);
    }, 2_000);
  }
  const correct = state.myAnswer === state.question.answer;
  const missed = state.myAnswer === null;
  const status = correct ? "correct" : missed ? "missed" : "incorrect";
  const symbol = correct ? "✓" : "×";
  const heading = correct ? "Correct!" : missed ? "Time's up" : "Not quite";
  const description = correct ? `+${state.myPoints.toLocaleString()} points` : missed ? "You didn't lock in an answer." : "That wasn't the answer.";
  if (!playerResultDetails) {
    return `<section class="player-result ${status} intro" role="status" aria-live="assertive"><div class="result-symbol" aria-hidden="true">${symbol}</div><h2>${heading}</h2><p>${description}</p></section>`;
  }
  const yourAnswer = missed ? "No answer submitted" : state.question.options[state.myAnswer];
  return `<section class="player-result ${status} details" role="status"><div class="result-details"><div class="result-symbol" aria-hidden="true">${symbol}</div><h2>${heading}</h2>${correct ? `<p class="result-points">+${state.myPoints.toLocaleString()} points</p>` : ""}<p class="result-question">${escape(state.question.question)}</p><div class="result-answer-list"><div class="result-answer"><span>Your answer</span><strong>${escape(yourAnswer)}</strong></div>${correct ? "" : `<div class="result-answer right-answer"><span>Correct answer</span><strong>${escape(state.question.options[state.question.answer])}</strong></div>`}</div><p class="result-wait">Waiting for the leaderboard…</p></div></section>`;
}

function renderGame(state, animate = false) {
  const isHost = session.role === "host";
  applyTheme(state.theme);
  if (animate) window.scrollTo(0, 0);
  const playing = ["reading", "question", "reveal", "leaderboard", "finished"].includes(state.phase);
  document.body.classList.toggle("game-active", playing);
  const playerActive = !isHost && ["reading", "question", "reveal"].includes(state.phase);
  document.body.classList.toggle("player-game-active", playerActive);
  const joinLink = `${location.origin}/join?code=${state.code}`;
  if (isHost) {
    app.innerHTML = hostView(state, joinLink, animate);
    updateFullscreenButton();
    document.querySelector("#fullscreen-toggle").addEventListener("click", toggleFullscreen);
    document.querySelector("#copy-link")?.addEventListener("click", async event => {
      const button = event.currentTarget;
      try { await copyText(joinLink); button.textContent = "Copied!"; }
      catch (error) { errorMessage(error.message); }
    });
    document.querySelector("#next-button")?.addEventListener("click", () => hostAction("next"));
    document.querySelector("#leaderboard-button")?.addEventListener("click", () => hostAction("leaderboard"));
    document.querySelector("#end-button")?.addEventListener("click", () => hostAction("end"));
    document.querySelector("#new-game")?.addEventListener("click", () => { sessionStorage.removeItem("trivia-session"); session = null; hostForm(); });
    document.querySelector("#restart-game")?.addEventListener("click", () => {
      if (confirm("Restart this game? Scores and progress will reset, but players stay joined.")) hostAction("restart");
    });
    document.querySelector("#finish-game")?.addEventListener("click", () => {
      if (confirm("End this game now and show final scores?")) hostAction("finish");
    });
    document.querySelector(".sound-toggle")?.addEventListener("click", async event => {
      const button = event.currentTarget;
      await hostAudio.toggle(state, session.token, state.phase === "question" ? remainingSeconds(state) : 0);
      button.textContent = soundLabel();
    });
  } else {
    const self = state.players.find(player => player.id === state.myId);
    if (state.phase !== "reveal") resetPlayerResult();
    app.innerHTML = state.phase === "leaderboard" || state.phase === "finished"
      ? resultsView(state, false)
      : state.phase === "reveal"
      ? playerResult(state)
      : playerActive
      ? `<section class="player-view active"><div class="player-topbar"><span class="pill">Question ${state.questionNumber} of ${state.totalQuestions}</span><span class="player-name">${escape(self?.name || "Player")}</span></div><div class="player-play-area">${timer(state)}${questionCard(state, false, animate)}<p class="player-hint">${state.phase === "reading" ? "Read the question. Answers open in a moment." : state.myAnswer !== null ? "Answer locked in. Waiting for everyone else…" : "Tap your answer before time runs out."}</p></div></section>`
      : `<section class="player-view"><div class="stage-head"><div><div class="eyebrow">${escape(state.title)}</div><h2>You're in!</h2></div><span class="pill">${escape(self?.name || "Player")}</span></div><div class="panel center"><div class="score-big"><svg aria-hidden="true" viewBox="0 0 200 153"><use href="#oracle"/></svg></div><h3>Waiting for the host</h3><p class="muted">Keep this page open. Questions will appear here when the game begins.</p><div class="players">${playerChips(state)}</div></div></section>`;
    document.querySelectorAll("[data-choice]:not(:disabled)").forEach(button => button.addEventListener("click", () => answer(Number(button.dataset.choice))));
    if (playerActive) requestAnimationFrame(fitPlayerQuestion);
  }
  if (state.theme === "christmas" && state.phase === "lobby") {
    const tree = document.querySelector("#christmas-tree").content.cloneNode(true);
    if (isHost) app.querySelector(".join-options").append(tree);
    else app.querySelector(".panel").prepend(tree);
  }
}

async function hostAction(action) {
  if (busy) return;
  if (action === "next") void hostAudio.unlock();
  busy = true;
  const button = document.querySelector(action === "next" ? "#next-button" : action === "end" ? "#end-button" : action === "leaderboard" ? "#leaderboard-button" : `#${action === "restart" ? "restart" : "finish"}-game`);
  const originalLabel = button?.textContent;
  if (button) {
    button.disabled = true;
    button.textContent = action === "next" ? "Preparing question…" : action === "end" ? "Ending question…" : action === "leaderboard" ? "Showing leaderboard…" : action === "restart" ? "Restarting…" : "Ending game…";
  }
  try { await api(`/api/games/${session.code}/${action}`, "POST"); await refresh(); }
  catch (error) { errorMessage(error.message); }
  finally { busy = false; if (button?.isConnected) { button.disabled = false; button.textContent = originalLabel; } }
}

async function answer(choice) {
  if (busy) return;
  busy = true;
  const tile = app.querySelector(`[data-choice="${choice}"]`);
  tile?.classList.add("selected");
  try { await api(`/api/games/${session.code}/answer`, "POST", { choice }); await refresh(); }
  catch (error) { tile?.classList.remove("selected"); errorMessage(error.message); }
  finally { busy = false; }
}

function updateTimer() {
  if (!currentState || (currentState.phase !== "reading" && currentState.phase !== "question")) {
    document.body.classList.remove("final-countdown");
    return;
  }
  const remaining = remainingSeconds(currentState);
  const number = document.querySelector("#time-number");
  const card = document.querySelector("#timer");
  if (number) number.textContent = remaining;
  if (card) card.classList.toggle("urgent", currentState.phase === "question" && remaining <= 10);
  const finalCountdown = session?.role === "host" && currentState.phase === "question" && remaining <= 10;
  document.body.classList.toggle("final-countdown", finalCountdown);
  const bigNumber = document.querySelector("#big-time-number");
  if (bigNumber && bigNumber.textContent !== String(remaining)) {
    bigNumber.textContent = remaining;
    bigNumber.classList.remove("beat");
    void bigNumber.offsetWidth;
    bigNumber.classList.add("beat");
  }
  if (session?.role === "host" && currentState.phase === "question" && lastTickSecond !== remaining) {
    if (lastTickSecond !== null && remaining > 0 && remaining < lastTickSecond) hostAudio.tick(remaining <= 10, remaining);
    lastTickSecond = remaining;
  }
  if (session?.role === "host" && currentState.phase === "question") hostAudio.intensity(remaining);
}

async function refresh() {
  if (!session) return;
  try {
    const startedAt = performance.now();
    const { serverNow, ...state } = await api(`/api/games/${session.code}/state`);
    const receivedAt = performance.now();
    serverClock = {
      time: Number.isFinite(serverNow) ? serverNow + (receivedAt - startedAt) / 2 : Date.now(),
      observedAt: receivedAt
    };
    const snapshot = JSON.stringify(state);
    if (snapshot !== JSON.stringify(currentState)) {
      const changedPhase = !currentState || currentState.phase !== state.phase || currentState.questionNumber !== state.questionNumber;
      const animate = changedPhase;
      currentState = state;
      renderGame(state, animate);
      if (changedPhase && session.role === "host") {
        lastTickSecond = null;
        hostAudio.phase(state, session.token, state.phase === "question" ? remainingSeconds(state) : 0);
      }
    }
    updateTimer();
  } catch (error) {
    clearInterval(polling);
    sessionStorage.removeItem("trivia-session");
    session = null;
    home();
    errorMessage(error.message);
  }
}

function startPolling() {
  clearInterval(polling);
  clearInterval(timerPolling);
  currentState = null;
  lastTickSecond = null;
  refresh();
  polling = setInterval(refresh, 800);
  timerPolling = setInterval(updateTimer, 100);
}

if (session) startPolling();
else if (queryCode || location.pathname === "/join") joinForm(queryCode);
else home();

document.fonts.ready.then(fitPlayerQuestion);
window.addEventListener("resize", () => requestAnimationFrame(fitPlayerQuestion));
window.visualViewport?.addEventListener("resize", () => requestAnimationFrame(fitPlayerQuestion));
document.addEventListener("fullscreenchange", updateFullscreenButton);
document.addEventListener("webkitfullscreenchange", updateFullscreenButton);

/* Vendored uqr 0.1.2 (renderSVG only, bundled with esbuild).
MIT License

Copyright (c) Project Nayuki
Copyright (c) 2023 Anthony Fu <https://github.com/antfu>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
var joinQr=(()=>{var b=Object.defineProperty;var H=Object.getOwnPropertyDescriptor;var K=Object.getOwnPropertyNames;var W=Object.prototype.hasOwnProperty;var V=(s,t)=>{for(var e in t)b(s,e,{get:t[e],enumerable:!0})},Y=(s,t,e,n)=>{if(t&&typeof t=="object"||typeof t=="function")for(let o of K(t))!W.call(s,o)&&o!==e&&b(s,o,{get:()=>t[o],enumerable:!(n=H(t,o))||n.enumerable});return s};var j=s=>Y(b({},"__esModule",{value:!0}),s);var mt={};V(mt,{renderSVG:()=>U});var w=(s=>(s[s.Border=-1]="Border",s[s.Data=0]="Data",s[s.Function=1]="Function",s[s.Position=2]="Position",s[s.Timing=3]="Timing",s[s.Alignment=4]="Alignment",s))(w||{}),x=Object.defineProperty,G=(s,t,e)=>t in s?x(s,t,{enumerable:!0,configurable:!0,writable:!0,value:e}):s[t]=e,M=(s,t,e)=>(G(s,typeof t!="symbol"?t+"":t,e),e),X=[0,1],F=[1,0],N=[2,3],L=[3,2],q={L:X,M:F,Q:N,H:L},Z=/^[0-9]*$/,J=/^[A-Z0-9 $%*+.\/:-]*$/,z="0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:",y=1,I=40,R=3,Q=3,p=40,tt=10,v=[[-1,7,10,15,20,26,18,20,24,30,18,20,24,26,30,22,24,28,30,28,28,28,28,30,30,26,28,30,30,30,30,30,30,30,30,30,30,30,30,30,30],[-1,10,16,26,18,24,16,18,22,22,26,30,22,22,24,24,28,28,26,26,26,26,28,28,28,28,28,28,28,28,28,28,28,28,28,28,28,28,28,28,28],[-1,13,22,18,26,18,24,18,22,20,24,28,26,24,20,30,24,28,28,26,30,28,30,30,30,30,28,30,30,30,30,30,30,30,30,30,30,30,30,30,30],[-1,17,28,22,16,22,28,26,26,24,28,24,28,22,24,24,30,28,28,26,28,30,24,30,30,30,30,30,30,30,30,30,30,30,30,30,30,30,30,30,30]],k=[[-1,1,1,1,1,1,2,2,2,2,4,4,4,4,4,6,6,6,6,7,8,8,9,9,10,12,12,12,13,14,15,16,17,18,19,19,20,21,22,24,25],[-1,1,1,1,2,2,4,4,4,5,5,5,8,9,9,10,10,11,13,14,16,17,17,18,20,21,23,25,26,28,29,31,33,35,37,38,40,43,45,47,49],[-1,1,1,2,2,4,4,6,6,8,8,8,10,12,16,12,17,16,18,21,20,23,23,25,27,29,34,34,35,38,40,43,45,48,51,53,56,59,62,65,68],[-1,1,1,2,4,4,4,5,6,8,8,11,11,16,16,18,16,19,21,25,25,25,34,30,32,35,37,40,42,45,48,51,54,57,60,63,66,70,74,77,81]],C=class{constructor(t,e,n,o){if(this.version=t,this.ecc=e,M(this,"size"),M(this,"mask"),M(this,"modules",[]),M(this,"types",[]),t<y||t>I)throw new RangeError("Version value out of range");if(o<-1||o>7)throw new RangeError("Mask value out of range");this.size=t*4+17;let i=Array.from({length:this.size},()=>!1);for(let l=0;l<this.size;l++)this.modules.push(i.slice()),this.types.push(i.map(()=>0));this.drawFunctionPatterns();let r=this.addEccAndInterleave(n);if(this.drawCodewords(r),o===-1){let l=1e9;for(let a=0;a<8;a++){this.applyMask(a),this.drawFormatBits(a);let c=this.getPenaltyScore();c<l&&(o=a,l=c),this.applyMask(a)}}this.mask=o,this.applyMask(o),this.drawFormatBits(o)}getModule(t,e){return t>=0&&t<this.size&&e>=0&&e<this.size&&this.modules[e][t]}drawFunctionPatterns(){for(let n=0;n<this.size;n++)this.setFunctionModule(6,n,n%2===0,w.Timing),this.setFunctionModule(n,6,n%2===0,w.Timing);this.drawFinderPattern(3,3),this.drawFinderPattern(this.size-4,3),this.drawFinderPattern(3,this.size-4);let t=this.getAlignmentPatternPositions(),e=t.length;for(let n=0;n<e;n++)for(let o=0;o<e;o++)n===0&&o===0||n===0&&o===e-1||n===e-1&&o===0||this.drawAlignmentPattern(t[n],t[o]);this.drawFormatBits(0),this.drawVersion()}drawFormatBits(t){let e=this.ecc[1]<<3|t,n=e;for(let i=0;i<10;i++)n=n<<1^(n>>>9)*1335;let o=(e<<10|n)^21522;for(let i=0;i<=5;i++)this.setFunctionModule(8,i,d(o,i));this.setFunctionModule(8,7,d(o,6)),this.setFunctionModule(8,8,d(o,7)),this.setFunctionModule(7,8,d(o,8));for(let i=9;i<15;i++)this.setFunctionModule(14-i,8,d(o,i));for(let i=0;i<8;i++)this.setFunctionModule(this.size-1-i,8,d(o,i));for(let i=8;i<15;i++)this.setFunctionModule(8,this.size-15+i,d(o,i));this.setFunctionModule(8,this.size-8,!0)}drawVersion(){if(this.version<7)return;let t=this.version;for(let n=0;n<12;n++)t=t<<1^(t>>>11)*7973;let e=this.version<<12|t;for(let n=0;n<18;n++){let o=d(e,n),i=this.size-11+n%3,r=Math.floor(n/3);this.setFunctionModule(i,r,o),this.setFunctionModule(r,i,o)}}drawFinderPattern(t,e){for(let n=-4;n<=4;n++)for(let o=-4;o<=4;o++){let i=Math.max(Math.abs(o),Math.abs(n)),r=t+o,l=e+n;r>=0&&r<this.size&&l>=0&&l<this.size&&this.setFunctionModule(r,l,i!==2&&i!==4,w.Position)}}drawAlignmentPattern(t,e){for(let n=-2;n<=2;n++)for(let o=-2;o<=2;o++)this.setFunctionModule(t+o,e+n,Math.max(Math.abs(o),Math.abs(n))!==1,w.Alignment)}setFunctionModule(t,e,n,o=w.Function){this.modules[e][t]=n,this.types[e][t]=o}addEccAndInterleave(t){let e=this.version,n=this.ecc;if(t.length!==P(e,n))throw new RangeError("Invalid argument");let o=k[n[0]][e],i=v[n[0]][e],r=Math.floor(B(e)/8),l=o-r%o,a=Math.floor(r/o),c=[],u=ct(i);for(let f=0,g=0;f<o;f++){let A=t.slice(g,g+a-i+(f<l?0:1));g+=A.length;let D=ht(A,u);f<l&&A.push(0),c.push(A.concat(D))}let h=[];for(let f=0;f<c[0].length;f++)c.forEach((g,A)=>{(f!==a-i||A>=l)&&h.push(g[f])});return h}drawCodewords(t){if(t.length!==Math.floor(B(this.version)/8))throw new RangeError("Invalid argument");let e=0;for(let n=this.size-1;n>=1;n-=2){n===6&&(n=5);for(let o=0;o<this.size;o++)for(let i=0;i<2;i++){let r=n-i,a=(n+1&2)===0?this.size-1-o:o;!this.types[a][r]&&e<t.length*8&&(this.modules[a][r]=d(t[e>>>3],7-(e&7)),e++)}}}applyMask(t){if(t<0||t>7)throw new RangeError("Mask value out of range");for(let e=0;e<this.size;e++)for(let n=0;n<this.size;n++){let o;switch(t){case 0:o=(n+e)%2===0;break;case 1:o=e%2===0;break;case 2:o=n%3===0;break;case 3:o=(n+e)%3===0;break;case 4:o=(Math.floor(n/3)+Math.floor(e/2))%2===0;break;case 5:o=n*e%2+n*e%3===0;break;case 6:o=(n*e%2+n*e%3)%2===0;break;case 7:o=((n+e)%2+n*e%3)%2===0;break;default:throw new Error("Unreachable")}!this.types[e][n]&&o&&(this.modules[e][n]=!this.modules[e][n])}}getPenaltyScore(){let t=0;for(let i=0;i<this.size;i++){let r=!1,l=0,a=[0,0,0,0,0,0,0];for(let c=0;c<this.size;c++)this.modules[i][c]===r?(l++,l===5?t+=R:l>5&&t++):(this.finderPenaltyAddHistory(l,a),r||(t+=this.finderPenaltyCountPatterns(a)*p),r=this.modules[i][c],l=1);t+=this.finderPenaltyTerminateAndCount(r,l,a)*p}for(let i=0;i<this.size;i++){let r=!1,l=0,a=[0,0,0,0,0,0,0];for(let c=0;c<this.size;c++)this.modules[c][i]===r?(l++,l===5?t+=R:l>5&&t++):(this.finderPenaltyAddHistory(l,a),r||(t+=this.finderPenaltyCountPatterns(a)*p),r=this.modules[c][i],l=1);t+=this.finderPenaltyTerminateAndCount(r,l,a)*p}for(let i=0;i<this.size-1;i++)for(let r=0;r<this.size-1;r++){let l=this.modules[i][r];l===this.modules[i][r+1]&&l===this.modules[i+1][r]&&l===this.modules[i+1][r+1]&&(t+=Q)}let e=0;for(let i of this.modules)e=i.reduce((r,l)=>r+(l?1:0),e);let n=this.size*this.size,o=Math.ceil(Math.abs(e*20-n*10)/n)-1;return t+=o*tt,t}getAlignmentPatternPositions(){if(this.version===1)return[];{let t=Math.floor(this.version/7)+2,e=this.version===32?26:Math.ceil((this.version*4+4)/(t*2-2))*2,n=[6];for(let o=this.size-7;n.length<t;o-=e)n.splice(1,0,o);return n}}finderPenaltyCountPatterns(t){let e=t[1],n=e>0&&t[2]===e&&t[3]===e*3&&t[4]===e&&t[5]===e;return(n&&t[0]>=e*4&&t[6]>=e?1:0)+(n&&t[6]>=e*4&&t[0]>=e?1:0)}finderPenaltyTerminateAndCount(t,e,n){return t&&(this.finderPenaltyAddHistory(e,n),e=0),e+=this.size,this.finderPenaltyAddHistory(e,n),this.finderPenaltyCountPatterns(n)}finderPenaltyAddHistory(t,e){e[0]===0&&(t+=this.size),e.pop(),e.unshift(t)}};function m(s,t,e){if(t<0||t>31||s>>>t)throw new RangeError("Value out of range");for(let n=t-1;n>=0;n--)e.push(s>>>n&1)}function d(s,t){return(s>>>t&1)!==0}var E=class{constructor(t,e,n){if(this.mode=t,this.numChars=e,this.bitData=n,e<0)throw new RangeError("Invalid argument");this.bitData=n.slice()}getData(){return this.bitData.slice()}},et=[1,10,12,14],nt=[2,9,11,13],st=[4,8,16,16];function S(s,t){return s[Math.floor((t+7)/17)+1]}function O(s){let t=[];for(let e of s)m(e,8,t);return new E(st,s.length,t)}function ot(s){if(!$(s))throw new RangeError("String contains non-numeric characters");let t=[];for(let e=0;e<s.length;){let n=Math.min(s.length-e,3);m(Number.parseInt(s.substring(e,e+n),10),n*3+1,t),e+=n}return new E(et,s.length,t)}function it(s){if(!T(s))throw new RangeError("String contains unencodable characters in alphanumeric mode");let t=[],e;for(e=0;e+2<=s.length;e+=2){let n=z.indexOf(s.charAt(e))*45;n+=z.indexOf(s.charAt(e+1)),m(n,11,t)}return e<s.length&&m(z.indexOf(s.charAt(e)),6,t),new E(nt,s.length,t)}function rt(s){return s===""?[]:$(s)?[ot(s)]:T(s)?[it(s)]:[O(at(s))]}function $(s){return Z.test(s)}function T(s){return J.test(s)}function lt(s,t){let e=0;for(let n of s){let o=S(n.mode,t);if(n.numChars>=1<<o)return Number.POSITIVE_INFINITY;e+=4+o+n.bitData.length}return e}function at(s){s=encodeURI(s);let t=[];for(let e=0;e<s.length;e++)s.charAt(e)!=="%"?t.push(s.charCodeAt(e)):(t.push(Number.parseInt(s.substring(e+1,e+3),16)),e+=2);return t}function B(s){if(s<y||s>I)throw new RangeError("Version number out of range");let t=(16*s+128)*s+64;if(s>=2){let e=Math.floor(s/7)+2;t-=(25*e-10)*e-55,s>=7&&(t-=36)}return t}function P(s,t){return Math.floor(B(s)/8)-v[t[0]][s]*k[t[0]][s]}function ct(s){if(s<1||s>255)throw new RangeError("Degree out of range");let t=[];for(let n=0;n<s-1;n++)t.push(0);t.push(1);let e=1;for(let n=0;n<s;n++){for(let o=0;o<t.length;o++)t[o]=_(t[o],e),o+1<t.length&&(t[o]^=t[o+1]);e=_(e,2)}return t}function ht(s,t){let e=t.map(n=>0);for(let n of s){let o=n^e.shift();e.push(0),t.forEach((i,r)=>e[r]^=_(i,o))}return e}function _(s,t){if(s>>>8||t>>>8)throw new RangeError("Byte out of range");let e=0;for(let n=7;n>=0;n--)e=e<<1^(e>>>7)*285,e^=(t>>>n&1)*s;return e}function ft(s,t,e=1,n=40,o=-1,i=!0){if(!(y<=e&&e<=n&&n<=I)||o<-1||o>7)throw new RangeError("Invalid value");let r,l;for(r=e;;r++){let h=P(r,t)*8,f=lt(s,r);if(f<=h){l=f;break}if(r>=n)throw new RangeError("Data too long")}for(let h of[F,N,L])i&&l<=P(r,h)*8&&(t=h);let a=[];for(let h of s){m(h.mode[0],4,a),m(h.numChars,S(h.mode,r),a);for(let f of h.getData())a.push(f)}let c=P(r,t)*8;m(0,Math.min(4,c-a.length),a),m(0,(8-a.length%8)%8,a);for(let h=236;a.length<c;h^=253)m(h,8,a);let u=Array.from({length:Math.ceil(a.length/8)},()=>0);return a.forEach((h,f)=>u[f>>>3]|=h<<7-(f&7)),new C(r,t,u,o)}function ut(s,t){let{ecc:e="L",boostEcc:n=!1,minVersion:o=1,maxVersion:i=40,maskPattern:r=-1,border:l=1}=t||{},a=typeof s=="string"?rt(s):Array.isArray(s)?[O(s)]:void 0;if(!a)throw new Error(`uqr only supports encoding string and binary data, but got: ${typeof s}`);let c=ft(a,q[e],o,i,r,n),u=dt({version:c.version,maskPattern:c.mask,size:c.size,data:c.modules,types:c.types},l);return t?.invert&&(u.data=u.data.map(h=>h.map(f=>!f))),t?.onEncoded?.(u),u}function dt(s,t=1){if(!t)return s;let{size:e}=s,n=e+t*2;s.size=n,s.data.forEach(i=>{for(let r=0;r<t;r++)i.unshift(!1),i.push(!1)});for(let i=0;i<t;i++)s.data.unshift(Array.from({length:n},r=>!1)),s.data.push(Array.from({length:n},r=>!1));let o=w.Border;s.types.forEach(i=>{for(let r=0;r<t;r++)i.unshift(o),i.push(o)});for(let i=0;i<t;i++)s.types.unshift(Array.from({length:n},r=>o)),s.types.push(Array.from({length:n},r=>o));return s}function U(s,t={}){let e=ut(s,t),{pixelSize:n=10,whiteColor:o="white",blackColor:i="black"}=t,r=e.size*n,l=e.size*n,a=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${l} ${r}">`,c=[];for(let u=0;u<e.size;u++)for(let h=0;h<e.size;h++){let f=h*n,g=u*n;e.data[u][h]&&c.push(`M${f},${g}h${n}v${n}h-${n}z`)}return a+=`<rect fill="${o}" width="${l}" height="${r}"/>`,a+=`<path fill="${i}" d="${c.join("")}"/>`,a+="</svg>",a}return j(mt);})();
