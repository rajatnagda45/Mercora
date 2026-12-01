/* chat.js — main entry point; wires up all modules */

import { postChat, fetchHistory } from './api.js';
import {
  initRenderer,
  addMessage,
  addProductCards,
  addFilterChips,
  addConfirmButtons,
  createTypingRow,
  updateStep,
  showSkeleton,
  hideSkeleton,
  makeBotAvatar,
  makeStateCard,
  makeBusyCard,
} from './render.js';
import {
  token,
  isGuest,
  sessionId as _initSessionId,
  setSessionId,
  buildHeaders,
  getAuthHeader,
  initAuth,
  initDarkMode,
} from './ui-state.js';
import { BUSY_COUNTDOWN_DEFAULT_S } from './constants.js';

// ── DOM refs ──────────────────────────────────────────────────────────────────
const chatContainer = document.getElementById('chatContainer');
const messageInput  = document.getElementById('messageInput');
const sendButton    = document.getElementById('sendButton');

initRenderer(chatContainer, getAuthHeader);

// ── Auth & dark-mode init ─────────────────────────────────────────────────────
const { hadPendingSession } = initAuth();
initDarkMode();

// ── Welcome / history ─────────────────────────────────────────────────────────
function showWelcome() {
  hideSkeleton();
  addMessage(
    "Hi! I'm your Mercora assistant. Ask me about products, your orders, or a problem with one.",
    'assistant',
  );

  let demoOrders = [];
  try { demoOrders = JSON.parse(localStorage.getItem('demo_orders') || '[]'); } catch (_) {}

  if (demoOrders.length) {
    addMessage(
      `You're logged in as a demo shopper — your orders: **${demoOrders.join(', ')}**.\n\n` +
      "Here's what you can try:\n" +
      '- "something to keep my room warm under 2000"\n' +
      '- "which of these is the most powerful?"\n' +
      '- "where is my TV order?"\n' +
      '- "cancel an order that hasn\'t shipped yet"\n' +
      '- "my steam iron arrived damaged"',
      'assistant',
    );
  }
}

async function restoreHistory() {
  showSkeleton();
  try {
    const data = await fetchHistory(_initSessionId, getAuthHeader());
    hideSkeleton();
    if (data?.messages?.length) {
      for (const msg of data.messages) {
        addMessage(msg.content, msg.role === 'user' ? 'user' : 'assistant');
      }
      return;
    }
  } catch (_) {
    hideSkeleton();
  }
  setSessionId(null);
  showWelcome();
}

if (hadPendingSession) {
  showWelcome();
  setTimeout(() =>
    addMessage('Signed in. You can now track your orders and raise tickets.', 'assistant'),
    300,
  );
} else if (_initSessionId) {
  restoreHistory();
} else {
  showWelcome();
}

// ── Send message ──────────────────────────────────────────────────────────────
async function sendMessage(text, extra) {
  const message = (typeof text === 'string' ? text : messageInput.value).trim();
  if (!message) return;

  if (typeof text !== 'string') messageInput.value = '';

  addMessage(message, 'user');
  sendButton.disabled = true;

  const { row: typingRow, bubble: typingBubble } = createTypingRow();

  const headers = buildHeaders();
  let streamRow = null;
  let streamTextEl = null;

  const result = await postChat(
    { message, ...(extra || {}) },
    headers,
    (label) => updateStep(typingBubble, label),
    (tokenText) => {
      if (!streamRow) {
        typingRow.remove();
        streamRow = document.createElement('div');
        streamRow.className = 'msg-row bot-row';
        streamRow.setAttribute('role', 'article');
        streamRow.setAttribute('aria-label', 'Assistant replied');
        const col = document.createElement('div');
        col.className = 'msg-col';
        streamTextEl = document.createElement('div');
        streamTextEl.className = 'msg-bubble assistant';
        col.appendChild(streamTextEl);
        streamRow.append(makeBotAvatar(), col);
        chatContainer.appendChild(streamRow);
      }
      streamTextEl.textContent += tokenText;
      chatContainer.scrollTop = chatContainer.scrollHeight;
    },
  );

  if (!streamRow) typingRow.remove();
  sendButton.disabled = false;
  messageInput.focus();

  if (!result) {
    _appendError(null, false, message, extra);
    return;
  }

  const { ok, status, data } = result;

  if (ok) {
    setSessionId(data.session_id);

    let msgRow;
    if (streamRow) {
      msgRow = streamRow;
      if (data.run_id) streamRow.querySelector('.msg-col').appendChild(_makeFeedbackBarLate(data.run_id));
    } else {
      msgRow = addMessage(data.response, 'assistant', {
        runId: data.run_id || null,
        orders: data.orders || null,
        onOrderClick: (o) => { messageInput.value = `status of ${o.order_id}`; sendMessage(); },
      });
    }

    if (data.action?.type === 'confirm_cancel') {
      addConfirmButtons(msgRow, messageInput, sendButton);
    } else {
      if (data.products?.length)      addProductCards(msgRow, data.products);
      if (data.active_filters?.length) addFilterChips(msgRow, data.active_filters);
    }

    if (msgRow.offsetHeight > chatContainer.clientHeight) msgRow.scrollIntoView({ block: 'start' });

  } else if (status === 401) {
    localStorage.removeItem('access_token');
    localStorage.removeItem('demo_orders');
    addMessage('Your session has expired. Please sign in again.', 'assistant');
    setTimeout(() => { window.location.href = '/static/login.html'; }, 2000);

  } else if (status === 429) {
    const retryAfter = parseInt(data?.retry_after || BUSY_COUNTDOWN_DEFAULT_S, 10);
    const card = makeBusyCard(retryAfter, () => sendMessage(message, extra));
    const row = document.createElement('div');
    row.className = 'msg-row assistant';
    row.append(makeBotAvatar(), card);
    chatContainer.appendChild(row);
    chatContainer.scrollTop = chatContainer.scrollHeight;

  } else {
    _appendError(data?.detail, data?._network, message, extra);
  }
}

