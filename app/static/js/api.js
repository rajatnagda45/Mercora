/* HTTP API layer — all network calls go through here */

import { readSSE } from './stream.js';
import { COLD_START_TIMEOUT_MS, COLD_START_MSG } from './constants.js';

/**
 * POST /chat (or /chat/stream for SSE).
 * @param {object} body
 * @param {object} headers
 * @param {function} onStep   - called with a step label string
 * @param {function} onToken  - called with a streaming text chunk
 * @returns {{ ok: boolean, status: number, data: object }}
 */
export async function postChat(body, headers, onStep, onToken) {
  let coldStartTimer = setTimeout(
    () => onStep?.(COLD_START_MSG),
    COLD_START_TIMEOUT_MS,
  );

  const cancelColdStart = () => clearTimeout(coldStartTimer);

  try {
    const res = await fetch('/chat/stream', {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
    });

    if (!res.ok) {
      cancelColdStart();
      return { ok: false, status: res.status, data: await res.json().catch(() => ({})) };
    }

    const ct = res.headers.get('content-type') || '';
    if (res.body && ct.startsWith('text/event-stream')) {
      const result = await readSSE(res, {
        onStep,
        onToken,
        onColdStart: cancelColdStart,
      });
      cancelColdStart();
      if (result) return { ok: result.ok, status: result.ok ? 200 : 500, data: result.data };
      return {
        ok: false,
        status: 500,
        data: { detail: 'Connection closed early. Please try again.' },
      };
    }
  } catch (_) {
    cancelColdStart();
    // fall through to non-SSE path
  }

  cancelColdStart();
  // Fallback: plain JSON /chat endpoint
  try {
    const res = await fetch('/chat', {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
    });
    return { ok: res.ok, status: res.status, data: await res.json().catch(() => ({})) };
  } catch (err) {
    return { ok: false, status: 0, data: { detail: err.message, _network: true } };
  }
}

/**
 * POST /api/feedback — fire-and-forget, never throws.
 */
export async function submitFeedback(runId, score, authHeader) {
  try {
    await fetch('/api/feedback', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(authHeader ? { Authorization: authHeader } : {}),
      },
      body: JSON.stringify({ run_id: runId, score }),
    });
  } catch (_) {}
}

/**
 * GET /messages/:sessionId — load prior conversation history.
 */
export async function fetchHistory(sessionId, authHeader) {
  const headers = {};
  if (authHeader) headers.Authorization = authHeader;
  const res = await fetch(`/messages/${sessionId}`, { headers });
  if (!res.ok) return null;
  return res.json();
}
