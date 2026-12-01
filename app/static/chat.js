// chat.js — Mercora chat UI logic (ES module, extracted from chat.html)
/* global marked */

marked.setOptions({ breaks: true, gfm: true });

const STATUS_CONFIG = {
    delivered:          { label: 'Delivered',        color: '#15803d', bg: '#dcfce7', icon: '✓' },
    shipped:            { label: 'Shipped',          color: '#1d4ed8', bg: '#dbeafe', icon: '🚚' },
    'out for delivery': { label: 'Out for Delivery', color: '#1d4ed8', bg: '#dbeafe', icon: '🚚' },
    cancelled:          { label: 'Cancelled',        color: '#dc2626', bg: '#fee2e2', icon: '✕' },
    'in transit':       { label: 'In Transit',       color: '#1d4ed8', bg: '#dbeafe', icon: '🚚' },
    processing:         { label: 'Processing',       color: '#92400e', bg: '#fef3c7', icon: '⏳' },
    pending:            { label: 'Pending',          color: '#6b7280', bg: '#f3f4f6', icon: '○' },
};

const BOT_AVATAR_SVG = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>`;

function getTime() {
    return new Date().toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
}

function makeBotAvatar() {
    const el = document.createElement('div');
    el.className = 'bot-avatar';
    el.innerHTML = BOT_AVATAR_SVG;
    return el;
}

function buildOrderCards(orders) {
    const INITIAL_SHOWN = 5;
    const wrap = document.createElement('div');
    wrap.className = 'order-cards';

    function makeCard(o) {
        const key = String(o.status || '').toLowerCase().replace(/_/g, ' ');
        const cfg = STATUS_CONFIG[key] || { label: key || 'unknown', color: '#374151', bg: '#f3f4f6', icon: '•' };
        const card = document.createElement('div');
        card.className = 'order-card';
        card.onclick = () => { messageInput.value = `status of ${o.order_id}`; sendMessage(); };
        const icon = document.createElement('div');
        icon.className = 'order-icon';
        icon.style.background = cfg.bg; icon.style.color = cfg.color; icon.textContent = cfg.icon;
        const info = document.createElement('div');
        info.className = 'order-info';
        const id = document.createElement('div'); id.className = 'order-id'; id.textContent = o.order_id;
        const name = document.createElement('div'); name.className = 'order-name'; name.textContent = o.product_name || '';
        info.append(id, name);
        const badge = document.createElement('span');
        badge.className = 'status-badge';
        badge.style.background = cfg.bg; badge.style.color = cfg.color; badge.textContent = cfg.label;
        const chevron = document.createElement('span'); chevron.className = 'order-chevron'; chevron.textContent = '›';
        card.append(icon, info, badge, chevron);
        return card;
    }

    const visible = orders.slice(0, INITIAL_SHOWN);
    const hidden = orders.slice(INITIAL_SHOWN);
    for (const o of visible) wrap.appendChild(makeCard(o));

    if (hidden.length > 0) {
        const btn = document.createElement('button');
        btn.className = 'order-show-more';
        btn.textContent = `+ Show ${hidden.length} more order${hidden.length > 1 ? 's' : ''}`;
        btn.onclick = () => {
            for (const o of hidden) wrap.insertBefore(makeCard(o), btn);
            btn.remove();
        };
        wrap.appendChild(btn);
    }

    return wrap;
}

function addMessage(text, className, runId, orders) {
    const row = document.createElement('div');
    row.className = `msg-row ${className}`;

    if (className === 'assistant') row.appendChild(makeBotAvatar());

    const col = document.createElement('div');
    col.className = 'msg-col';

    const bubble = document.createElement('div');
    bubble.className = `message ${className}`;

    if (className === 'assistant' && orders && orders.length) {
        const ids = orders.map(o => o.order_id);
        const remainder = text.split('\n').filter(line => !ids.some(id => line.includes(id))).join('\n').trim();
        if (remainder) bubble.innerHTML = marked.parse(remainder);
        bubble.appendChild(buildOrderCards(orders));
    } else if (className === 'assistant') {
        bubble.innerHTML = marked.parse(text);
    } else {
        bubble.textContent = text;
    }

    col.appendChild(bubble);

    if (className === 'assistant' && runId) {
        const bar = document.createElement('div');
        bar.className = 'feedback-bar';
        const upBtn = document.createElement('button');
        upBtn.className = 'feedback-btn'; upBtn.title = 'Helpful'; upBtn.textContent = '👍';
        const downBtn = document.createElement('button');
        downBtn.className = 'feedback-btn'; downBtn.title = 'Not helpful'; downBtn.textContent = '👎';
        upBtn.onclick = () => submitFeedback(runId, 1, upBtn, downBtn);
        downBtn.onclick = () => submitFeedback(runId, -1, downBtn, upBtn);
        bar.append(upBtn, downBtn);
        col.appendChild(bar);
    }

    const meta = document.createElement('div');
    meta.className = 'msg-meta';
    meta.innerHTML = `<span>${getTime()}</span>${className === 'user' ? '<span class="tick">✓✓</span>' : ''}`;
    col.appendChild(meta);

    row.appendChild(col);
    chatContainer.appendChild(row);
    if (className === 'assistant' && row.offsetHeight > chatContainer.clientHeight) row.scrollIntoView({ block: 'start' });
    else chatContainer.scrollTop = chatContainer.scrollHeight;
    return row;
}

async function submitFeedback(runId, score, activeBtn, otherBtn) {
    activeBtn.classList.add(score === 1 ? 'active-up' : 'active-down');
    otherBtn.classList.remove('active-up', 'active-down');
    try {
        await fetch('/api/feedback', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ run_id: runId, score }),
        });
    } catch (_) {}
}

// ── Auth state ──
const token = localStorage.getItem('access_token');
let isGuest = false;
let sessionId = localStorage.getItem('chat_session_id') || null;

if (token && localStorage.getItem('pending_session')) {
    sessionId = localStorage.getItem('pending_session');
    localStorage.removeItem('pending_session');
    localStorage.setItem('chat_session_id', sessionId);
    setTimeout(() => addMessage('Signed in. You can now track your orders and raise tickets.', 'assistant'), 300);
}

const headerButtons = document.getElementById('headerButtons');
if (!token) {
    isGuest = true;
    document.getElementById('userInfo').textContent = 'Browsing as guest';
    document.getElementById('guestBanner').style.display = 'block';
    headerButtons.innerHTML = `
        <button class="btn btn-ghost" id="newChatBtn">New chat</button>
        <button class="btn btn-brand" id="signInBtn">Sign in</button>`;
} else {
    try {
        const payload = JSON.parse(atob(token.split('.')[1]));
        document.getElementById('userInfo').textContent = payload.name || payload.email;
        headerButtons.innerHTML = `
            <button class="btn btn-ghost" id="newChatBtn">New chat</button>
            <button class="btn btn-ghost" id="logoutBtn">Sign out</button>`;
    } catch(e) {
        isGuest = true;
        document.getElementById('userInfo').textContent = 'Session invalid';
        headerButtons.innerHTML = `<button class="btn btn-brand" id="signInBtn">Sign in</button>`;
    }
}

const chatContainer = document.getElementById('chatContainer');
const messageInput = document.getElementById('messageInput');
const sendButton = document.getElementById('sendButton');

function showWelcome() {
    addMessage("Hi! I'm your Mercora assistant. Ask me about products, your orders, or a problem with one.", 'assistant');
    let demoOrders = [];
    try { demoOrders = JSON.parse(localStorage.getItem('demo_orders') || '[]'); } catch (e) { demoOrders = []; }
    if (demoOrders.length) {
        addMessage(
            `You're logged in as a demo shopper — your orders: **${demoOrders.join(', ')}**.\n\n` +
            'Here\'s what you can try:\n' +
            '- "something to keep my room warm under 2000"\n' +
            '- "which of these is the most powerful?"\n' +
            '- "where is my TV order?"\n' +
            '- "cancel an order that hasn\'t shipped yet"\n' +
            '- "my steam iron arrived damaged"',
            'assistant'
        );
    }
}

