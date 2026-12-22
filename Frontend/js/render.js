import { renderTown } from "./town.js";

const $ = (id) => document.getElementById(id);

export function formatClock(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  return `${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
}

function countWords(text) {
  return (String(text || "").match(/[A-Za-z0-9'’-]+/g) || []).length;
}

function scenesOf(script) {
  return script && Array.isArray(script.scenes) ? script.scenes : [];
}

export function render(state) {
  renderSteps(state);
  renderTranscript(state);
  renderTransactions(state);
  renderScriptMeta(state);
  renderIssues(state);
  renderStoryboard(state);
  renderLibrary(state);
  renderBusy(state);
  renderTown(state);
}

function renderSteps(state) {
  const level = state.script ? 4 : state.transcript ? 2 : 1;
  for (const step of document.querySelectorAll(".step")) {
    const order = { source: 1, transcript: 2, script: 3, storyboard: 4 }[step.dataset.step];
    step.classList.toggle("active", order <= level);
  }
}

function renderTranscript(state) {
  const meta = $("transcript-meta");
  const body = $("transcript-body");
  const transcript = state.transcript;

  if (!transcript) {
    meta.textContent = "—";
    body.innerHTML = '<p class="empty">Fetch a video to see its captions.</p>';
    return;
  }

  meta.textContent = `${formatClock(transcript.duration)} · ${transcript.word_count} words · ${transcript.caption_source} ${transcript.language}`;
  const cues = Array.isArray(transcript.cues) ? transcript.cues : [];
  if (!cues.length) {
    body.innerHTML = '<p class="empty">No cues, only plain text.</p>';
    const paragraph = document.createElement("p");
    paragraph.textContent = transcript.text;
    body.append(paragraph);
    return;
  }

  const fragment = document.createDocumentFragment();
  for (const cue of cues) {
    const row = document.createElement("div");
    row.className = "cue";
    const time = document.createElement("time");
    time.textContent = formatClock(cue.start);
    const text = document.createElement("span");
    text.textContent = cue.text;
    row.append(time, text);
    fragment.append(row);
  }
  body.replaceChildren(fragment);
}

function renderTransactions(state) {
  const host = $("transactions");
  host.replaceChildren();
  const report = state.transactions;
  if (!report || !report.stats) return;

  const { stats } = report;
  const summary = document.createElement("span");
  summary.className = "tx";
  summary.textContent = `${stats.transactions} tx · ${stats.attempts} attempts · ${stats.retries} retries · ${stats.responses} responses`;
  host.append(summary);

  for (const tx of report.transactions || []) {
    const chip = document.createElement("span");
    chip.className = `tx ${tx.status === "success" ? "ok" : tx.status === "failed" ? "bad" : ""}`;
    chip.textContent = `#${tx.id} ${tx.operation} ${tx.status} · ${tx.attempts}× · ${tx.duration.toFixed(2)}s`;
    if (tx.error) chip.title = tx.error;
    host.append(chip);
  }
}

function renderScriptMeta(state) {
  const meta = $("script-meta");
  const scenes = scenesOf(state.script);
  if (!scenes.length) {
    meta.textContent = "—";
    return;
  }
  const words = scenes.reduce((sum, scene) => sum + countWords(scene.text), 0);
  const dialogue = scenes.filter((scene) => scene.speaker && scene.speaker !== "narrator").length;
  meta.textContent = `${scenes.length} scenes · ${words} words · ${dialogue} dialogue`;
}

function renderIssues(state) {
  const host = $("issues");
  host.replaceChildren();

  if (!state.validated) {
    const hint = document.createElement("li");
    hint.className = "pass";
    hint.textContent = state.script ? "Not validated yet." : "No script loaded.";
    host.append(hint);
    return;
  }

  if (!state.issues.length) {
    const pass = document.createElement("li");
    pass.className = "pass";
    pass.textContent = "All rules pass.";
    host.append(pass);
    return;
  }

  for (const issue of state.issues) {
    const item = document.createElement("li");
    item.textContent = issue;
    host.append(item);
  }
}

