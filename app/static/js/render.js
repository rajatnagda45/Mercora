/* DOM builders — no network calls, no global state.
 * All builders receive a `container` reference or are appended by the caller. */
/* global marked */

import { STATUS_CONFIG, BOT_AVATAR_SVG } from './constants.js';
import { submitFeedback } from './api.js';

// ── Init ──────────────────────────────────────────────────────────────────────
let chatContainer;
let _authHeader; // set by ui-state so feedback buttons have a token

export function initRenderer(container, getAuthHeader) {
  chatContainer = container;
  _authHeader = getAuthHeader;
}

// ── Helpers ───────────────────────────────────────────────────────────────────
function getTime() {
  return new Date().toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
}

export function makeBotAvatar() {
  const el = document.createElement('div');
  el.className = 'bot-avatar';
  el.setAttribute('aria-hidden', 'true');
  el.innerHTML = BOT_AVATAR_SVG;
  return el;
}

function scrollToBottom(el) {
  chatContainer.scrollTop = chatContainer.scrollHeight;
}

// ── Skeleton ──────────────────────────────────────────────────────────────────
export function showSkeleton() {
  const frag = document.createDocumentFragment();

  const rows = [
    ['bot', 'md'],
    ['user', 'sm'],
    ['bot', 'lg'],
  ];

  rows.forEach(([who, size]) => {
    if (who === 'bot') {
      const row = document.createElement('div');
      row.className = 'skeleton-row';
      const av = document.createElement('div');
      av.className = 'skeleton-avatar';
      const bub = document.createElement('div');
      bub.className = `skeleton-bubble ${size}`;
      row.append(av, bub);
      frag.appendChild(row);
    } else {
      const row = document.createElement('div');
      row.className = 'skeleton-user-row';
      const bub = document.createElement('div');
      bub.className = `skeleton-user-bubble ${size}`;
      row.appendChild(bub);
      frag.appendChild(row);
    }
  });

  chatContainer.appendChild(frag);
  chatContainer.dataset.skeleton = 'true';
}

export function hideSkeleton() {
  if (!chatContainer.dataset.skeleton) return;
  chatContainer
    .querySelectorAll('.skeleton-row, .skeleton-user-row')
    .forEach(el => el.remove());
  delete chatContainer.dataset.skeleton;
}

export function makeProductSkeletons(count = 3) {
  const grid = document.createElement('div');
  grid.className = 'pc-skeleton-grid';
  for (let i = 0; i < count; i++) {
    const card = document.createElement('div');
    card.className = 'pc-skeleton';
    const img = document.createElement('div');
    img.className = 'pc-skeleton-img';
    const body = document.createElement('div');
    body.className = 'pc-skeleton-body';
    ['', 'short', 'shorter'].forEach(cls => {
      const line = document.createElement('div');
      line.className = `pc-skeleton-line ${cls}`;
      body.appendChild(line);
    });
    card.append(img, body);
    grid.appendChild(card);
  }
  return grid;
}

// ── State cards (errors, busy, cold-start) ────────────────────────────────────
export function makeStateCard(type, title, body, retryLabel, onRetry) {
  const card = document.createElement('div');
  card.className = `state-card state-${type}`;
  card.setAttribute('role', 'alert');

  const t = document.createElement('div');
  t.className = 'state-title';
  t.textContent = title;

  const b = document.createElement('div');
  b.className = 'state-body';
  b.textContent = body;

  card.append(t, b);

  if (onRetry) {
    const btn = document.createElement('button');
    btn.className = 'state-retry';
    btn.textContent = retryLabel || 'Try again';
    btn.addEventListener('click', onRetry);
    card.appendChild(btn);
  }

  return card;
}