function addConfirmButtons(msgRow) {
    const col = msgRow.querySelector('.msg-col');
    const actions = document.createElement('div');
    actions.className = 'confirm-actions';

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

    function unlockInput() {
        messageInput.disabled = false;
        sendButton.disabled = false;
        messageInput.placeholder = 'Ask about products, orders, or support…';
        messageInput.focus();
    }

    async function answer(confirm, label) {
        actions.remove();
        unlockInput();
        addMessage(label, 'user');
        const typingRow = document.createElement('div');
        typingRow.className = 'typing-row';
        const tb = document.createElement('div');
        tb.className = 'typing';
        tb.innerHTML = `<div class="dots"><span></span><span></span><span></span></div>`;
        typingRow.append(makeBotAvatar(), tb);
        chatContainer.append(typingRow);
        chatContainer.scrollTop = chatContainer.scrollHeight;

        const headers = { 'Content-Type': 'application/json' };
        if (token && !isGuest) headers['Authorization'] = `Bearer ${token}`;
        if (sessionId) headers['X-Session-ID'] = sessionId;
        try {
            const res = await postChat({ message: label, confirm }, headers, (step) => showStep(tb, step));
            const data = res.data;
            typingRow.remove();
            addMessage(res.ok ? data.response : `Error: ${data.detail || 'Something went wrong'}`, 'assistant');
        } catch(e) {
            typingRow.remove();
            addMessage('Something went wrong. Please try again.', 'assistant');
        }
    }

    yesBtn.addEventListener('click', () => answer(true, 'Yes, cancel it'));
    noBtn.addEventListener('click', () => answer(false, 'No, keep it'));
}

