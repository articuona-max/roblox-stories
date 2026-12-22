const BASE = "/api";

export class ApiError extends Error {
  constructor(message, status = 0, detail = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function describe(detail, status) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        const where = Array.isArray(item?.loc) ? item.loc.slice(1).join(".") : "";
        return where ? `${where}: ${item?.msg ?? "invalid"}` : (item?.msg ?? "invalid");
      })
      .join("; ");
  }
  if (detail && typeof detail === "object") {
    if (Array.isArray(detail.errors)) return detail.errors.join("; ");
    if (detail.msg) return detail.msg;
    return JSON.stringify(detail);
  }
  return `Request failed (${status})`;
}

async function request(path, { method = "GET", body } = {}) {
  let response;
  try {
    response = await fetch(`${BASE}${path}`, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch (error) {
    throw new ApiError(
      "Cannot reach the API. Start it with `.venv/bin/uvicorn api.main:app --reload`.",
      0,
    );
  }

  const raw = await response.text();
  let data = null;
  if (raw) {
    try {
      data = JSON.parse(raw);
    } catch {
      data = raw;
    }
  }

  if (!response.ok) {
    const detail = data && typeof data === "object" ? data.detail ?? data : data;
    throw new ApiError(describe(detail, response.status), response.status, detail);
  }
  return data;
}

export const api = {
  health: () => request("/health"),
  transcript: ({ url, languages, retries }) =>
    request("/transcripts", { method: "POST", body: { url, languages, retries } }),
  draft: (transcript, maxWords = 125) =>
    request("/drafts", { method: "POST", body: { transcript, max_words: maxWords } }),
  validate: (script) => request("/validate", { method: "POST", body: script }),
  loadScript: () => request("/script"),
  saveScript: (script, { force = false, videoId = null } = {}) => {
    const params = new URLSearchParams();
    if (force) params.set("force", "true");
    if (videoId) params.set("video_id", videoId);
    const query = params.toString();
    return request(`/script${query ? `?${query}` : ""}`, { method: "PUT", body: script });
  },
  videos: () => request("/videos"),
  video: (videoId) => request(`/videos/${encodeURIComponent(videoId)}`),
  deleteVideo: (videoId) =>
    request(`/videos/${encodeURIComponent(videoId)}`, { method: "DELETE" }),
  script: (scriptPk) => request(`/scripts/${scriptPk}`),
  // Town Stories (town-story-engine bridge)
  townStatus: () => request("/town/status"),
  townCast: () => request("/town/cast"),
  townStories: () => request("/town/stories"),
  townStory: (name) => request(`/town/stories/${encodeURIComponent(name)}`),
  townCreate: (payload) => request("/town/stories", { method: "POST", body: payload }),
  townSaveScript: (name, text) =>
    request(`/town/stories/${encodeURIComponent(name)}/script`, {
      method: "PUT",
      body: { text },
    }),
  townSavePlan: (name, plan) =>
    request(`/town/stories/${encodeURIComponent(name)}/plan`, {
      method: "PUT",
      body: { plan },
    }),
  townDelete: (name) =>
    request(`/town/stories/${encodeURIComponent(name)}`, { method: "DELETE" }),
  townStartJob: (name, action, targetSeconds = undefined) => {
    const body = { action };
    if (targetSeconds !== undefined && targetSeconds !== null) {
      body.target_seconds = targetSeconds;
    }
    return request(`/town/stories/${encodeURIComponent(name)}/jobs`, {
      method: "POST",
      body,
    });
  },
  townJob: (jobId) => request(`/town/jobs/${encodeURIComponent(jobId)}`),
  townCancelJob: (jobId) =>
    request(`/town/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }),
};
