const API_BASE = import.meta.env.VITE_API_BASE || 'http://127.0.0.1:8000';

async function request(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const errBody = await res.json();
      detail = errBody.detail || JSON.stringify(errBody);
    } catch {
      // ignore parse errors
    }
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  analyze: (projectId) =>
    request('/analyze', {
      method: 'POST',
      body: JSON.stringify({ project_id: projectId }),
    }),

  getGraph: (projectId) => request(`/graph/${encodeURIComponent(projectId)}`),

  cluster: (projectId, resolution) =>
    request('/cluster', {
      method: 'POST',
      body: JSON.stringify({ project_id: projectId, resolution }),
    }),

  recommend: (projectId, resolution) =>
    request('/recommend', {
      method: 'POST',
      body: JSON.stringify({ project_id: projectId, resolution }),
    }),

  simulate: ({
    projectId,
    baselineResolution = 1.0,
    merges = [],
    classMoves = {},
    applyToGraph = false,
  }) =>
    request('/simulate', {
      method: 'POST',
      body: JSON.stringify({
        project_id: projectId,
        baseline_resolution: baselineResolution,
        merges,
        class_moves: classMoves,
        apply_to_graph: applyToGraph,
      }),
    }),

  listDecisions: (projectId) =>
    request(`/decisions/${encodeURIComponent(projectId)}`),

  saveDecision: (payload) =>
    request('/decisions', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};