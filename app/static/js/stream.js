/* SSE stream reader — extracted so it can be tested independently */

/**
 * Read a text/event-stream response body.
 * Calls onStep(label), onToken(text), and resolves with a reply/error event object.
 * Returns null if the stream closes before a terminal event.
 */
export async function readSSE(response, { onStep, onToken, onColdStart } = {}) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let gotEvent = false;

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });

    let end;
    while ((end = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);

      const name = (/^event: (.*)$/m.exec(block) || [])[1];
      const raw  = (/^data: (.*)$/m.exec(block) || [])[1];
      if (!name || !raw) continue;

      if (!gotEvent) {
        gotEvent = true;
        onColdStart?.(); // cancel cold-start timer on first real event
      }

      let data;
      try { data = JSON.parse(raw); } catch { continue; }

      if (name === 'step')  { onStep?.(data.label); continue; }
      if (name === 'token') { onToken?.(data.text);  continue; }
      if (name === 'reply') return { ok: true, data };
      if (name === 'error') return { ok: false, data };
    }
  }

  return null; // stream closed without a terminal event
}