async function postChat(body, headers, onStep, onToken) {
    let started = false;
    try {
        const res = await fetch('/chat/stream', { method: 'POST', headers, body: JSON.stringify(body) });
        if (!res.ok) return { ok: false, status: res.status, data: await res.json().catch(() => ({})) };
        if (res.body && (res.headers.get('content-type') || '').startsWith('text/event-stream')) {
            started = true;
            const reader = res.body.getReader();
            const decoder = new TextDecoder();
            let buffer = '';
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
                    const data = JSON.parse(raw);
                    if (name === 'step')  onStep && onStep(data.label);
                    else if (name === 'token') onToken && onToken(data.text);
                    else if (name === 'reply') return { ok: true, status: 200, data };
                    else if (name === 'error') return { ok: false, status: 500, data };
                }
            }
            return { ok: false, status: 500, data: { detail: 'Connection closed early. Please try again.' } };
        }
    } catch (e) {
        if (started) return { ok: false, status: 500, data: { detail: 'Connection closed early. Please try again.' } };
    }
    const res = await fetch('/chat', { method: 'POST', headers, body: JSON.stringify(body) });
    return { ok: res.ok, status: res.status, data: await res.json().catch(() => ({})) };
}

function showStep(typingBubble, label) {
    let el = typingBubble.querySelector('.step-label');
    if (!el) {
        el = document.createElement('em');
        el.className = 'step-label';
        typingBubble.appendChild(el);
    }
    el.textContent = label;
    chatContainer.scrollTop = chatContainer.scrollHeight;
}

function addFilterChips(msgRow, chips) {
    const row = document.createElement('div');
    row.className = 'filter-chips';
    for (const chip of chips) {
        const el = document.createElement('span');
        el.className = 'filter-chip';
        el.textContent = chip.label;
        if (chip.removable) {
            const x = document.createElement('button');
            x.className = 'chip-remove';
            x.title = `Remove ${chip.label}`;
            x.textContent = '✕';
            x.addEventListener('click', () => {
                row.remove();
                const edit = { field: chip.field };
                if (chip.value !== undefined) edit.value = chip.value;
                sendMessage(`Remove ${chip.label}`, { remove_filter: edit });
            });
            el.appendChild(x);
        }
        row.appendChild(el);
    }
    msgRow.querySelector('.msg-col').appendChild(row);
}

