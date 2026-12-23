(() => {
  'use strict';

  // ---------- tiện ích ----------
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = (n) => Number(n || 0).toLocaleString('vi-VN');
  const money = (n) => num(n) + 'đ';
  const uid = () => Math.random().toString(36).slice(2, 10);
  const pick = (a) => a[Math.floor(Math.random() * a.length)];
  const rand = (a, b) => a + Math.floor(Math.random() * (b - a + 1));
  const escRe = (s) => s.replace(/[.*+?^${}()|[\]\\-]/g, '\\$&');
  const time = (ms) => new Date(ms).toLocaleTimeString('vi-VN');
  const toMs = (v) => {
    const ms = typeof v === 'number' ? v : Date.parse(v);
    return Number.isFinite(ms) ? ms : Date.now();
  };
  const load = (key, fallback) => {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
  };
  const save = (key, value) => {
    try { localStorage.setItem(key, JSON.stringify(value)); }
    catch { toast('Trình duyệt không cho lưu dữ liệu', 'error'); }
  };

  // ---------- trạng thái ----------
  const PRODUCTS_KEY = 'tlm.products.v1';
  const SETTINGS_KEY = 'tlm.settings.v1';
  const RAW_LIMIT = 1000;
  const RAW_TYPES = ['comment', 'purchase', 'gift', 'like', 'join', 'system', 'invalid'];
  const TYPE_ALIAS = { chat: 'comment', message: 'comment', buy: 'purchase', order: 'purchase', member: 'join' };

  const newSession = () => ({
    comments: 0, buys: 0, buyComments: 0, total: 0,
    commenters: new Set(), buyers: new Set(),
    buysByCode: new Map(), orders: new Map(),
  });

  const state = {
    settings: { mode: 'demo', apiBase: 'http://localhost:8000', ...load(SETTINGS_KEY, {}) },
    products: load(PRODUCTS_KEY, [
      { id: uid(), code: 'A01', name: 'Son môi lì', price: 129000 },
      { id: uid(), code: 'A02', name: 'Kem dưỡng da', price: 249000 },
      { id: uid(), code: 'B01', name: 'Áo thun basic', price: 159000 },
    ]),
    session: newSession(),
    sessionId: '',
    tracking: null,
    source: null,
    timer: null,
    raw: [],
    paused: false,
    orderView: 'complete',
    editingId: null,
    scheduled: false,
  };

  const productByCode = (code) => state.products.find((p) => p.code === code);

  function toast(msg, type = '') {
    const el = document.createElement('div');
    el.className = 'toast ' + type;
    el.setAttribute('role', 'status');
    el.textContent = msg;
    $('#toasts').appendChild(el);
    setTimeout(() => el.remove(), 2800);
  }

  // ---------- API: backend thật hoặc demo ----------
  const apiUrl = (path, username) =>
    `${state.settings.apiBase.trim().replace(/\/+$/, '')}${path}?username=${encodeURIComponent(username)}`;

  async function fetchLiveFlag(username) {
    if (state.settings.mode === 'demo') {
      await new Promise((r) => setTimeout(r, 400));
      // Cùng một ID luôn cho cùng kết quả, để dễ thử cả hai trạng thái.
      return [...username].reduce((s, c) => s + c.charCodeAt(0), 0) % 2;
    }
    const res = await fetch(apiUrl('/api/live/status', username));
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const flag = Number((await res.json())?.live);
    if (flag !== 0 && flag !== 1) throw new Error('Backend không trả về live = 0 hoặc 1');
    return flag;
  }

  function readUsername() {
    const username = $('#username').value.trim().replace(/^@/, '');
    if (/^[A-Za-z0-9._]{2,24}$/.test(username)) return username;
    toast('ID không hợp lệ: 2–24 ký tự gồm chữ, số, dấu . và _', 'error');
    return null;
  }

  async function checkLive() {
    const username = readUsername();
    if (!username) return;
    const out = $('#liveResult');
    const btn = $('#btnCheck');
    const demo = state.settings.mode === 'demo';
    btn.disabled = true;
    out.innerHTML = '<span class="muted">Đang kiểm tra…</span>';
    try {
      const flag = await fetchLiveFlag(username);
      out.innerHTML = `<div class="flag ${flag ? 'on' : 'off'}"><span class="flag-num">${flag}</span>
        <div><b>${flag ? 'Đang live' : 'Không live'}</b>
        <div class="muted small">@${esc(username)}${demo ? ' · kết quả giả lập' : ''}</div></div></div>`;
    } catch (e) {
      out.innerHTML = `<span class="badge miss">Không kiểm tra được: ${esc(e.message)}</span>`;
    } finally {
      btn.disabled = false;
    }
  }

  function startTracking() {
    const username = readUsername();
    if (!username) return;
    const { mode } = state.settings;
    const sessionId = `${mode}:${username}`;
    // Đổi tài khoản hoặc nguồn dữ liệu thì bắt đầu phiên mới, tránh trộn số liệu.
    if (state.sessionId !== sessionId) {
      state.session = newSession();
      state.raw = [];
      state.sessionId = sessionId;
    }
    state.tracking = username;
    pushRaw('system', `Bắt đầu theo dõi @${username} (${mode})`);
    if (mode === 'backend') {
      const es = new EventSource(apiUrl('/api/live/stream', username));
      es.onopen = () => { pushRaw('system', 'Đã kết nối luồng'); scheduleRender(); };
      es.onmessage = (e) => ingest(e.data);
      es.onerror = () => {
        pushRaw('system', es.readyState === EventSource.CLOSED
          ? 'Không kết nối được luồng' : 'Mất kết nối, đang thử lại…');
        if (es.readyState === EventSource.CLOSED) stopTracking();
        scheduleRender();
      };
      state.source = es;
    } else {
      const tick = () => {
        ingest(JSON.stringify(demoEvent()));
        state.timer = setTimeout(tick, rand(500, 1200));
      };
      tick();
    }
    scheduleRender();
  }

  function stopTracking() {
    state.source?.close();
    clearTimeout(state.timer);
    if (state.tracking) pushRaw('system', `Dừng theo dõi @${state.tracking}`);
    state.source = state.timer = state.tracking = null;
    scheduleRender();
  }

  // ---------- đọc luồng ----------
  function pushRaw(type, text, ms = Date.now()) {
    state.raw.push({ type, text, time: time(ms) });
    if (state.raw.length > RAW_LIMIT) state.raw.shift();
  }

  // Nhận một đối tượng JSON, một mảng, hoặc nhiều dòng JSON. Trả về số sự kiện hợp lệ.
  function ingest(text) {
    const s = String(text ?? '').trim();
    if (!s) return 0;
    let count = 0;
    const accept = (v) => {
      if (v && typeof v === 'object' && !Array.isArray(v)) { handleEvent(v); count++; }
      else pushRaw('invalid', JSON.stringify(v));
    };
    const acceptAll = (v) => (Array.isArray(v) ? v.forEach(accept) : accept(v));
    let whole;
    let ok = true;
    try { whole = JSON.parse(s); } catch { ok = false; }
    if (ok) acceptAll(whole);
    else {
      for (const line of s.split(/\r?\n/).filter((l) => l.trim())) {
        let v;
        try { v = JSON.parse(line); } catch { pushRaw('invalid', line); continue; }
        acceptAll(v);
      }
    }
    scheduleRender();
    return count;
  }

  function handleEvent(ev) {
    // Hỗ trợ cả schema chuẩn của frontend lẫn payload thô từ TikTok-Live-Connector
    let rawType = String(ev.type || '').toLowerCase();
    if (!rawType) {
      if (typeof ev.comment === 'string') rawType = 'comment';
      else if (ev.giftId != null || ev.giftName) rawType = 'gift';
      else if (ev.likeCount != null) rawType = 'like';
      else rawType = 'unknown';
    }
    const type = TYPE_ALIAS[rawType] || rawType;
    const ms = toMs(ev.ts ?? ev.createTime ?? ev.common?.createTime);
    pushRaw(type, JSON.stringify(ev), ms);

    const ses = state.session;
    ses.total++;
    if (type !== 'comment' && type !== 'purchase') return;

    const user = ev.user && typeof ev.user === 'object' ? ev.user : ev;
    const userKey = String(user.id ?? user.userId ?? user.unique_id ?? user.uniqueId ?? user.nickname ?? 'unknown');
    const text = String(ev.text ?? ev.comment ?? '').normalize('NFC');
    const info = parseInfo(text);
    let items = [];

    if (type === 'comment') {
      ses.comments++;
      ses.commenters.add(userKey);
      if (ev.nlp && typeof ev.nlp === 'object') {
        const intent = String(ev.nlp.intent || '');
        if (intent === 'HUY_DON' || ev.nlp.order?.status === 'CANCELLED') {
          ses.orders.delete(userKey);
          return;
        }
        const parsed = ev.nlp.parsed || {};
        if (parsed.phone) info.phone = cleanPhone(parsed.phone);
        if (parsed.address) info.address = String(parsed.address).trim();
        const nlpItems = Array.isArray(parsed.items) ? parsed.items : [];
        items = nlpItems
          .map((it) => ({
            code: String(it.sku_prefix || it.product_name_raw || '').trim().toUpperCase(),
            qty: Math.max(1, Number(it.so_luong ?? it.quantity) || 1),
          }))
          .filter((it) => it.code);
        if (intent === 'DAT_HANG' || intent === 'SUA_DON') {
          info.name = info.name || user.nickname || userKey;
        }
      } else {
        items = parseItems(text);
      }
    } else {
      for (const k of ['name', 'phone', 'address']) {
        const v = String(ev.buyer?.[k] ?? '').trim();
        if (v) info[k] = v;
      }
      items = ev.product_code
        ? [{ code: String(ev.product_code).trim().toUpperCase(), qty: Math.max(1, Number(ev.quantity) || 1) }]
        : parseItems(text);
    }

    const isNlpOrder = Boolean(ev.nlp && ['DAT_HANG', 'SUA_DON'].includes(ev.nlp.intent));
    const isBuy = type === 'purchase' || items.length > 0 || isNlpOrder;
    if (isBuy) {
      ses.buys++;
      if (type === 'comment') ses.buyComments++;
      ses.buyers.add(userKey);
      for (const it of items) ses.buysByCode.set(it.code, (ses.buysByCode.get(it.code) || 0) + 1);
    }
    if (!isBuy && !Object.keys(info).length) return;

    // Mỗi người mua là một đơn; thông tin ở các comment sau được bổ sung dần.
    let order = ses.orders.get(userKey);
    if (!order) {
      order = { nickname: '', items: new Map(), name: '', phone: '', address: '', updated: ms };
      ses.orders.set(userKey, order);
    }
    order.nickname = user.nickname || order.nickname || userKey;
    order.updated = ms;
    for (const it of items) order.items.set(it.code, it.qty);
    Object.assign(order, info);
    const nlpMissing = ev.nlp?.order?.thieu ?? ev.nlp?.order?.missing_fields;
    if (Array.isArray(nlpMissing)) {
      order.nlpMissing = nlpMissing;
      order.nlpStatus = ev.nlp.order.status;
    }
  }

  // ---------- phân tích comment ----------
  const BUY_WORDS = /(?<!\p{L})(chốt|chot|mua|lấy|lay|đặt|dat|order)(?!\p{L})/iu;
  const QUESTION = /\?|(?<!\p{L})(còn không|còn ko|giá bao nhiêu|bao nhiêu|không mua|hủy|huỷ)(?!\p{L})/iu;

  // "chốt A01 x2" hoặc "A01 2" là mua; câu hỏi như "A01 còn không?" thì không.
  function parseItems(text) {
    if (QUESTION.test(text)) return [];
    const items = [];
    for (const p of state.products) {
      const m = text.match(new RegExp(
        `(?<![\\p{L}\\d])${escRe(p.code)}(?![\\p{L}\\d])(?:\\s*(?:x|sl|\\*)?[\\s:]*(\\d{1,3})(?!\\d))?`, 'iu'));
      if (m && (m[1] || BUY_WORDS.test(text) || text.trim().toUpperCase() === p.code)) {
        items.push({ code: p.code, qty: Math.max(1, Number(m[1]) || 1) });
      }
    }
    return items;
  }

  const cleanPhone = (v) => String(v || '').replace(/[\s.()-]/g, '').replace(/^\+?84/, '0');
  const validPhone = (v) => /^0\d{9}$/.test(cleanPhone(v));

  // Nhận dạng "Tên: ..., SĐT: ..., ĐC: ..."
  function parseInfo(text) {
    const info = {};
    const name = text.match(/(?<!\p{L})(?:họ tên|tên|ten)\s*[:=]\s*([^,;|\n]+)/iu);
    const address = text.match(/(?<!\p{L})(?:địa chỉ|dia chi|đc|dc)\s*[:=]\s*([^;|\n]+)/iu);
    const phone = text.match(/(?<!\d)(?:\+?84|0)(?:[\s.-]?\d){9}(?!\d)/);
    if (name) info.name = name[1].trim();
    if (address) info.address = address[1].trim();
    if (phone) info.phone = cleanPhone(phone[0]);
    return info;
  }

  const NLP_MISSING_LABEL = { phone: 'SĐT', address: 'Địa chỉ', mau: 'Màu sắc', size: 'Kích cỡ' };

  function missingOf(order) {
    if (Array.isArray(order.nlpMissing)) {
      const miss = order.nlpMissing.map((f) => NLP_MISSING_LABEL[f] || f);
      if (!order.items.size && !miss.includes('Sản phẩm')) miss.unshift('Sản phẩm');
      return miss;
    }
    const miss = [];
    if (!order.items.size) miss.push('Sản phẩm');
    for (const code of order.items.keys()) {
      if (!productByCode(code)) miss.push(`Mã ${code} không có trong danh mục`);
    }
    if (!order.name) miss.push('Tên');
    if (!order.phone) miss.push('SĐT');
    else if (!validPhone(order.phone)) miss.push('SĐT không hợp lệ');
    if (!order.address) miss.push('Địa chỉ');
    return miss;
  }

  // ---------- hiển thị ----------
  function scheduleRender() {
    if (state.scheduled) return;
    state.scheduled = true;
    setTimeout(() => { state.scheduled = false; renderAll(); }, 200);
  }

  function renderAll() {
    renderStatus();
    renderStats();
    renderRaw();
    renderOrders();
  }

  function renderStatus() {
    const on = Boolean(state.tracking);
    $('#statusPill').classList.toggle('live', on);
    $('#statusText').textContent = on ? `Đang theo dõi @${state.tracking}` : 'Chưa theo dõi';
    const btn = $('#btnTrack');
    btn.textContent = on ? 'Dừng theo dõi' : 'Bắt đầu theo dõi';
    btn.classList.toggle('primary', !on);
    // Không cho đổi nguồn khi đang chạy.
    for (const id of ['#username', '#mode', '#apiBase']) $(id).disabled = on;
  }

  function renderStats() {
    const s = state.session;
    const pct = (a, b) => (b ? (a / b) * 100 : 0);
    const label = (v) => v.toLocaleString('vi-VN', { maximumFractionDigits: 1 }) + '%';
    $('#sTotal').textContent = num(s.total);
    $('#sComment').textContent = num(s.comments);
    $('#sBuy').textContent = num(s.buys);
    $('#sRate').textContent = s.comments ? label(pct(s.buys, s.comments)) : '–';
    $('#sPeople').textContent = `${num(s.buyers.size)} người mua · ${num(s.commenters.size)} người comment`;

    const plain = s.comments - s.buyComments;
    const other = s.total - plain - s.buys;
    $('#sBar').innerHTML = [['cyan', plain], ['pink', s.buys], ['grey', other]]
      .map(([c, n]) => `<span class="${c}" style="width:${pct(n, s.total)}%"></span>`).join('');

    const qty = new Map();
    for (const o of s.orders.values()) {
      for (const [code, n] of o.items) qty.set(code, (qty.get(code) || 0) + n);
    }
    const rows = [...s.buysByCode].sort((a, b) => b[1] - a[1]);
    $('#sProductBody').innerHTML = rows.map(([code, buys]) => {
      const p = productByCode(code);
      const n = qty.get(code) || 0;
      return `<tr><td><span class="badge code">${esc(code)}</span></td>
        <td>${p ? esc(p.name) : '<span class="muted">Không có trong danh mục</span>'}</td>
        <td class="num">${num(buys)}</td><td class="num">${num(n)}</td>
        <td class="num">${p ? money(p.price * n) : '–'}</td></tr>`;
    }).join('') || '<tr><td colspan="5" class="muted center">Chưa có lượt mua nào</td></tr>';
  }

  function renderProducts() {
    const q = $('#productSearch').value.trim().toLowerCase();
    const list = state.products.filter((p) => `${p.code} ${p.name}`.toLowerCase().includes(q));
    $('#productCount').textContent = state.products.length;
    $('#productBody').innerHTML = list.map((p) => `<tr>
      <td><span class="badge code">${esc(p.code)}</span></td><td>${esc(p.name)}</td>
      <td class="num">${money(p.price)}</td>
      <td class="actions"><button class="btn sm" data-edit="${esc(p.id)}">Sửa</button><button class="btn sm danger" data-del="${esc(p.id)}">Xoá</button></td>
    </tr>`).join('') || `<tr><td colspan="4" class="muted center">${q ? 'Không tìm thấy sản phẩm' : 'Chưa có sản phẩm, hãy thêm ở trên'}</td></tr>`;
  }

  function renderRaw() {
    $('#rawCount').textContent = `${num(state.raw.length)} dòng${state.paused ? ' · đang tạm dừng' : ''}`;
    if (state.paused) return;
    const f = $('#rawFilter').value;
    const rows = state.raw
      .filter((r) => f === 'all' || f === (RAW_TYPES.includes(r.type) ? r.type : 'other'))
      .slice(-300).reverse();
    $('#rawLog').innerHTML = rows.map((r) => {
      const cls = RAW_TYPES.includes(r.type) ? r.type : 'other';
      return `<div class="line t-${cls}"><span class="ts">${esc(r.time)}</span> <span class="tag">${esc(r.type)}</span> ${esc(r.text)}</div>`;
    }).join('') || '<div class="muted">Chưa có dữ liệu. Bắt đầu theo dõi ở tab Tài khoản hoặc nạp JSON ở trên.</div>';
  }

  function renderOrders() {
    const all = [...state.session.orders.values()]
      .map((o) => ({ ...o, missing: missingOf(o) }))
      .sort((a, b) => b.updated - a.updated);
    const complete = all.filter((o) => !o.missing.length);
    const draft = all.filter((o) => o.missing.length);
    $('#cntComplete').textContent = complete.length;
    $('#cntDraft').textContent = draft.length;
    const isDraft = state.orderView === 'draft';
    const field = (k, v) => `<div class="order-field"><span class="k">${k}</span><span class="v">${v ? esc(v) : '<span class="muted">–</span>'}</span></div>`;

    $('#orderList').innerHTML = (isDraft ? draft : complete).map((o) => {
      let total = 0;
      const items = [...o.items].map(([code, n]) => {
        const p = productByCode(code);
        if (p) total += p.price * n;
        return `${code}${p ? ' ' + p.name : ''} × ${n}`;
      }).join(', ');
      return `<article class="order ${isDraft ? 'draft' : ''}">
        <div class="order-head"><span class="order-user">${esc(o.nickname)}</span><span class="muted small">${time(o.updated)}</span></div>
        ${field('Sản phẩm', items)}${field('Tên', o.name)}${field('SĐT', o.phone)}${field('Địa chỉ', o.address)}
        ${isDraft ? `<div class="missing">${o.missing.map((m) => `<span class="badge miss">Thiếu: ${esc(m)}</span>`.replace(/Thiếu: (Mã|SĐT không)/, '$1')).join('')}</div>` : ''}
        <div class="order-total"><span>Tổng</span><span>${money(total)}</span></div>
      </article>`;
    }).join('') || `<div class="empty">${isDraft ? 'Không có đơn nháp' : 'Chưa có đơn hoàn thiện'}</div>`;
  }

  // ---------- sản phẩm: thêm, sửa, xoá ----------
  function setProductForm(p) {
    state.editingId = p?.id ?? null;
    $('#pCode').value = p?.code ?? '';
    $('#pName').value = p?.name ?? '';
    $('#pPrice').value = p?.price ?? '';
    $('#pFormTitle').textContent = p ? `Sửa sản phẩm ${p.code}` : 'Thêm sản phẩm';
    $('#pSubmit').textContent = p ? 'Lưu' : 'Thêm';
    $('#pCancel').hidden = !p;
  }

  function productsChanged() {
    save(PRODUCTS_KEY, state.products);
    renderProducts();
    renderAll();
  }

  function submitProduct(e) {
    e.preventDefault();
    const code = $('#pCode').value.trim().toUpperCase();
    const name = $('#pName').value.trim();
    const price = Number($('#pPrice').value);
    if (!/^[A-Z0-9_-]+$/.test(code)) return toast('Mã chỉ gồm chữ không dấu, số, - và _', 'error');
    if (!name) return toast('Nhập tên sản phẩm', 'error');
    if (!Number.isFinite(price) || price < 0) return toast('Giá không hợp lệ', 'error');
    if (state.products.some((p) => p.code === code && p.id !== state.editingId)) {
      return toast(`Mã ${code} đã tồn tại`, 'error');
    }
    const current = state.products.find((p) => p.id === state.editingId);
    if (current) Object.assign(current, { code, name, price });
    else state.products.push({ id: uid(), code, name, price });
    toast(current ? 'Đã lưu sản phẩm' : 'Đã thêm sản phẩm', 'ok');
    setProductForm(null);
    productsChanged();
  }

  // ---------- dữ liệu demo ----------
  const DEMO_PEOPLE = [
    ['Minh Anh', 'Nguyễn Minh Anh', 'Cầu Giấy, Hà Nội'], ['Bảo Ngọc', 'Trần Bảo Ngọc', 'Quận 1, TP.HCM'],
    ['Tuấn Lê', 'Lê Văn Tuấn', 'Hải Châu, Đà Nẵng'], ['Hà Vy', 'Phạm Hà Vy', 'Ninh Kiều, Cần Thơ'],
    ['Quốc Đỗ', 'Đỗ Anh Quốc', 'TP. Thái Nguyên'], ['Linh Vũ', 'Vũ Thị Linh', 'Lê Chân, Hải Phòng'],
    ['Khánh', 'Hoàng Gia Khánh', 'TP. Vinh, Nghệ An'], ['Thảo My', 'Bùi Thảo My', 'TP. Huế'],
  ];

  function demoEvent() {
    const i = rand(0, DEMO_PEOPLE.length - 1);
    const [nickname, name, address] = DEMO_PEOPLE[i];
    const base = { ts: Date.now(), user: { id: `demo${i + 1}`, nickname } };
    const code = pick(state.products)?.code ?? 'A01';
    const phone = `090000000${i}`;
    const r = Math.random();
    if (r < 0.65) {
      return { type: 'comment', ...base, text: pick([
        `chốt ${code} nha shop`, `${code} x${rand(1, 3)}`, `${code} còn không shop?`,
        `Tên: ${name}, SĐT: ${phone}, ĐC: ${address}`, `SĐT ${phone} gọi mình nhé`,
        'giá bao nhiêu vậy shop?', 'live vui quá', 'shop ở đâu vậy?', 'xin chào mọi người',
      ]) };
    }
    if (r < 0.72) {
      return { type: 'purchase', ...base, product_code: code, quantity: rand(1, 2),
        buyer: Math.random() < 0.5 ? { name, phone, address } : { name } };
    }
    return pick([
      { type: 'like', ...base, count: rand(1, 20) },
      { type: 'gift', ...base, gift: 'Rose', count: rand(1, 5) },
      { type: 'join', ...base },
    ]);
  }

  // ---------- gắn sự kiện ----------
  $('#nav').addEventListener('click', (e) => {
    const item = e.target.closest('[data-tab]');
    if (!item) return;
    $$('.nav-item').forEach((b) => b.classList.toggle('active', b === item));
    $$('.tab').forEach((t) => t.classList.toggle('active', t.id === `tab-${item.dataset.tab}`));
    window.scrollTo(0, 0);
  });

  $('#btnCheck').addEventListener('click', checkLive);
  $('#username').addEventListener('keydown', (e) => { if (e.key === 'Enter') checkLive(); });
  $('#username').addEventListener('input', () => { $('#liveResult').innerHTML = ''; });
  $('#btnTrack').addEventListener('click', () => (state.tracking ? stopTracking() : startTracking()));

  $('#mode').value = state.settings.mode;
  $('#apiBase').value = state.settings.apiBase;
  for (const key of ['mode', 'apiBase']) {
    $('#' + key).addEventListener('change', (e) => {
      state.settings[key] = e.target.value;
      save(SETTINGS_KEY, state.settings);
      $('#liveResult').innerHTML = '';
    });
  }

  $('#productForm').addEventListener('submit', submitProduct);
  $('#pCancel').addEventListener('click', () => setProductForm(null));
  $('#productSearch').addEventListener('input', renderProducts);
  $('#productBody').addEventListener('click', (e) => {
    const btn = e.target.closest('button');
    const p = state.products.find((x) => x.id === (btn?.dataset.edit ?? btn?.dataset.del));
    if (!p) return;
    if (btn.dataset.edit) {
      setProductForm(p);
      $('#pCode').focus();
    } else if (confirm(`Xoá sản phẩm ${p.code} – ${p.name}?`)) {
      state.products = state.products.filter((x) => x !== p);
      if (state.editingId === p.id) setProductForm(null);
      productsChanged();
    }
  });

  $('#rawFilter').addEventListener('change', renderRaw);
  $('#btnPause').addEventListener('click', (e) => {
    state.paused = !state.paused;
    e.target.textContent = state.paused ? 'Tiếp tục' : 'Tạm dừng';
    renderRaw();
  });
  $('#btnClearRaw').addEventListener('click', () => {
    state.raw = [];
    $('#rawLog').innerHTML = '';
    renderRaw();
  });
  $('#btnRawLoad').addEventListener('click', () => {
    const n = ingest($('#rawInput').value);
    toast(n ? `Đã nạp ${n} sự kiện` : 'Không có sự kiện hợp lệ', n ? 'ok' : 'error');
    if (n) $('#rawInput').value = '';
  });

  $('#orderSeg').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-view]');
    if (!btn) return;
    state.orderView = btn.dataset.view;
    $$('#orderSeg button').forEach((b) => b.classList.toggle('on', b === btn));
    renderOrders();
  });

  async function syncProductsFromBackend() {
    try {
      const base = state.settings.apiBase.trim().replace(/\/+$/, '');
      const res = await fetch(`${base}/api/products`);
      if (!res.ok) return;
      const data = await res.json();
      if (!Array.isArray(data.products) || !data.products.length) return;
      const existing = new Set(state.products.map((p) => p.code));
      let added = 0;
      for (const p of data.products) {
        if (!existing.has(p.code)) {
          state.products.push(p);
          existing.add(p.code);
          added++;
        }
      }
      if (added > 0) {
        save(PRODUCTS_KEY, state.products);
        renderProducts();
      }
    } catch {
      // Bỏ qua nếu backend chưa chạy
    }
  }

  renderProducts();
  renderAll();
  syncProductsFromBackend();
})();