export function makeBusyCard(retryAfterS, onRetry) {
  const card = document.createElement('div');
  card.className = 'state-card state-warn';
  card.setAttribute('role', 'status');
  card.setAttribute('aria-live', 'polite');

  const t = document.createElement('div');
  t.className = 'state-title';
  t.textContent = 'Too many requests';

  const b = document.createElement('div');
  b.className = 'state-body';

  const countdown = document.createElement('span');
  countdown.className = 'state-countdown';

  let remaining = retryAfterS;
  const updateText = () => {
    b.textContent = 'Rate limit reached. Retrying in ';
    b.appendChild(countdown);
    countdown.textContent = ` ${remaining}s`;
  };
  updateText();

  const btn = document.createElement('button');
  btn.className = 'state-retry';
  btn.textContent = 'Retry now';
  btn.addEventListener('click', () => {
    clearInterval(ticker);
    card.remove();
    onRetry();
  });

  card.append(t, b, btn);

  const ticker = setInterval(() => {
    remaining--;
    if (remaining <= 0) {
      clearInterval(ticker);
      card.remove();
      onRetry();
    } else {
      updateText();
    }
  }, 1000);

  return card;
}

// ── Order cards ───────────────────────────────────────────────────────────────
function buildOrderCards(orders, onOrderClick) {
  const INITIAL = 5;
  const wrap = document.createElement('div');
  wrap.className = 'order-cards';

  function makeCard(o) {
    const key = String(o.status || '').toLowerCase().replace(/_/g, ' ');
    const cfg = STATUS_CONFIG[key] || { label: key || 'unknown', color: '#374151', bg: '#f3f4f6', icon: '•' };

    const card = document.createElement('button');
    card.className = 'order-card';
    card.setAttribute('aria-label', `${o.order_id}: ${o.product_name || ''}, status ${cfg.label}`);
    card.addEventListener('click', () => onOrderClick?.(o));

    const icon = document.createElement('div');
    icon.className = 'order-icon';
    icon.style.background = cfg.bg;
    icon.style.color = cfg.color;
    icon.setAttribute('aria-hidden', 'true');
    icon.textContent = cfg.icon;

    const info = document.createElement('div');
    info.className = 'order-info';
    const id = document.createElement('div');
    id.className = 'order-id';
    id.textContent = o.order_id;
    const name = document.createElement('div');
    name.className = 'order-name';
    name.textContent = o.product_name || '';
    info.append(id, name);

    const badge = document.createElement('span');
    badge.className = 'status-badge';
    badge.style.background = cfg.bg;
    badge.style.color = cfg.color;
    badge.textContent = cfg.label;

    const chevron = document.createElement('span');
    chevron.className = 'order-chevron';
    chevron.setAttribute('aria-hidden', 'true');
    chevron.textContent = '›';

    card.append(icon, info, badge, chevron);
    return card;
  }

  for (const o of orders.slice(0, INITIAL)) wrap.appendChild(makeCard(o));

  const hidden = orders.slice(INITIAL);
  if (hidden.length > 0) {
    const btn = document.createElement('button');
    btn.className = 'order-show-more';
    btn.textContent = `+ Show ${hidden.length} more order${hidden.length > 1 ? 's' : ''}`;
    btn.addEventListener('click', () => {
      for (const o of hidden) wrap.insertBefore(makeCard(o), btn);
      btn.remove();
    });
    wrap.appendChild(btn);
  }

  return wrap;
}

// ── Main message builder ──────────────────────────────────────────────────────
export function addMessage(text, className, { runId, orders, onOrderClick } = {}) {
  const row = document.createElement('div');
  row.className = `msg-row ${className}`;
  row.setAttribute('role', 'article');
  row.setAttribute('aria-label', className === 'user' ? 'You said' : 'Assistant replied');

  if (className === 'assistant') row.appendChild(makeBotAvatar());

  const col = document.createElement('div');
  col.className = 'msg-col';

  const bubble = document.createElement('div');
  bubble.className = `message ${className}`;

  if (className === 'assistant' && orders?.length) {
    const ids = orders.map(o => o.order_id);
    const remainder = text
      .split('\n')
      .filter(line => !ids.some(id => line.includes(id)))
      .join('\n')
      .trim();
    if (remainder) bubble.innerHTML = marked.parse(remainder);
    bubble.appendChild(buildOrderCards(orders, onOrderClick));
  } else if (className === 'assistant') {
    bubble.innerHTML = marked.parse(text);
  } else {
    bubble.textContent = text;
  }

  col.appendChild(bubble);

  if (className === 'assistant' && runId) {
    col.appendChild(makeFeedbackBar(runId));
  }

  const meta = document.createElement('div');
  meta.className = 'msg-meta';
  meta.setAttribute('aria-hidden', 'true');
  meta.innerHTML = `<span>${getTime()}</span>${className === 'user' ? '<span class="tick" aria-hidden="true">✓✓</span>' : ''}`;
  col.appendChild(meta);

  row.appendChild(col);
  chatContainer.appendChild(row);

  if (row.offsetHeight > chatContainer.clientHeight) row.scrollIntoView({ block: 'start' });
  else chatContainer.scrollTop = chatContainer.scrollHeight;

  return row;
}

