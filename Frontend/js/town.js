import { api } from "./api.js";
import { state, setState } from "./state.js";

const $ = (id) => document.getElementById(id);

let hooks = { toast: () => {} };
let drawnKey = "";
let pollTimer = null;
let watchedJobId = null;

/* ------------------------------------------------------------------ helpers */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function plural(count, word) {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

function formatBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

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

function cap(word) {
  const text = String(word || "");
  return text ? text[0].toUpperCase() + text.slice(1) : text;
}

function notifyError(error) {
  hooks.toast(error?.message ? error.message : String(error), "error");
}

function chip(text, className = "") {
  return el("span", `chip ${className}`.trim(), text);
}

function statusLine(status) {
  if (!status) return "checking town engine…";
  if (!status.available) return `not connected — ${status.reason || "engine not found"}`;
  const pieces = [
    `Blender ${status.blender_ready ? "ok" : "missing"}`,
    `FFmpeg ${status.ffmpeg_ready ? "ok" : "missing"}`,
  ];
  if (!status.python_ready) pieces.push("Python packages missing");
  if (status.cpu_limit) pieces.push(`CPU ${status.cpu_limit}/${status.cpu_total} cores`);
  return `connected · ${pieces.join(" · ")} · ${plural(status.clips_count || 0, "clip")}`;
}

/* ---------------------------------------------------------------- rendering */

export function renderTown(current) {
  const status = current.townStatus;
  const statusHost = $("town-engine-status");
  if (statusHost) {
    statusHost.textContent = statusLine(status);
    statusHost.title = status?.root
      ? `${status.root}\nPython: ${status.python || "not found"}`
      : status?.reason || "";
  }

  const storyHost = $("town-story-list");
  if (storyHost) {
    storyHost.replaceChildren();
    if (!status) {
      storyHost.append(el("p", "empty", "Checking the town engine…"));
    } else if (!status.available) {
      storyHost.append(el("p", "empty", status.reason || "Town engine not available."));
    } else if (!(current.townStories || []).length) {
      storyHost.append(el("p", "empty", "No town stories yet. Create one on the left."));
    } else {
      const fragment = document.createDocumentFragment();
      for (const story of current.townStories) {
        fragment.append(storyRow(story, current.townSelectedName, current.townJob));
      }
      storyHost.append(fragment);
    }
  }

  const detailHost = $("town-detail");
  if (detailHost) {
    if (!current.townSelected) {
      if (drawnKey !== "") {
        detailHost.replaceChildren(
          el("p", "empty", "Pick a town story to see its video, narration, plan and engine jobs."),
        );
        drawnKey = "";
      }
    } else {
      const key = `${current.townSelected.name}:${current.townRevision}`;
      if (drawnKey !== key) {
        drawDetail(current.townSelected, current);
        drawnKey = key;
      }
    }
  }

  applyTownBusy(Boolean(current.townJob && current.townJob.active));
  if (current.townSelected) {
    const job =
      current.townJob && current.townJob.story === current.townSelected.name
        ? current.townJob
        : null;
    paintJob(job);
  }
}

function storyRow(story, selectedName, activeJob) {
  const row = el("button", `town-row${story.name === selectedName ? " active" : ""}`);
  row.type = "button";
  row.dataset.townStory = story.name;

  const top = el("span", "town-row-top");
  top.append(el("span", "town-row-title", story.title || story.name));
  top.append(chip(story.managed ? "studio" : "engine", story.managed ? "accent" : ""));

  const sub = el(
    "span",
    "town-row-sub",
    `${story.name} · ${plural(story.words || 0, "word")} · ${plural(story.beats || 0, "beat")}`,
  );

  const tags = el("span", "town-row-tags");
  if (!story.staged) tags.append(chip("starter", "warn"));
  if (story.has_voice) {
    tags.append(chip(story.voice_stale ? "voice stale" : "voice", story.voice_stale ? "warn" : "ok"));
  }
  if (story.has_video) {
    const kind = story.video_kind === "final" ? "final" : story.video_kind === "preview" ? "preview" : "video";
    tags.append(
      chip(story.video_stale ? `${kind} stale` : kind, story.video_stale ? "warn" : "ok"),
    );
  }
  if (story.check) {
    tags.append(
      story.check.ok
        ? chip("check ok", "ok")
        : chip(`check: ${story.check.problems ?? "?"} issue${story.check.problems === 1 ? "" : "s"}`, "bad"),
    );
  }
  if (activeJob && activeJob.story === story.name && activeJob.active) {
    tags.append(chip(`running ${activeJob.action}`, "accent"));
  }
  if (!tags.childElementCount) tags.append(chip("no job yet"));

  row.append(top, sub, tags);
  return row;
}

function drawDetail(detail, current) {
  const host = $("town-detail");
  if (!host) return;
  const fragment = document.createDocumentFragment();

  // Header
  const head = el("div", "town-detail-head");
  const heading = el("div", "town-heading");
  heading.append(el("h3", "", detail.title || detail.name));
  const summaryBits = [
    detail.name,
    `${plural(detail.words || 0, "word")}`,
    `${plural(detail.beats || 0, "beat")}`,
    detail.duration ? `${detail.duration.toFixed(1)}s` : null,
    (detail.sets || []).join(", ") || null,
  ].filter(Boolean);
  heading.append(el("p", "hint", summaryBits.join(" · ")));
  head.append(heading);
  if (detail.managed) {
    const remove = el("button", "ghost danger", "Remove");
    remove.type = "button";
    remove.dataset.townAction = "remove";
    remove.title = "Move this Studio story to town_trash (not permanent deletion)";
    head.append(remove);
  }
  fragment.append(head);

  // Status chips
  const badges = el("div", "town-row-tags town-badges");
  badges.append(chip(detail.managed ? "created in studio" : "town engine clip", detail.managed ? "accent" : ""));
  if (!detail.staged) badges.append(chip("starter plan", "warn"));
  if (detail.has_voice) {
    badges.append(chip(detail.voice_stale ? "voice stale" : "voice ready", detail.voice_stale ? "warn" : "ok"));
  } else {
    badges.append(chip("no voice", ""));
  }
  if (detail.check) {
    badges.append(
      detail.check.ok
        ? chip("check passed", "ok")
        : chip(`check: ${detail.check.problems ?? "?"} problem${detail.check.problems === 1 ? "" : "s"}`, "bad"),
    );
  }
  if (detail.has_video) {
    const kind = detail.video_kind === "partial" ? "partial preview" : detail.video_kind;
    badges.append(chip(`${kind}${detail.video_stale ? " (stale)" : ""}`, detail.video_stale ? "warn" : "ok"));
  }
  badges.append(chip(`updated ${formatDate(detail.updated_at)}`, ""));
  fragment.append(badges);

  // Video
  if (detail.video_file && detail.video_url) {
    const videoArtifact = (detail.artifacts || []).find((a) => a.name === detail.video_file);
    const version = encodeURIComponent(videoArtifact?.updated_at || detail.updated_at || "1");
    const watch = el("div", "town-video");
    const video = el("video", "town-player");
    video.controls = true;
    video.preload = "metadata";
    video.playsInline = true;
    video.src = `${detail.video_url}?v=${version}`;
    watch.append(video);

    const caption = el("div", "town-video-caption");
    const kind = detail.video_kind === "final" ? "Final 1080×1920" : detail.video_kind === "preview" ? "Quick preview" : "Video";
    caption.append(
      el(
        "span",
        "hint",
        `${kind} · ${detail.video_file} · ${formatBytes(detail.video_bytes)}${detail.video_stale ? " · older than script/plan" : ""}`,
      ),
    );
    const open = el("a", "town-link", "Open video ↗");
    open.href = detail.video_url;
    open.target = "_blank";
    open.rel = "noopener";
    caption.append(open);
    watch.append(caption);
    fragment.append(watch);
  }

  // Contact sheets
  if ((detail.sheets || []).length) {
    const sheets = el("details", "town-sheets");
    sheets.open = detail.sheets.length <= 2;
    sheets.append(el("summary", "", `Contact sheets (${detail.sheets.length})`));
    const grid = el("div", "town-sheet-grid");
    for (const sheet of detail.sheets) {
      const link = el("a", "town-sheet-link");
      link.href = sheet.url;
      link.target = "_blank";
      link.rel = "noopener";
      const img = el("img", "town-sheet");
      img.loading = "lazy";
      img.alt = `${detail.title || detail.name}: ${sheet.name}`;
      img.src = `${sheet.url}?v=${encodeURIComponent(sheet.updated_at || "1")}`;
      link.append(img);
      grid.append(link);
    }
    sheets.append(grid);
    fragment.append(sheets);
  }

  // Script editor
  const scriptSection = el("section", "town-editor");
  const scriptLabel = el("label", "town-label", "Narration · script.txt");
  scriptLabel.htmlFor = "town-script-editor";
  const scriptArea = el("textarea", "town-textarea");
  scriptArea.id = "town-script-editor";
  scriptArea.spellcheck = true;
  scriptArea.value = detail.script || "";
  const scriptRow = el("div", "row wrap");
  const saveScript = el("button", "", "Save script");
  saveScript.type = "button";
  saveScript.dataset.townAction = "save-script";
  scriptRow.append(saveScript, el("span", "hint", "Voice and Check should be re-run after edits."));
  scriptSection.append(scriptLabel, scriptArea, scriptRow);
  fragment.append(scriptSection);

  // Plan editor
  const planDetails = el("details", "town-plan-details");
  planDetails.open = (detail.beats || 0) <= 6;
  planDetails.append(el("summary", "", `Staging plan · plan.json (${plural(detail.beats || 0, "beat")})`));
  const planArea = el("textarea", "town-textarea town-plan-editor");
  planArea.id = "town-plan-editor";
  planArea.spellcheck = false;
  planArea.value = detail.plan ? JSON.stringify(detail.plan, null, 2) : "";
  const planRow = el("div", "row wrap");
  const savePlan = el("button", "", "Save plan");
  savePlan.type = "button";
  savePlan.dataset.townAction = "save-plan";
  planRow.append(
    savePlan,
    el("span", "hint", "Edit staging here when check lists PICTURE, HOOK or camera problems."),
  );
  planDetails.append(planArea, planRow);
  fragment.append(planDetails);

  // Run bar
  const run = el("section", "town-run");
  const targetField = el("label", "field narrow town-target");
  targetField.append(document.createTextNode("Target seconds"));
  const targetInput = el("input");
  targetInput.id = "town-run-target";
  targetInput.type = "number";
  targetInput.min = "10";
  targetInput.max = "180";
  targetInput.step = "1";
  targetInput.value = String(Math.round(Number(detail.target_seconds) || 60));
  targetField.append(targetInput);
  run.append(targetField);

  for (const [action, label, title] of [
    ["check", "Check", "Stage every beat without rendering and list problems"],
    ["voice", "Voice", "Make narration and word timings for the target length"],
    ["preview", "Preview", "Quick 540×960 render with contact sheets"],
    ["final", "Final", "Full 1080×1920 render (can take 5–30 minutes)"],
    ["post", "Post", "Redo grade, captions and sound mix only"],
  ]) {
    const button = el("button", action === "check" ? "primary" : "", label);
    button.type = "button";
    button.dataset.townAction = action;
    button.title = title;
    run.append(button);
  }
  fragment.append(run);

  // Job panel
  const job = el("section", "town-job");
  const jobHead = el("div", "town-job-head");
  jobHead.append(el("span", "town-label", "Engine job"));
  const stateLabel = el("strong", "town-job-state", "No job yet");
  stateLabel.id = "town-job-state";
  jobHead.append(stateLabel);
  job.append(jobHead);
  const pre = el("pre", "town-job-log", "Launch Check, Voice, Preview, Final or Post to see live output here.");
  pre.id = "town-job-log";
  job.append(pre);
  const cancel = el("button", "ghost danger", "Cancel job");
  cancel.type = "button";
  cancel.id = "town-cancel-job";
  cancel.dataset.townAction = "cancel";
  cancel.hidden = true;
  job.append(cancel);
  fragment.append(job);

  host.replaceChildren(fragment);

  // A freshly drawn detail needs its live job state written after the controls exist.
  const activeJob = current.townJob && current.townJob.story === detail.name ? current.townJob : null;
  if (!activeJob) paintJob(detail.last_job || null);
}

/* ------------------------------------------------------------- job painting */

function paintJob(job) {
  const label = $("town-job-state");
  const log = $("town-job-log");
  const cancel = $("town-cancel-job");
  if (!label || !log) return;

  if (!job) {
    label.textContent = "No job yet";
    label.className = "town-job-state";
    log.textContent = "Launch Check, Voice, Preview, Final or Post to see live output here.";
    if (cancel) cancel.hidden = true;
    return;
  }

  const bits = [cap(job.action), job.status || "unknown"];
  if (job.duration !== null && job.duration !== undefined) bits.push(`${Number(job.duration).toFixed(1)}s`);
  if (job.summary) bits.push(job.summary);
  label.textContent = bits.join(" · ");
  label.className = `town-job-state ${job.status || ""}`.trim();

  const text = job.output || (job.active ? "Starting…" : job.error || "(no output)");
  log.textContent = text;
  log.scrollTop = log.scrollHeight;
  if (cancel) {
    cancel.hidden = !job.active;
    cancel.disabled = false;
    cancel.textContent = "Cancel job";
  }
}

function applyTownBusy(jobActive) {
  const available = Boolean(state.townStatus && state.townStatus.available);
  const busy = Boolean(state.townBusy);
  for (const id of ["town-create", "town-create-json"]) {
    const button = $(id);
    if (button) button.disabled = !available || busy || jobActive;
  }
  const detailHost = $("town-detail");
  if (detailHost) {
    for (const button of detailHost.querySelectorAll("button[data-town-action]")) {
      if (button.dataset.townAction === "cancel") continue;
      button.disabled = !available || busy || jobActive;
    }
    for (const area of detailHost.querySelectorAll("textarea")) {
      area.readOnly = !available || jobActive;
    }
    const target = $("town-run-target");
    if (target) target.disabled = !available || jobActive;
  }
  const cancel = $("town-cancel-job");
  if (cancel) cancel.hidden = !jobActive;
}

/* ------------------------------------------------------------------ actions */

function stopPolling() {
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = null;
  watchedJobId = null;
}

function startPolling(jobId) {
  stopPolling();
  watchedJobId = jobId;
  const tick = async () => {
    if (watchedJobId !== jobId) return;
    let job;
    try {
      job = await api.townJob(jobId);
    } catch (error) {
      if (watchedJobId !== jobId) return;
      pollTimer = setTimeout(tick, 2000);
      return;
    }
    if (watchedJobId !== jobId) return;
    if (state.townSelectedName === job.story) paintJob(job);
    if (job.active) {
      pollTimer = setTimeout(tick, 900);
    } else {
      watchedJobId = null;
      pollTimer = null;
      await finishJob(job);
    }
  };
  pollTimer = setTimeout(tick, 500);
}

async function finishJob(job) {
  setState({ townJob: job });
  const ok = job.status === "succeeded";
  const detail = job.summary ? ` · ${job.summary}` : "";
  hooks.toast(
    ok ? `${cap(job.action)} finished${detail}.` : `${cap(job.action)} ${job.status}${detail}.`,
    ok ? "ok" : "error",
  );
  await refreshTownList();
  if (state.townSelectedName === job.story) {
    try {
      const fresh = await api.townStory(job.story);
      drawnKey = "";
      setState({
        townSelected: fresh,
        townRevision: (state.townRevision || 0) + 1,
        townJob: job,
      });
    } catch (error) {
      notifyError(error);
    }
  }
}

export async function selectTownStory(name) {
  if (state.townJob && state.townJob.active && state.townJob.story !== name) {
    hooks.toast(
      `A ${state.townJob.action} job is still running for "${state.townJob.story}". Cancel it or wait for it to finish before switching stories.`,
      "error",
    );
    return;
  }
  try {
    const detail = await api.townStory(name);
    const active = detail.active_job || null;
    const job = active || detail.last_job || null;
    drawnKey = "";
    setState({
      townSelected: detail,
      townSelectedName: name,
      townRevision: (state.townRevision || 0) + 1,
      townJob: job,
    });
    if (active) startPolling(active.id);
  } catch (error) {
    notifyError(error);
  }
}

export async function refreshTownList({ selectFirst = false, quiet = false } = {}) {
  let status;
  try {
    status = await api.townStatus();
  } catch (error) {
    setState({
      townStatus: { available: false, reason: error?.message || "API unreachable" },
      townStories: [],
    });
    if (!quiet) notifyError(error);
    return;
  }

  let stories = [];
  if (status.available) {
    try {
      const data = await api.townStories();
      stories = data.items || [];
    } catch (error) {
      if (!quiet) notifyError(error);
    }
  }
  const patch = { townStatus: status, townStories: stories };
  const selectedGone =
    !status.available ||
    (state.townSelectedName && !stories.some((story) => story.name === state.townSelectedName));
  if (selectedGone) {
    patch.townSelected = null;
    patch.townSelectedName = null;
    patch.townJob = null;
  }
  setState(patch);

  if (selectFirst && !state.townSelectedName && stories.length && !(state.townJob && state.townJob.active)) {
    await selectTownStory(stories[0].name);
  }
}

async function createStory(payload, successMessage) {
  if (!state.townStatus?.available) {
    hooks.toast("Town engine is not connected yet.", "error");
    return;
  }
  if (state.townJob && state.townJob.active) {
    hooks.toast("A town job is running. Wait for it to finish before creating another story.", "error");
    return;
  }
  setState({ townBusy: true });
  try {
    const created = await api.townCreate(payload);
    setState({ townBusy: false });
    hooks.toast(successMessage || `Created "${created.title}" (${created.name}).`, "ok");
    drawnKey = "";
    await refreshTownList({ quiet: true });
    setState({
      townSelected: created,
      townSelectedName: created.name,
      townRevision: (state.townRevision || 0) + 1,
      townJob: null,
    });
  } catch (error) {
    setState({ townBusy: false });
    notifyError(error);
  }
}

function targetSeconds() {
  const raw = Number($("town-run-target")?.value ?? $("town-target")?.value ?? 60);
  if (!Number.isFinite(raw) || raw < 10 || raw > 180) {
    hooks.toast("Target length must be between 10 and 180 seconds.", "error");
    return null;
  }
  return Math.round(raw);
}

async function createFromText() {
  const title = ($("town-title")?.value || "").trim();
  const script = ($("town-script")?.value || "").trim();
  if (!title) {
    hooks.toast("Give the new town story a title.", "error");
    $("town-title")?.focus();
    return;
  }
  if (script.length < 20) {
    hooks.toast("Write at least a couple of sentences for the story.", "error");
    $("town-script")?.focus();
    return;
  }
  const target = Number($("town-target")?.value || 60);
  if (!Number.isFinite(target) || target < 10 || target > 180) {
    hooks.toast("Target length must be between 10 and 180 seconds.", "error");
    return;
  }
  await createStory({ title, script, target_seconds: Math.round(target) });
  if (state.townSelectedName) {
    $("town-title").value = "";
    $("town-script").value = "";
  }
}

async function createFromScriptJson() {
  if (!state.script) {
    hooks.toast("Load or draft a Script JSON first, then press Create from Script JSON.", "error");
    return;
  }
  const target = Number($("town-target")?.value || 60);
  if (!Number.isFinite(target) || target < 10 || target > 180) {
    hooks.toast("Target length must be between 10 and 180 seconds.", "error");
    return;
  }
  await createStory(
    { roblox_script: state.script, target_seconds: Math.round(target) },
    "Created a town starter from your Script JSON. Run Check to see what still needs staging.",
  );
}

async function saveTownScript() {
  const detail = state.townSelected;
  if (!detail) return;
  const text = ($("town-script-editor")?.value || "").trim();
  if (text.length < 20) {
    hooks.toast("The narration needs at least 20 characters.", "error");
    return;
  }
  setState({ townBusy: true });
  try {
    const fresh = await api.townSaveScript(detail.name, text);
    drawnKey = "";
    setState({
      townBusy: false,
      townSelected: fresh,
      townRevision: (state.townRevision || 0) + 1,
    });
    hooks.toast("Narration saved. Re-run Voice and Check.", "ok");
    await refreshTownList({ quiet: true });
  } catch (error) {
    setState({ townBusy: false });
    notifyError(error);
  }
}

async function saveTownPlan() {
  const detail = state.townSelected;
  if (!detail) return;
  let plan;
  try {
    plan = JSON.parse($("town-plan-editor")?.value || "");
  } catch (error) {
    hooks.toast(`Staging plan is not valid JSON: ${error.message}`, "error");
    return;
  }
  if (!plan || typeof plan !== "object" || Array.isArray(plan)) {
    hooks.toast("Staging plan must be a JSON object with cast and beats.", "error");
    return;
  }
  setState({ townBusy: true });
  try {
    const fresh = await api.townSavePlan(detail.name, plan);
    drawnKey = "";
    setState({
      townBusy: false,
      townSelected: fresh,
      townRevision: (state.townRevision || 0) + 1,
    });
    hooks.toast("Staging plan saved. Run Check, then Preview.", "ok");
    await refreshTownList({ quiet: true });
  } catch (error) {
    setState({ townBusy: false });
    notifyError(error);
  }
}

async function startTownJob(action) {
  const detail = state.townSelected;
  if (!detail) return;
  if (state.townJob && state.townJob.active) return;
  if (action === "final") {
    const go = window.confirm(
      "Render the full 1080×1920 final video now? This can take 5–30 minutes, and replaces the current out.mp4.",
    );
    if (!go) return;
  }
  const payload = { action };
  if (action === "voice") {
    const target = targetSeconds();
    if (target === null) return;
    payload.target_seconds = target;
  }
  setState({ townBusy: true });
  try {
    const job = await api.townStartJob(detail.name, payload.action, payload.target_seconds);
    setState({ townBusy: false, townJob: job });
    paintJob(job);
    applyTownBusy(true);
    startPolling(job.id);
  } catch (error) {
    setState({ townBusy: false });
    notifyError(error);
  }
}

async function cancelTownJob() {
  const job = state.townJob;
  if (!job || !job.active) return;
  try {
    await api.townCancelJob(job.id);
    const button = $("town-cancel-job");
    if (button) {
      button.disabled = true;
      button.textContent = "Cancelling…";
    }
    hooks.toast("Stopping the job…", "ok");
  } catch (error) {
    notifyError(error);
  }
}

async function removeTownStory() {
  const detail = state.townSelected;
  if (!detail || !detail.managed) return;
  const go = window.confirm(
    `Remove "${detail.title || detail.name}" from Studio? Its folder is moved to storage/data/town_trash (you can recover it there).`,
  );
  if (!go) return;
  setState({ townBusy: true });
  try {
    await api.townDelete(detail.name);
    stopPolling();
    setState({
      townBusy: false,
      townSelected: null,
      townSelectedName: null,
      townJob: null,
    });
    hooks.toast("Story moved to town_trash.", "ok");
    await refreshTownList({ selectFirst: true, quiet: true });
  } catch (error) {
    setState({ townBusy: false });
    notifyError(error);
  }
}

async function runDetailAction(action) {
  switch (action) {
    case "save-script":
      await saveTownScript();
      break;
    case "save-plan":
      await saveTownPlan();
      break;
    case "remove":
      await removeTownStory();
      break;
    case "check":
    case "voice":
    case "preview":
    case "final":
    case "post":
      await startTownJob(action);
      break;
    default:
      break;
  }
}

/* --------------------------------------------------------------------- wiring */

export function initTown({ toast } = {}) {
  if (toast) hooks.toast = toast;
  $("town-create")?.addEventListener("click", () => void createFromText());
  $("town-create-json")?.addEventListener("click", () => void createFromScriptJson());
  $("town-refresh")?.addEventListener("click", () => void refreshTownList());
  $("town-story-list")?.addEventListener("click", (event) => {
    const row = event.target.closest("[data-town-story]");
    if (row) void selectTownStory(row.dataset.townStory);
  });
  $("town-detail")?.addEventListener("click", (event) => {
    if (event.target.closest("#town-cancel-job")) {
      void cancelTownJob();
      return;
    }
    const button = event.target.closest("button[data-town-action]");
    if (button) void runDetailAction(button.dataset.townAction);
  });
  void refreshTownList({ selectFirst: true, quiet: true });
}