function renderStoryboard(state) {
  const host = $("storyboard");
  const budget = $("budget");
  const fill = $("budget-fill");
  const scenes = scenesOf(state.script);

  if (!scenes.length) {
    host.innerHTML = '<p class="empty">Scenes appear here.</p>';
    budget.textContent = "—";
    fill.style.width = "0%";
    fill.classList.remove("ok");
    return;
  }

  const words = scenes.reduce((sum, scene) => sum + countWords(scene.text), 0);
  const dialogue = scenes.filter((scene) => scene.speaker && scene.speaker !== "narrator").length;
  const inBudget = words >= 100 && words <= 130;
  budget.textContent = `${words} / 130 words · ${scenes.length} scenes · ${dialogue} dialogue`;
  fill.style.width = `${Math.min(100, Math.round((words / 130) * 100))}%`;
  fill.classList.toggle("ok", inBudget);

  const fragment = document.createDocumentFragment();
  for (const scene of scenes) {
    fragment.append(sceneCard(scene));
  }
  host.replaceChildren(fragment);
}

function sceneCard(scene) {
  const card = document.createElement("article");
  card.className = "card";

  const top = document.createElement("div");
  top.className = "card-top";
  const number = document.createElement("span");
  number.textContent = `#${scene.id ?? "?"}`;
  const speaker = document.createElement("span");
  speaker.className = `speaker${scene.speaker && scene.speaker !== "narrator" ? " side" : ""}`;
  speaker.textContent = scene.speaker || "narrator";
  top.append(number, speaker);

  const text = document.createElement("p");
  text.textContent = scene.text || "";

  const chips = document.createElement("div");
  chips.className = "chips";
  for (const [value, accent] of [
    [scene.emotion, true],
    [scene.camera, false],
    [scene.setting, false],
    [scene.sfx, scene.sfx && scene.sfx !== "none"],
  ]) {
    if (!value) continue;
    const chip = document.createElement("span");
    chip.className = `chip${accent ? " accent" : ""}`;
    chip.textContent = value;
    chips.append(chip);
  }

  card.append(top, text, chips);
  return card;
}

/* --------------------------------------------------------------- library */