function _appendError(detail, isNetwork, origMessage, origExtra) {
  const title = isNetwork ? "You're offline" : 'Something went wrong';
  const body  = isNetwork
    ? 'Check your connection, then tap Retry.'
    : (detail || 'The server returned an error. Please try again.');
  const type  = isNetwork ? 'warn' : 'error';

  const card = makeStateCard(type, title, body, 'Retry', () => {
    card.closest('.msg-row')?.remove();
    sendMessage(origMessage, origExtra);
  });
  const row = document.createElement('div');
  row.className = 'msg-row assistant';
  row.append(makeBotAvatar(), card);
  chatContainer.appendChild(row);
  chatContainer.scrollTop = chatContainer.scrollHeight;
}

function _makeFeedbackBarLate(runId) {
  // Lightweight inline feedback bar for streamed replies that have no msg-col helper
  const bar = document.createElement('div');
  bar.className = 'feedback-bar';
  bar.setAttribute('aria-label', 'Was this response helpful?');
  ['👍', '👎'].forEach((emoji, i) => {
    const btn = document.createElement('button');
    btn.className = 'feedback-btn';
    btn.textContent = emoji;
    btn.setAttribute('aria-label', i === 0 ? 'Helpful' : 'Not helpful');
    btn.setAttribute('aria-pressed', 'false');
    btn.addEventListener('click', () => {
      const score = i === 0 ? 1 : -1;
      btn.classList.toggle('active-up',   score === 1);
      btn.classList.toggle('active-down', score === -1);
      btn.setAttribute('aria-pressed', 'true');
      bar.querySelectorAll('.feedback-btn').forEach(b => { if (b !== btn) b.setAttribute('aria-pressed', 'false'); });
      import('./api.js').then(({ submitFeedback }) => submitFeedback(runId, score, getAuthHeader()));
    });
    bar.appendChild(btn);
  });
  return bar;
}

// ── Quick actions ─────────────────────────────────────────────────────────────
function quickAction(text) {
  messageInput.value = text;
  sendMessage();
  closeSidebar();
}

// ── Session controls ──────────────────────────────────────────────────────────
function newChat() {
  setSessionId(null);
  chatContainer.innerHTML = '';
  showWelcome();
}

function signIn()  { window.location.href = '/static/login.html'; }

function logout() {
  ['access_token', 'demo_orders', 'pending_session', 'chat_session_id'].forEach(k =>
    localStorage.removeItem(k),
  );
  window.location.href = '/static/chat.html';
}

// ── Sidebar ───────────────────────────────────────────────────────────────────
const sidebarEl      = document.getElementById('sidebar');
const sidebarOverlay = document.getElementById('sidebarOverlay');
const toggleBtn      = document.getElementById('sidebarToggle');

function openSidebar() {
  sidebarEl.classList.add('sidebar-open');
  sidebarOverlay.classList.add('overlay-visible');
  toggleBtn.setAttribute('aria-expanded', 'true');
}

function closeSidebar() {
  sidebarEl.classList.remove('sidebar-open');
  sidebarOverlay.classList.remove('overlay-visible');
  toggleBtn.setAttribute('aria-expanded', 'false');
}

toggleBtn?.addEventListener('click', openSidebar);
sidebarOverlay?.addEventListener('click', closeSidebar);

// Close sidebar with Escape
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && sidebarEl.classList.contains('sidebar-open')) closeSidebar();
});

// ── Event delegation ──────────────────────────────────────────────────────────
// Sidebar quick-action buttons
document.addEventListener('click', (e) => {
  const btn = e.target.closest('[data-action]');
  if (btn) { quickAction(btn.dataset.action); return; }

  const id = e.target.id;
  if (id === 'newChatBtn') newChat();
  else if (id === 'signInBtn') signIn();
  else if (id === 'logoutBtn') logout();
});

// Custom events from render.js
document.addEventListener('mercora:remove-filter', (e) => {
  const { chip, edit } = e.detail;
  sendMessage(`Remove ${chip.label}`, { remove_filter: edit });
});

document.addEventListener('mercora:confirm-cancel', (e) => {
  const { confirm, label } = e.detail;
  sendMessage(label, { confirm });
});

// ── Input ─────────────────────────────────────────────────────────────────────
sendButton.addEventListener('click', () => sendMessage());
messageInput.addEventListener('keypress', (e) => { if (e.key === 'Enter') sendMessage(); });
messageInput.focus();
