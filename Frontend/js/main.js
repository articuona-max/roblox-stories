import { api, ApiError } from "./api.js";
import { setState, state, subscribe } from "./state.js";
import { render, setHealth, status, toast } from "./render.js";
import { initTown } from "./town.js";

const $ = (id) => document.getElementById(id);

let parseTimer = null;

/* ---------------------------------------------------------------- helpers */

function parseEditor() {
  const raw = $("script-json").value.trim();
  if (!raw) return { script: null, error: "Script is empty." };
  try {
    const script = JSON.parse(raw);
    if (!script || typeof script !== "object" || Array.isArray(script)) {
      return { script: null, error: "Script must be a JSON object." };
    }
    return { script, error: null };
  } catch (error) {
    return { script: null, error: `Invalid JSON: ${error.message}` };
  }
}

function useScript(script, { validate = false, quiet = false } = {}) {
  $("script-json").value = JSON.stringify(script, null, 2);
  setState({ script, validated: false, issues: [] });
  if (validate) void validateCurrent({ quiet });
}

function handle(error) {
  if (error instanceof ApiError && Array.isArray(error.detail)) {
    const issues = error.detail.map((item) => {
      const where = Array.isArray(item.loc) ? item.loc.slice(1).join(".") : "script";
      return `${where}: ${item.msg}`;
    });
    setState({ validated: true, issues });
  }
  toast(error instanceof ApiError ? error.message : String(error), "error");
}

/* ---------------------------------------------------------------- actions */

async function checkHealth() {
  try {
    const data = await api.health();
    setHealth(`api ok · yt-dlp ${data.yt_dlp ?? "missing"}`, "ok");
    $("health").title = data.script_path;
  } catch {
    setHealth("api offline", "bad");
  }
}

async function refreshLibrary() {
  try {
    const data = await api.videos();
    setState({ videos: data.items || [] });
  } catch {
    // A library refresh is best-effort; the fetch/save actions report errors.
  }
}

async function selectVideo(videoId) {
  try {
    const detail = await api.video(videoId);
    setState({ library: detail, videoId });
  } catch (error) {
    handle(error);
  }
}

async function loadLibraryScript(scriptPk) {
  try {
    const record = await api.script(scriptPk);
    useScript(record.script, { validate: true });
    toast(`Loaded v${record.version} of "${record.title}".`, "ok");
  } catch (error) {
    handle(error);
  }
}

async function forgetSelectedVideo() {
  if (!state.videoId) return;
  const forgotten = state.videoId;
  setState({ busy: true });
  try {
    await api.deleteVideo(forgotten);
    const patch = { library: null, videoId: null, busy: false };
    if (state.transcript && state.transcript.video_id === forgotten) {
      patch.transcript = null;
      patch.transactions = null;
    }
    setState(patch);
    await refreshLibrary();
    toast("Video removed from the library.", "ok");
  } catch (error) {
    setState({ busy: false });
    handle(error);
  }
}

async function fetchTranscript(event) {
  event?.preventDefault();
  const url = $("url").value.trim();
  if (!url) {
    toast("Paste a YouTube URL first.", "error");
    $("url").focus();
    return;
  }

  const languages = $("languages")
    .value.split(",")
    .map((value) => value.trim())
    .filter(Boolean);
  const retries = Math.min(6, Math.max(1, Number($("retries").value) || 3));

  setState({ busy: true });
  status("Fetching transcript and captions…");
  try {
    const data = await api.transcript({ url, languages, retries });
    setState({
      transcript: data.transcript,
      transactions: data.transactions,
      draft: data.draft,
      videoId: data.transcript.video_id,
      busy: false,
    });
    status("");
    if (!$("script-json").value.trim()) {
      useScript(data.draft, { validate: true, quiet: true });
    }
    toast(`Transcript ready · ${data.transcript.word_count} words · tracked`, "ok");
    await refreshLibrary();
    await selectVideo(data.transcript.video_id);
  } catch (error) {
    setState({ busy: false });
    status(error.message, "error");
    handle(error);
  }
}