function makeFeedbackBar(runId) {
  const bar = document.createElement('div');
  bar.className = 'feedback-bar';
  bar.setAttribute('aria-label', 'Was this response helpful?');

  const upBtn = document.createElement('button');
  upBtn.className = 'feedback-btn';
  upBtn.setAttribute('aria-label', 'Helpful');
  upBtn.setAttribute('aria-pressed', 'false');
  upBtn.textContent = '👍';

  const downBtn = document.createElement('button');
  downBtn.className = 'feedback-btn';
  downBtn.setAttribute('aria-label', 'Not helpful');
  downBtn.setAttribute('aria-pressed', 'false');
  downBtn.textContent = '👎';

  upBtn.addEventListener('click', () => {
    upBtn.classList.add('active-up');
    downBtn.classList.remove('active-down');
    upBtn.setAttribute('aria-pressed', 'true');
    downBtn.setAttribute('aria-pressed', 'false');
    submitFeedback(runId, 1, _authHeader?.());
  });
  downBtn.addEventListener('click', () => {
    downBtn.classList.add('active-down');
    upBtn.classList.remove('active-up');
    downBtn.setAttribute('aria-pressed', 'true');
    upBtn.setAttribute('aria-pressed', 'false');
    submitFeedback(runId, -1, _authHeader?.());
  });

  bar.append(upBtn, downBtn);
  return bar;
}

// ── Typing row ────────────────────────────────────────────────────────────────
export function createTypingRow() {
  const row = document.createElement('div');
  row.className = 'typing-row';
  row.setAttribute('aria-label', 'Assistant is typing');
  row.setAttribute('aria-live', 'off');

  const bubble = document.createElement('div');
  bubble.className = 'typing';
  bubble.innerHTML = `<div class="dots" aria-hidden="true"><span></span><span></span><span></span></div>`;

  row.append(makeBotAvatar(), bubble);
  chatContainer.appendChild(row);
  chatContainer.scrollTop = chatContainer.scrollHeight;

  return { row, bubble };
}

export function updateStep(bubble, label) {
  let el = bubble.querySelector('.step-label');
  if (!el) {
    el = document.createElement('em');
    el.className = 'step-label';
    bubble.appendChild(el);
  }
  el.textContent = label;
  chatContainer.scrollTop = chatContainer.scrollHeight;
}

// ── Product cards ─────────────────────────────────────────────────────────────
export function addProductCards(msgRow, products) {
  const grid = document.createElement('div');
  grid.className = 'product-cards';
  grid.setAttribute('aria-label', `${products.length} product${products.length > 1 ? 's' : ''}`);

  for (const p of products) {
    const card = document.createElement('article');
    card.className = 'product-card';
    card.setAttribute('tabindex', '0');
    card.setAttribute('aria-label', [p.title, p.brand, p.price ? `₹${p.price.toLocaleString('en-IN')}` : ''].filter(Boolean).join(', '));

    const imgBox = document.createElement('div');
    imgBox.className = 'pc-img';

    const placeholder = () => {
      imgBox.textContent = '';
      const ph = document.createElement('span');
      ph.className = 'pc-placeholder';
      ph.setAttribute('aria-hidden', 'true');
      ph.textContent = '🛍️';
      imgBox.appendChild(ph);
    };

    if (p.image && /^https:\/\//.test(p.image)) {
      const img = document.createElement('img');
      img.src = p.image;
      img.alt = p.title || 'Product';
      img.loading = 'lazy';
      img.width = 120;
      img.height = 120;
      img.referrerPolicy = 'no-referrer-when-downgrade';
      img.addEventListener('error', placeholder);
      imgBox.appendChild(img);
    } else {
      placeholder();
    }

    const body = document.createElement('div');
    body.className = 'pc-body';

    const title = document.createElement('div');
    title.className = 'pc-title';
    title.textContent = p.title || '';

    const brand = document.createElement('div');
    brand.className = 'pc-brand';
    brand.textContent = p.brand || '';

    const meta = document.createElement('div');
    meta.className = 'pc-meta';

    const price = document.createElement('span');
    price.className = 'pc-price';
    price.textContent = typeof p.price === 'number' ? `₹${p.price.toLocaleString('en-IN')}` : '';

    const rating = document.createElement('span');
    rating.className = 'pc-rating';
    rating.textContent = typeof p.rating === 'number' ? `★ ${p.rating.toFixed(1)}` : '';

    meta.append(price, rating);
    body.append(title, brand, meta);

    if (p.link && /^https:\/\//.test(p.link)) {
      const a = document.createElement('a');
      a.className = 'pc-link';
      a.href = p.link;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.textContent = 'View on Amazon →';
      body.appendChild(a);
    }

    card.append(imgBox, body);
    grid.appendChild(card);
  }

  msgRow.querySelector('.msg-col').appendChild(grid);
}

