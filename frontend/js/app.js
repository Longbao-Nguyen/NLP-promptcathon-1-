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
  const MESSAGE_LIMIT = 300;
  const RAW_TYPES = ['comment', 'purchase', 'gift', 'like', 'join', 'system', 'invalid'];
  const TYPE_ALIAS = { chat: 'comment', message: 'comment', buy: 'purchase', order: 'purchase', member: 'join' };

  const SAMPLE_PRODUCTS = [
    { code: 'A01', name: 'Son môi lì', price: 129000 },
    { code: 'A02', name: 'Kem dưỡng da', price: 249000 },
    { code: 'B01', name: 'Áo thun basic', price: 159000 },
  ];

  const newSession = () => ({
    comments: 0, buys: 0, buyComments: 0, total: 0,
    commenters: new Set(), buyers: new Set(),
    buysByCode: new Map(), orders: new Map(), messages: [], messageCount: 0,
  });

  const state = {
    settings: { mode: 'demo', apiBase: 'http://localhost:8000', ...load(SETTINGS_KEY, {}) },
    products: load(PRODUCTS_KEY, SAMPLE_PRODUCTS.map((p) => ({ id: uid(), ...p }))),
    session: newSession(),
    sessionId: '',
    tracking: null,
    conn: null, // { state: connecting | connected | error | ended, text }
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
    if (!res.ok) throw new Error((await res.json().catch(() => null))?.error || `HTTP ${res.status}`);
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
      state.conn = { state: 'connecting', text: 'Đang kết nối tới backend…' };
      syncProductsFromBackend();
      const es = new EventSource(apiUrl('/api/live/stream', username));
      es.onopen = () => { pushRaw('system', 'Đã kết nối luồng'); scheduleRender(); };
      es.onmessage = (e) => ingest(e.data);
      es.onerror = () => {
        pushRaw('system', es.readyState === EventSource.CLOSED
          ? 'Không kết nối được luồng' : 'Mất kết nối, đang thử lại…');
        if (es.readyState === EventSource.CLOSED) stopTracking();
        // Khi phiên live kết thúc, server chủ động đóng luồng: giữ nguyên lời báo đó.
        if (state.conn?.state === 'ended') stopTracking();
        else {
          state.conn = { state: 'error', text: `Không kết nối được backend tại ${state.settings.apiBase}. Kiểm tra cửa sổ đang chạy server.js.` };
        }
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
    if (state.conn?.state !== 'ended') state.conn = null;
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

  function addMessage(user, userKey, text, ms) {
    const ses = state.session;
    ses.messageCount++;
    ses.messages.push({ nickname: user.nickname || userKey, text, ms });
    if (ses.messages.length > MESSAGE_LIMIT) ses.messages.shift();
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
    if (type === 'system') {
      if (ev.state) state.conn = { state: String(ev.state), text: String(ev.text || '') };
      return; // thông báo hệ thống không phải sự kiện của phiên live
    }

    const ses = state.session;
    ses.total++;
    if (type !== 'comment' && type !== 'purchase') return;

    const user = ev.user && typeof ev.user === 'object' ? ev.user : ev;
    const userKey = String(user.id ?? user.userId ?? user.unique_id ?? user.uniqueId ?? user.nickname ?? 'unknown');
    const text = String(ev.text ?? ev.comment ?? '').normalize('NFC');
    const info = parseInfo(text);
    let items = [];
    let orderItems = null; // danh sách món hiện có của đơn, lấy từ backend

    if (type === 'comment') {
      ses.comments++;
      ses.commenters.add(userKey);
      if (ev.nlp && typeof ev.nlp === 'object') {
        const intent = String(ev.nlp.intent || '');
        if (intent === 'HUY_DON' || ev.nlp.order?.status === 'CANCELLED') {
          ses.orders.delete(userKey);
          addMessage(user, userKey, text, ms);
          return;
        }
        // Backend đã xếp là tin nhắn thường thì không tạo hay sửa đơn.
        if ((ev.category ?? ev.nlp.phan_loai) === 'TIN_NHAN') {
          addMessage(user, userKey, text, ms);
          return;
        }
        const parsed = ev.nlp.parsed || {};
        if (parsed.phone) info.phone = cleanPhone(parsed.phone);
        if (parsed.address) info.address = String(parsed.address).trim();
        const nlpItems = Array.isArray(parsed.items) ? parsed.items : [];
        items = nlpItems
          .map((it) => ({
            code: String(it.sku_prefix || it.product_name_raw || '').trim().toUpperCase(),
            color: it.mau || '',
            size: it.size || '',
            qty: Math.max(1, Number(it.so_luong ?? it.quantity) || 1),
          }))
          .filter((it) => it.code);
        if (Array.isArray(ev.nlp.order?.items)) orderItems = ev.nlp.order.items;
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
    if (!isBuy && !Object.keys(info).length) {
      addMessage(user, userKey, text, ms);
      return;
    }

    // Mỗi người mua là một đơn; thông tin ở các comment sau được bổ sung dần.
    let order = ses.orders.get(userKey);
    if (!order) {
      order = { nickname: '', items: new Map(), name: '', phone: '', address: '', updated: ms };
      ses.orders.set(userKey, order);
    }
    order.nickname = user.nickname || order.nickname || userKey;
    order.updated = ms;
    // Mỗi mã + màu + size là một dòng sản phẩm riêng.
    if (orderItems) order.items.clear();
    for (const it of orderItems || items) {
      const line = {
        code: String(it.code || '').toUpperCase(),
        name: it.name || '',
        color: it.color || '',
        size: it.size || '',
        qty: Math.max(1, Number(it.qty ?? it.quantity) || 1),
      };
      order.items.set([line.code || line.name, line.color, line.size].join('|').toLowerCase(), line);
    }
    Object.assign(order, info);
    const nlpMissing = ev.nlp?.order?.thieu ?? ev.nlp?.order?.missing_fields;
    if (Array.isArray(nlpMissing)) {
      order.nlpMissing = nlpMissing;
      order.nlpStatus = ev.nlp.order.status;
      order.id = ev.nlp.order.order_id ?? order.id;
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

  const NLP_MISSING_LABEL = { san_pham: 'Sản phẩm', phone: 'SĐT', address: 'Địa chỉ', mau: 'Màu sắc', size: 'Kích cỡ' };

  function missingOf(order) {
    if (Array.isArray(order.nlpMissing)) {
      const miss = order.nlpMissing.map((f) => NLP_MISSING_LABEL[f] || f);
      if (!order.items.size && !miss.includes('Sản phẩm')) miss.unshift('Sản phẩm');
      return miss;
    }
    const miss = [];
    if (!order.items.size) miss.push('Sản phẩm');
    for (const { code } of order.items.values()) {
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
    const conn = state.conn;
    const waiting = on && conn && conn.state !== 'connected';
    $('#statusPill').classList.toggle('live', on && !waiting);
    $('#statusText').textContent = !on ? 'Chưa theo dõi'
      : waiting ? (conn.state === 'error' ? 'Chưa kết nối được' : 'Đang kết nối…')
      : `Đang theo dõi @${state.tracking}`;
    const box = $('#connStatus');
    box.hidden = !conn;
    box.className = `conn-status ${conn?.state || ''}`;
    if (box.textContent !== (conn?.text || '')) box.textContent = conn?.text || '';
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
      for (const it of o.items.values()) {
        const code = it.code || it.name;
        qty.set(code, (qty.get(code) || 0) + it.qty);
      }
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

  /** "A01 áo thun cotton cổ tròn - Tím - Size M" */
  function lineTitle(it) {
    return [
      [it.code, productByCode(it.code)?.name || it.name].filter(Boolean).join(' '),
      it.color && it.color[0].toUpperCase() + it.color.slice(1),
      it.size && (/^\p{L}{5,}$/u.test(it.size) ? it.size : `Size ${it.size.toUpperCase()}`),
    ].filter(Boolean).join(' - ');
  }

  // ---------- hóa đơn ----------
  function invoiceNumber(order) {
    const d = new Date(order.updated);
    const ymd = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`;
    // Đơn từ backend có mã đơn; đơn demo thì dùng giờ cập nhật.
    const tail = order.id != null ? String(order.id).padStart(5, '0') : String(order.updated).slice(-6);
    return `HD-${ymd}-${tail}`;
  }

  function openInvoice(userKey) {
    const order = state.session.orders.get(userKey);
    if (!order || missingOf(order).length) return toast('Đơn chưa đủ thông tin để xuất hóa đơn');
    const lines = [...order.items.values()].map((it) => ({ ...it, price: productByCode(it.code)?.price }));
    const noPrice = lines.find((l) => !(l.price > 0));
    if (noPrice) return toast(`Chưa có giá cho ${noPrice.code || noPrice.name}`);

    const { shopName, shopAddress, shopPhone } = state.settings;
    const shop = (shopName || '').trim() || (state.tracking ? `@${state.tracking}` : 'Cửa hàng');
    const total = lines.reduce((s, l) => s + l.price * l.qty, 0);
    const count = lines.reduce((s, l) => s + l.qty, 0);
    const no = invoiceNumber(order);
    const row = (k, v) => `<div class="kv"><span>${k}</span><span>${esc(v)}</span></div>`;

    $('#invoicePaper').innerHTML = `
      <header>
        <h2>${esc(shop)}</h2>
        ${[shopAddress, shopPhone].filter((v) => v && v.trim()).map((v) => `<div>${esc(v)}</div>`).join('')}
      </header>
      <h3>Hóa đơn bán hàng</h3>
      <section>${row('Số', no)}${row('Ngày', new Date(order.updated).toLocaleString('vi-VN'))}</section>
      <section>
        ${lines.map((l) => `<div class="bill-line">
          <div class="bill-main"><b>${esc(productByCode(l.code)?.name || l.name)}</b><b>${money(l.price * l.qty)}</b></div>
          <div>${esc([l.color && `Màu: ${l.color}`, l.size && `Size: ${l.size.toUpperCase()}`].filter(Boolean).join(' · '))}</div>
          <div>Mã: ${esc(l.code)}</div>
          <div>${num(l.qty)} × ${money(l.price)}</div>
        </div>`).join('')}
      </section>
      <section>
        ${row('Số lượng sản phẩm', num(count))}
        <div class="kv grand"><span>Tổng cộng</span><span>${money(total)}</span></div>
      </section>
      <section>
        <b>Người nhận</b>
        <div>${esc(order.name)}</div><div>${esc(order.phone)}</div><div>${esc(order.address.replace(/^[\s,]+/, ''))}</div>
      </section>
      <footer>
        <div>Cảm ơn bạn đã mua hàng!</div>
        <small>Chưa gồm phí giao hàng. Phiếu này không thay thế hóa đơn GTGT.</small>
      </footer>`;
    $('#invoice').dataset.no = no;
    $('#invoice').showModal();
  }

  function printInvoice() {
    // Trình duyệt lấy tiêu đề trang làm tên file PDF
    const title = document.title;
    document.title = $('#invoice').dataset.no;
    window.addEventListener('afterprint', () => { document.title = title; }, { once: true });
    window.print();
  }

  function renderOrders() {
    const all = [...state.session.orders]
      .map(([key, o]) => ({ ...o, key, missing: missingOf(o) }))
      .sort((a, b) => b.updated - a.updated);
    const complete = all.filter((o) => !o.missing.length);
    const draft = all.filter((o) => o.missing.length);
    $('#cntComplete').textContent = complete.length;
    $('#cntDraft').textContent = draft.length;
    $('#cntMessage').textContent = num(state.session.messageCount);
    if (state.orderView === 'message') {
      $('#orderList').innerHTML = [...state.session.messages].reverse().map((m) => `<article class="order">
        <div class="order-head"><span class="order-user">${esc(m.nickname)}</span><span class="muted small">${time(m.ms)}</span></div>
        <div>${esc(m.text)}</div></article>`).join('') || '<div class="empty">Chưa có tin nhắn</div>';
      return;
    }
    const isDraft = state.orderView === 'draft';
    const field = (k, v) => `<div class="order-field"><span class="k">${k}</span><span class="v">${v ? esc(v) : '<span class="muted">–</span>'}</span></div>`;

    $('#orderList').innerHTML = (isDraft ? draft : complete).map((o) => {
      let total = 0;
      const items = [...o.items.values()].map((it) => {
        const p = productByCode(it.code);
        if (p) total += p.price * it.qty;
        return `<div class="order-item">${field('Sản phẩm', lineTitle(it))}${field('Số lượng', String(it.qty))}</div>`;
      }).join('') || field('Sản phẩm', '');
      return `<article class="order ${isDraft ? 'draft' : ''}">
        <div class="order-head"><span class="order-user">${esc(o.nickname)}</span><span class="muted small">${time(o.updated)}</span></div>
        ${items}${field('Tên', o.name)}${field('SĐT', o.phone)}${field('Địa chỉ', o.address)}
        ${isDraft ? `<div class="missing">${o.missing.map((m) => `<span class="badge miss">Thiếu: ${esc(m)}</span>`.replace(/Thiếu: (Mã|SĐT không|Màu &#39;|Size &#39;|Sản phẩm &#39;|Không có)/, '$1')).join('')}</div>` : ''}
        <div class="order-total"><span>Tổng</span><span>${money(total)}</span></div>
        ${isDraft ? '' : `<button class="btn sm invoice-btn" data-invoice="${esc(o.key)}">Xuất hóa đơn</button>`}
      </article>`;
    }).join('') || `<div class="empty">${isDraft ? 'Không có đơn thiếu dữ liệu' : 'Chưa có đơn hoàn thiện'}</div>`;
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

  for (const key of ['shopName', 'shopAddress', 'shopPhone']) {
    $('#' + key).value = state.settings[key] || '';
    $('#' + key).addEventListener('change', (e) => {
      state.settings[key] = e.target.value.trim();
      save(SETTINGS_KEY, state.settings);
    });
  }
  $('#orderList').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-invoice]');
    if (btn) openInvoice(btn.dataset.invoice);
  });
  $('#btnInvoiceClose').addEventListener('click', () => $('#invoice').close());
  $('#btnInvoicePrint').addEventListener('click', printInvoice);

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
      // Bỏ sản phẩm mẫu chưa sửa nếu trùng mã với danh mục thật (A01 "Son môi lì" che mất áo thun).
      const real = new Set(data.products.map((p) => p.code));
      state.products = state.products.filter((p) => !(real.has(p.code) && SAMPLE_PRODUCTS.some((s) =>
        s.code === p.code && s.name === p.name && s.price === p.price)));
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

  // Tab Luồng raw chỉ dành cho kiểm thử: mở trang với ?debug=1 để hiện lại.
  if (new URLSearchParams(window.location.search).get('debug') === '1') $('#navRaw').hidden = false;

  renderProducts();
  renderAll();
  syncProductsFromBackend();
})();