function addProductCards(msgRow, products) {
    const grid = document.createElement('div');
    grid.className = 'product-cards';
    for (const p of products) {
        const card = document.createElement('div');
        card.className = 'product-card';
        const imgBox = document.createElement('div');
        imgBox.className = 'pc-img';
        const placeholder = () => {
            imgBox.textContent = '';
            const ph = document.createElement('span');
            ph.className = 'pc-placeholder';
            ph.textContent = '🛍️';
            imgBox.appendChild(ph);
        };
        if (p.image && /^https:\/\//.test(p.image)) {
            const img = document.createElement('img');
            img.src = p.image; img.alt = p.title || 'Product';
            img.loading = 'lazy'; img.referrerPolicy = 'no-referrer-when-downgrade';
            img.addEventListener('error', placeholder);
            imgBox.appendChild(img);
        } else {
            placeholder();
        }
        const body = document.createElement('div');
        body.className = 'pc-body';
        const title = document.createElement('div');
        title.className = 'pc-title'; title.textContent = p.title || ''; title.title = p.title || '';
        const brand = document.createElement('div');
        brand.className = 'pc-brand'; brand.textContent = p.brand || '';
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
            a.className = 'pc-link'; a.href = p.link;
            a.target = '_blank'; a.rel = 'noopener noreferrer';
            a.textContent = 'View on Amazon →';
            body.appendChild(a);
        }
        card.append(imgBox, body);
        grid.appendChild(card);
    }
    msgRow.querySelector('.msg-col').appendChild(grid);
}

async function sendMessage(text, extra) {
    const message = (typeof text === 'string' ? text : messageInput.value).trim();
    if (!message) return;

    addMessage(message, 'user');
    if (typeof text !== 'string') messageInput.value = '';
    sendButton.disabled = true;

    const typingRow = document.createElement('div');
    typingRow.className = 'typing-row';
    const typingBubble = document.createElement('div');
    typingBubble.className = 'typing';
    typingBubble.innerHTML = `<div class="dots"><span></span><span></span><span></span></div>`;
    typingRow.append(makeBotAvatar(), typingBubble);
    chatContainer.appendChild(typingRow);
    chatContainer.scrollTop = chatContainer.scrollHeight;

    try {
        const headers = { 'Content-Type': 'application/json' };
        if (token && !isGuest) headers['Authorization'] = `Bearer ${token}`;
        if (sessionId) headers['X-Session-ID'] = sessionId;

        let streamRow = null;
        let streamText = null;

        const response = await postChat(
            { message, ...(extra || {}) },
            headers,
            (label) => showStep(typingBubble, label),
            (tokenText) => {
                if (!streamRow) {
                    typingRow.remove();
                    streamRow = document.createElement('div');
                    streamRow.className = 'msg-row bot-row';
                    const col = document.createElement('div');
                    col.className = 'msg-col';
                    streamText = document.createElement('div');
                    streamText.className = 'msg-bubble assistant';
                    col.appendChild(streamText);
                    streamRow.append(makeBotAvatar(), col);
                    chatContainer.appendChild(streamRow);
                }
                streamText.textContent += tokenText;
                chatContainer.scrollTop = chatContainer.scrollHeight;
            }
        );
        const data = response.data;
        if (!streamRow) typingRow.remove();

        if (response.ok) {
            sessionId = data.session_id;
            localStorage.setItem('chat_session_id', sessionId);
            let msgRow;
            if (streamRow) {
                msgRow = streamRow;
                if (data.run_id) {
                    const bar = document.createElement('div');
                    bar.className = 'feedback-bar';
                    const upBtn = document.createElement('button');
                    upBtn.className = 'feedback-btn'; upBtn.title = 'Helpful'; upBtn.textContent = '👍';
                    const downBtn = document.createElement('button');
                    downBtn.className = 'feedback-btn'; downBtn.title = 'Not helpful'; downBtn.textContent = '👎';
                    [upBtn, downBtn].forEach((btn, i) => {
                        btn.addEventListener('click', async () => {
                            const score = i === 0 ? 1 : -1;
                            upBtn.classList.toggle('active-up', score === 1);
                            downBtn.classList.toggle('active-down', score === -1);
                            await fetch('/api/feedback', {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json', ...(token && !isGuest ? { 'Authorization': `Bearer ${token}` } : {}) },
                                body: JSON.stringify({ run_id: data.run_id, score })
                            });
                        });
                    });
                    bar.append(upBtn, downBtn);
                    msgRow.querySelector('.msg-col').appendChild(bar);
                }
            } else {
                msgRow = addMessage(data.response, 'assistant', data.run_id || null, data.orders || null);
            }
            if (data.action && data.action.type === 'confirm_cancel') {
                addConfirmButtons(msgRow);
            } else {
                if (data.products && data.products.length) addProductCards(msgRow, data.products);
                if (data.active_filters && data.active_filters.length) addFilterChips(msgRow, data.active_filters);
            }
            if (msgRow.offsetHeight > chatContainer.clientHeight) msgRow.scrollIntoView({ block: 'start' });
        } else if (response.status === 401) {
            localStorage.removeItem('access_token');
            localStorage.removeItem('demo_orders');
            addMessage('Your session has expired. Please sign in again.', 'assistant');
            setTimeout(() => window.location.href = '/static/login.html', 2000);
        } else {
            addMessage(`Something went wrong: ${data.detail || 'Please try again.'}`, 'assistant');
        }
    } catch (error) {
        typingRow.remove();
        addMessage(`Error: ${error.message}`, 'assistant');
    }

    sendButton.disabled = false;
    messageInput.focus();
}

