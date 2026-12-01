/* Auth state, session, dark-mode toggle — no network, no DOM building */

// ── Session ───────────────────────────────────────────────────────────────────
export const token = localStorage.getItem('access_token');
export let sessionId = localStorage.getItem('chat_session_id') || null;
export let isGuest = false;
export let userPayload = null;

export function setSessionId(id) {
  sessionId = id;
  if (id) localStorage.setItem('chat_session_id', id);
  else     localStorage.removeItem('chat_session_id');
}

export function clearSession() {
  setSessionId(null);
  localStorage.removeItem('chat_session_id');
}

export function buildHeaders() {
  const h = { 'Content-Type': 'application/json' };
  if (token && !isGuest) h['Authorization'] = `Bearer ${token}`;
  if (sessionId)         h['X-Session-ID']  = sessionId;
  return h;
}

export function getAuthHeader() {
  return token && !isGuest ? `Bearer ${token}` : null;
}

// ── Auth init ─────────────────────────────────────────────────────────────────
export function initAuth() {
  const headerButtons = document.getElementById('headerButtons');
  const userInfo      = document.getElementById('userInfo');
  const guestBanner   = document.getElementById('guestBanner');

  if (!token) {
    isGuest = true;
    userInfo.textContent = 'Browsing as guest';
    guestBanner.style.display = 'block';
    headerButtons.innerHTML = `
      <button class="btn btn-ghost" id="newChatBtn">New chat</button>
      <button class="btn btn-brand" id="signInBtn">Sign in</button>`;
  } else {
    try {
      userPayload = JSON.parse(atob(token.split('.')[1]));
      userInfo.textContent = userPayload.name || userPayload.email;
      headerButtons.innerHTML = `
        <button class="btn btn-ghost" id="newChatBtn">New chat</button>
        <button class="btn btn-ghost" id="logoutBtn">Sign out</button>`;
    } catch (_) {
      isGuest = true;
      userInfo.textContent = 'Session invalid';
      headerButtons.innerHTML = `<button class="btn btn-brand" id="signInBtn">Sign in</button>`;
    }
  }

  // Check for a pending session set during sign-in redirect
  const pending = localStorage.getItem('pending_session');
  if (token && pending) {
    setSessionId(pending);
    localStorage.removeItem('pending_session');
    return { hadPendingSession: true };
  }

  return { hadPendingSession: false };
}

// ── Dark mode ─────────────────────────────────────────────────────────────────
const DARK_KEY = 'mercora-theme';

function applyTheme(dark) {
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  const btn = document.getElementById('darkModeToggle');
  if (btn) {
    btn.setAttribute('aria-pressed', String(dark));
    btn.setAttribute('aria-label', dark ? 'Switch to light mode' : 'Switch to dark mode');
    btn.querySelector('.dm-icon').textContent = dark ? '☀️' : '🌙';
  }
}

export function initDarkMode() {
  const stored = localStorage.getItem(DARK_KEY);
  const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
  const isDark = stored === 'dark' || (stored === null && prefersDark);
  applyTheme(isDark);

  const btn = document.getElementById('darkModeToggle');
  if (btn) {
    btn.addEventListener('click', () => {
      const nowDark = document.documentElement.dataset.theme !== 'dark';
      localStorage.setItem(DARK_KEY, nowDark ? 'dark' : 'light');
      applyTheme(nowDark);
    });
  }
}