async function draftScenes() {
  if (!state.transcript) return;
  setState({ busy: true });
  try {
    const draft = await api.draft(state.transcript);
    useScript(draft, { validate: true });
    toast(`Drafted ${draft.scenes.length} scenes`, "ok");
  } catch (error) {
    handle(error);
  } finally {
    setState({ busy: false });
  }
}

async function validateCurrent({ quiet = false } = {}) {
  const { script, error } = parseEditor();
  if (error) {
    setState({ script: null, validated: true, issues: [error] });
    if (!quiet) toast(error, "error");
    return;
  }

  setState({ busy: true });
  try {
    const result = await api.validate(script);
    setState({ script, validated: true, issues: result.errors, busy: false });
    if (!quiet) {
      const count = result.errors.length;
      toast(
        result.ok ? "All rules pass." : `${count} issue${count === 1 ? "" : "s"} found.`,
        result.ok ? "ok" : "error",
      );
    }
  } catch (error) {
    setState({ busy: false });
    handle(error);
  }
}

async function saveScript(force = false) {
  const { script, error } = parseEditor();
  if (error) {
    toast(error, "error");
    return;
  }

  setState({ busy: true });
  try {
    const result = await api.saveScript(script, { force, videoId: state.videoId });
    setState({
      script,
      validated: true,
      issues: result.errors,
      videoId: result.video_id || state.videoId,
      busy: false,
    });
    const where = result.video_id ? ` · ${result.video_id}` : " · standalone";
    toast(`Saved ${result.stats.words} words · v${result.version}${where}`, "ok");
    await refreshLibrary();
    if (state.videoId) await selectVideo(state.videoId);
  } catch (error) {
    setState({ busy: false });
    if (error instanceof ApiError && error.status === 422 && Array.isArray(error.detail?.errors)) {
      setState({ validated: true, issues: error.detail.errors });
      toast("Fix the issues, or Shift-click Save to force.", "error");
      return;
    }
    handle(error);
  }
}

async function loadSaved() {
  setState({ busy: true });
  try {
    const script = await api.loadScript();
    useScript(script, { validate: true });
    toast("Loaded saved script.", "ok");
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      toast("No saved script yet.", "error");
    } else {
      handle(error);
    }
  } finally {
    setState({ busy: false });
  }
}

async function copyText() {
  if (!state.transcript) return;
  try {
    await navigator.clipboard.writeText(state.transcript.text);
    toast("Transcript copied.", "ok");
  } catch {
    toast("Clipboard blocked by the browser.", "error");
  }
}

function onEditorInput() {
  clearTimeout(parseTimer);
  parseTimer = setTimeout(() => {
    const { script, error } = parseEditor();
    if (error) {
      setState({ script: null, validated: true, issues: [error] });
      return;
    }
    setState({ script, validated: false, issues: [] });
  }, 300);
}

/* ------------------------------------------------------------------- boot */

function wire() {
  $("fetch-form").addEventListener("submit", fetchTranscript);
  $("draft").addEventListener("click", draftScenes);
  $("validate").addEventListener("click", () => validateCurrent());
  $("save").addEventListener("click", (event) => saveScript(event.shiftKey));
  $("load").addEventListener("click", loadSaved);
  $("copy").addEventListener("click", copyText);
  $("script-json").addEventListener("input", onEditorInput);
  $("script-json").addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      validateCurrent();
    }
  });
  $("library-list").addEventListener("click", (event) => {
    const row = event.target.closest("[data-video-id]");
    if (row) void selectVideo(row.dataset.videoId);
  });
  $("library-detail").addEventListener("click", (event) => {
    const scriptButton = event.target.closest("[data-script-pk]");
    if (scriptButton) {
      void loadLibraryScript(Number(scriptButton.dataset.scriptPk));
      return;
    }
    const action = event.target.closest("[data-action]");
    if (action?.dataset.action === "forget") void forgetSelectedVideo();
  });
}

async function boot() {
  subscribe(render);
  wire();
  initTown({ toast });
  await checkHealth();

  try {
    const script = await api.loadScript();
    useScript(script, { validate: true, quiet: true });
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 404)) handle(error);
  }
  await refreshLibrary();
}

void boot();