function formatDate(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function plural(count, word) {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

function renderLibrary(state) {
  const list = $("library-list");
  const detail = $("library-detail");
  const meta = $("library-meta");
  const videos = state.videos || [];

  meta.textContent = videos.length
    ? `${plural(videos.length, "tracked video")} · sqlite`
    : "sqlite · videos, transcripts, scripts, files";

  if (!videos.length) {
    list.innerHTML = '<p class="empty">No tracked videos yet. Fetch a transcript to start.</p>';
  } else {
    const fragment = document.createDocumentFragment();
    for (const video of videos) fragment.append(libraryRow(video, state.videoId));
    list.replaceChildren(fragment);
  }

  if (!state.library) {
    detail.innerHTML =
      '<p class="empty">Pick a tracked video to see its transcript, scripts and files.</p>';
    return;
  }
  detail.replaceChildren(...libraryDetail(state.library));
}

function libraryRow(video, selected) {
  const row = document.createElement("button");
  row.type = "button";
  row.className = `lib-row${video.video_id === selected ? " active" : ""}`;
  row.dataset.videoId = video.video_id;

  const title = document.createElement("span");
  title.className = "lib-title";
  title.textContent = video.title || video.video_id;

  const sub = document.createElement("span");
  sub.className = "lib-sub";
  sub.textContent = `${video.video_id} · ${formatClock(video.duration)} · ${video.word_count} words · ${formatDate(video.updated_at)}`;

  const counts = document.createElement("span");
  counts.className = "lib-counts";
  counts.textContent = `${plural(video.transcript_count, "transcript")} · ${plural(video.script_count, "saved script")} · ${plural(video.file_count, "file")}`;

  row.append(title, sub, counts);
  return row;
}

function libraryDetail(detail) {
  const { video } = detail;
  const nodes = [];

  const head = document.createElement("div");
  head.className = "lib-head";
  const heading = document.createElement("div");
  const title = document.createElement("h3");
  title.textContent = video.title || video.video_id;
  const sub = document.createElement("p");
  sub.textContent = `${video.video_id} · ${video.channel || "unknown channel"} · ${video.url}`;
  heading.append(title, sub);
  const forget = document.createElement("button");
  forget.type = "button";
  forget.dataset.action = "forget";
  forget.className = "ghost";
  forget.textContent = "Forget";
  forget.title = "Remove this video and its tracked rows/files";
  head.append(heading, forget);
  nodes.push(head);

  // Transcript
  nodes.push(sectionTitle("Transcript"));
  if (detail.transcript) {
    const cueCount = Array.isArray(detail.transcript.cues)
      ? detail.transcript.cues.length
      : detail.transcript.cue_count ?? 0;
    const line = document.createElement("div");
    line.className = "lib-item";
    line.textContent = `${detail.transcript.language || "?"} · ${detail.transcript.caption_source || "captions"} · ${detail.transcript.word_count} words · ${plural(cueCount, "cue")} · fetched ${formatDate(detail.transcript.fetched_at)}`;
    nodes.push(line);
    const excerpt = document.createElement("p");
    excerpt.className = "lib-text";
    const text = detail.transcript.text || "";
    excerpt.textContent = text.length > 180 ? `${text.slice(0, 177)}…` : text;
    nodes.push(excerpt);
  } else {
    nodes.push(emptyLine("No transcript stored for this video."));
  }

  // Scripts
  nodes.push(sectionTitle(`Scripts (${plural(detail.scripts.length, "version")})`));
  if (detail.scripts.length) {
    for (const script of detail.scripts) {
      const row = document.createElement("div");
      row.className = "lib-item";
      const body = document.createElement("span");
      body.className = "grow";
      body.textContent = `v${script.version} · ${script.title} · ${script.word_count}w · ${plural(script.scene_count, "scene")} · ${formatDate(script.created_at)}`;
      const chip = document.createElement("span");
      chip.className = `chip ${script.valid ? "" : "accent"}`;
      chip.textContent = script.valid ? "valid" : "invalid";
      const load = document.createElement("button");
      load.type = "button";
      load.dataset.scriptPk = String(script.pk);
      load.textContent = "Load";
      row.append(body, chip, load);
      nodes.push(row);
    }
  } else {
    nodes.push(emptyLine("No scripts saved for this video yet. Save one with the video selected."));
  }

  // Files
  nodes.push(sectionTitle(`Files (${detail.files.length})`));
  if (detail.files.length) {
    for (const file of detail.files) {
      const row = document.createElement("div");
      row.className = "lib-item";
      const kind = document.createElement("span");
      kind.className = "chip";
      kind.textContent = file.kind;
      const path = document.createElement("span");
      path.className = "lib-path grow";
      path.textContent = file.rel_path;
      const size = document.createElement("span");
      size.className = "lib-path";
      size.textContent = formatBytes(file.size_bytes);
      row.append(kind, path, size);
      nodes.push(row);
    }
  } else {
    nodes.push(emptyLine("No files stored yet."));
  }

  // Transactions
  nodes.push(sectionTitle(`Transactions (${detail.transactions.length})`));
  if (detail.transactions.length) {
    const line = document.createElement("div");
    line.className = "lib-item";
    line.textContent = detail.transactions
      .slice(0, 6)
      .map((tx) => `${tx.operation}:${tx.status} ${tx.attempts}×`)
      .join(" · ");
    nodes.push(line);
  } else {
    nodes.push(emptyLine("No fetch transactions logged."));
  }

  return nodes;
}

function sectionTitle(text) {
  const heading = document.createElement("h4");
  heading.textContent = text;
  return heading;
}

function emptyLine(text) {
  const line = document.createElement("p");
  line.className = "empty";
  line.textContent = text;
  return line;
}

function renderBusy(state) {
  $("fetch").disabled = state.busy;
  $("fetch").textContent = state.busy ? "Fetching…" : "Fetch transcript";
  $("draft").disabled = state.busy || !state.transcript;
  $("copy").disabled = !state.transcript;
  $("validate").disabled = state.busy || !state.script;
  $("save").disabled = state.busy || !state.script;
  $("load").disabled = state.busy;
}

export function status(message, kind = "") {
  const host = $("fetch-status");
  host.textContent = message || "";
  host.className = `status${kind ? ` ${kind}` : ""}`;
  host.hidden = !message;
}

let toastTimer = null;

export function toast(message, kind = "") {
  const host = $("toast");
  host.textContent = message;
  host.className = `toast${kind ? ` ${kind}` : ""}`;
  host.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    host.hidden = true;
  }, 4200);
}

export function setHealth(text, kind) {
  const host = $("health");
  host.textContent = text;
  host.className = `health${kind ? ` ${kind}` : ""}`;
}
