const listeners = new Set();

export const state = {
  transcript: null,
  draft: null,
  script: null,
  transactions: null,
  issues: [],
  validated: false,
  busy: false,
  // Library (SQLite-backed tracking)
  videos: [],
  library: null,
  videoId: null,
  // Town Stories (town-story-engine bridge)
  townStatus: null,
  townStories: [],
  townSelected: null,
  townSelectedName: null,
  townRevision: 0,
  townJob: null,
  townBusy: false,
};

export function setState(patch) {
  Object.assign(state, patch);
  for (const listener of listeners) listener(state);
}

export function subscribe(listener) {
  listeners.add(listener);
  listener(state);
  return () => listeners.delete(listener);
}