function quickAction(text) {
    messageInput.value = text;
    sendMessage();
    // close mobile sidebar if open
    closeSidebar();
}

async function restoreHistory(sid) {
    try {
        const resp = await fetch(`/messages/${sid}`, token && !isGuest ? { headers: { 'Authorization': `Bearer ${token}` } } : {});
        if (!resp.ok) { localStorage.removeItem('chat_session_id'); showWelcome(); return; }
        const data = await resp.json();
        if (data.messages && data.messages.length > 0) {
            for (const msg of data.messages) addMessage(msg.content, msg.role === 'user' ? 'user' : 'assistant');
            return;
        }
    } catch(e) {}
    showWelcome();
}

function newChat() {
    localStorage.removeItem('chat_session_id');
    sessionId = null;
    chatContainer.innerHTML = '';
    showWelcome();
}

function signIn() { window.location.href = '/static/login.html'; }

function logout() {
    localStorage.removeItem('access_token');
    localStorage.removeItem('demo_orders');
    localStorage.removeItem('pending_session');
    localStorage.removeItem('chat_session_id');
    window.location.href = '/static/chat.html';
}

// ── Mobile sidebar toggle ──
const sidebarEl = document.getElementById('sidebar');
const sidebarOverlay = document.getElementById('sidebarOverlay');
const sidebarToggleBtn = document.getElementById('sidebarToggle');

function openSidebar() {
    sidebarEl.classList.add('sidebar-open');
    sidebarOverlay.classList.add('overlay-visible');
}

function closeSidebar() {
    sidebarEl.classList.remove('sidebar-open');
    sidebarOverlay.classList.remove('overlay-visible');
}

if (sidebarToggleBtn) sidebarToggleBtn.addEventListener('click', openSidebar);
if (sidebarOverlay) sidebarOverlay.addEventListener('click', closeSidebar);

// ── Event listeners for header buttons (injected above) ──
document.addEventListener('click', (e) => {
    const id = e.target.id;
    if (id === 'newChatBtn') newChat();
    else if (id === 'signInBtn') signIn();
    else if (id === 'logoutBtn') logout();
});

// ── Wire up sidebar quick-action buttons ──
document.querySelectorAll('[data-action]').forEach(btn => {
    btn.addEventListener('click', () => quickAction(btn.dataset.action));
});

// ── Init ──
if (sessionId) restoreHistory(sessionId);
else showWelcome();

sendButton.addEventListener('click', sendMessage);
messageInput.addEventListener('keypress', e => { if (e.key === 'Enter') sendMessage(); });
messageInput.focus();

// Expose for inline onclicks (backward compat)
window.quickAction = quickAction;
window.newChat = newChat;
window.signIn = signIn;
window.logout = logout;