// ── Filter chips ──────────────────────────────────────────────────────────────
export function addFilterChips(msgRow, chips) {
  const row = document.createElement('div');
  row.className = 'filter-chips';
  row.setAttribute('aria-label', 'Active search filters');

  for (const chip of chips) {
    const el = document.createElement('span');
    el.className = 'filter-chip';
    el.textContent = chip.label;

    if (chip.removable) {
      const x = document.createElement('button');
      x.className = 'chip-remove';
      x.setAttribute('aria-label', `Remove filter: ${chip.label}`);
      x.textContent = '✕';
      x.addEventListener('click', () => {
        row.remove();
        const edit = { field: chip.field };
        if (chip.value !== undefined) edit.value = chip.value;
        // Dispatch custom event — chat.js handles it
        document.dispatchEvent(
          new CustomEvent('mercora:remove-filter', { detail: { chip, edit } }),
        );
      });
      el.appendChild(x);
    }
    row.appendChild(el);
  }

  msgRow.querySelector('.msg-col').appendChild(row);
}

// ── Cancel confirm buttons ────────────────────────────────────────────────────
export function addConfirmButtons(msgRow, messageInput, sendButton) {
  const col = msgRow.querySelector('.msg-col');
  const actions = document.createElement('div');
  actions.className = 'confirm-actions';
  actions.setAttribute('role', 'group');
  actions.setAttribute('aria-label', 'Confirm or cancel order cancellation');

  const yesBtn = document.createElement('button');
  yesBtn.className = 'btn-confirm-yes';
  yesBtn.textContent = 'Yes, cancel it';

  const noBtn = document.createElement('button');
  noBtn.className = 'btn-confirm-no';
  noBtn.textContent = 'No, keep it';

  actions.append(yesBtn, noBtn);
  col.appendChild(actions);

  messageInput.disabled = true;
  sendButton.disabled = true;
  messageInput.placeholder = 'Tap Yes or No above to continue…';

  const unlock = () => {
    messageInput.disabled = false;
    sendButton.disabled = false;
    messageInput.placeholder = 'Ask about products, orders, or support…';
    messageInput.focus();
  };

  const answer = (confirm, label) => {
    actions.remove();
    unlock();
    document.dispatchEvent(
      new CustomEvent('mercora:confirm-cancel', { detail: { confirm, label } }),
    );
  };

  yesBtn.addEventListener('click', () => answer(true, 'Yes, cancel it'));
  noBtn.addEventListener('click', () => answer(false, 'No, keep it'));

  // Keyboard shortcut: Y / N
  const keyHandler = (e) => {
    if (e.key === 'y' || e.key === 'Y') { document.removeEventListener('keydown', keyHandler); answer(true,  'Yes, cancel it'); }
    if (e.key === 'n' || e.key === 'N') { document.removeEventListener('keydown', keyHandler); answer(false, 'No, keep it'); }
  };
  document.addEventListener('keydown', keyHandler);

  // Auto-focus Yes button for keyboard users
  yesBtn.focus();
}
