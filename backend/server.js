'use strict';

const http = require('http');
const fs = require('fs');
const path = require('path');
const { URL } = require('url');
const { spawn } = require('child_process');
const readline = require('readline');

const tlc = require('tiktok-live-connector');
const TikTokLiveConnection = tlc.TikTokLiveConnection || tlc.WebcastPushConnection;
const WebcastEvent = tlc.WebcastEvent || {
  CHAT: 'chat',
  LIKE: 'like',
  GIFT: 'gift',
  MEMBER: 'member',
  STREAM_END: 'streamEnd',
};
const ControlEvent = tlc.ControlEvent || {
  CONNECTED: 'connected',
  DISCONNECTED: 'disconnected',
  ERROR: 'error',
};

const PORT = Number(process.env.PORT || 8000);
const ROOT_DIR = path.resolve(__dirname, '..');
const FRONTEND_DIR = path.join(ROOT_DIR, 'frontend');
const CATALOG_CSV = path.join(ROOT_DIR, 'database', 'catalog.csv');
const VENV_PYTHON = path.join(ROOT_DIR, '.venv', 'Scripts', 'python.exe');
const PYTHON_BIN = fs.existsSync(VENV_PYTHON) ? VENV_PYTHON : 'python';
const WORKER_SCRIPT = path.join(ROOT_DIR, 'nlp_pipeline', 'src', 'nlp_worker.py');

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

// ---------- Python NLP Worker Bridge ----------
class NlpWorkerClient {
  constructor() {
    this.proc = null;
    this.ready = false;
    this.reqSeq = 0;
    this.pending = new Map();
    this.start();
  }

  start() {
    this.ready = false;
    const proc = spawn(PYTHON_BIN, [WORKER_SCRIPT], {
      cwd: ROOT_DIR,
      stdio: ['pipe', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
    });
    this.proc = proc;

    const rl = readline.createInterface({ input: proc.stdout });
    rl.on('line', (line) => {
      let msg;
      try {
        msg = JSON.parse(line);
      } catch {
        return;
      }
      if (msg.ready) {
        this.ready = true;
        console.log('[NLP Worker] Ready (LivestreamPipeline loaded)');
        return;
      }
      const entry = this.pending.get(msg.req_id);
      if (!entry) return;
      this.pending.delete(msg.req_id);
      clearTimeout(entry.timer);
      if (msg.ok) entry.resolve(msg.result);
      else entry.reject(new Error(msg.error || 'NLP worker error'));
    });

    proc.stderr.on('data', (chunk) => {
      const text = chunk.toString('utf-8').trim();
      if (text) console.error('[NLP Worker stderr]', text);
    });

    proc.on('exit', (code) => {
      this.ready = false;
      for (const [, entry] of this.pending) {
        clearTimeout(entry.timer);
        entry.reject(new Error(`NLP worker exited (${code})`));
      }
      this.pending.clear();
      setTimeout(() => this.start(), 2000);
    });
  }

  processComment({ user_id, raw_text, timestamp }) {
    return new Promise((resolve, reject) => {
      if (!this.proc || !this.proc.stdin.writable) {
        return reject(new Error('NLP worker not running'));
      }
      const req_id = String(++this.reqSeq);
      const timer = setTimeout(() => {
        this.pending.delete(req_id);
        reject(new Error('NLP worker timeout'));
      }, 10000);
      this.pending.set(req_id, { resolve, reject, timer });
      const payload = JSON.stringify({ req_id, user_id, raw_text, timestamp }) + '\n';
      this.proc.stdin.write(payload);
    });
  }
}

const nlpWorker = new NlpWorkerClient();

// ---------- HTTP Helpers ----------
function setCors(res) {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type');
}

function sendJson(res, status, payload) {
  setCors(res);
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(payload));
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let data = '';
    req.on('data', (chunk) => (data += chunk));
    req.on('end', () => resolve(data));
    req.on('error', reject);
  });
}

function normalizeUsername(raw) {
  return String(raw || '').trim().replace(/^@/, '');
}

function extractUser(data) {
  const u = (data && typeof data.user === 'object' && data.user) || data || {};
  const id = String(u.userId ?? u.id ?? u.uniqueId ?? 'unknown');
  const unique_id = String(u.uniqueId ?? u.unique_id ?? '');
  const nickname = String(u.nickname ?? unique_id ?? id);
  return { id, unique_id, nickname };
}

function extractTs(data) {
  const raw = data?.common?.createTime ?? data?.createTime ?? data?.timestamp;
  const n = Number(raw);
  if (Number.isFinite(n) && n > 0) {
    return n < 1e12 ? n * 1000 : n;
  }
  return Date.now();
}

function extractText(data) {
  const candidates = [data?.comment, data?.content, data?.text, data?.message];
  for (const c of candidates) {
    if (typeof c === 'string' && c.trim()) return c.trim();
  }
  return '';
}

const isRateLimited = (raw) => /rate.?limit|too many|\b429\b/i.test(raw);

// Đổi lỗi kỹ thuật của thư viện thành câu người bán hiểu và biết phải làm gì.
// Thư viện gộp lỗi của nhiều nguồn vào một chuỗi, nên thứ tự kiểm tra là quan trọng.
function explainLiveError(err, username) {
  const raw = [err?.message, err?.cause?.message, err?.cause?.code, err?.code].filter(Boolean).join(' ') || String(err);
  if (/isn't online|user.?offline/i.test(raw)) return `@${username} hiện không phát live.`;
  if (/user_not_found/i.test(raw)) {
    return `Không tìm thấy tài khoản @${username}. Hãy dùng ID trong đường link tiktok.com/@…, không phải tên hiển thị.`;
  }
  if (isRateLimited(raw)) {
    return process.env.SIGN_API_KEY
      ? 'Dịch vụ kết nối TikTok (Euler Stream) đang giới hạn số lần thử.'
      : 'Dịch vụ kết nối TikTok (Euler Stream) đang giới hạn số lần thử vì chưa có khóa API.';
  }
  if (/socket closed|ECONNREFUSED|ECONNRESET|ENOTFOUND|EAI_AGAIN|ETIMEDOUT|EHOSTUNREACH|timed? ?out/i.test(raw)) {
    return 'Máy không kết nối được tới TikTok. Hãy thử đổi mạng, ví dụ phát wifi từ điện thoại.';
  }
  if (/blocked by TikTok/i.test(raw)) return 'TikTok từ chối yêu cầu từ mạng này. Hãy chờ vài phút hoặc đổi mạng.';
  return `Không kết nối được: ${raw.split('\n')[0].slice(0, 200)}`;
}

function loadProductsFromCatalog() {
  if (!fs.existsSync(CATALOG_CSV)) return [];
  const raw = fs.readFileSync(CATALOG_CSV, 'utf-8').replace(/^\uFEFF/, '');
  const lines = raw.split(/\r?\n/).filter(Boolean);
  if (lines.length < 2) return [];
  const seen = new Map();
  // CSV columns: product_id,variant_id,sku_prefix,sku,name,aliases,color,size,base_price,stock_quantity
  for (let i = 1; i < lines.length; i++) {
    const m = lines[i].match(/^(\d+),(\d+),([^,]+),([^,]+),([^,]+),("(?:[^"]|"")*"|[^,]*),([^,]+),([^,]+),(\d+),(\d+)$/);
    if (!m) continue;
    const code = m[3].trim().toUpperCase();
    if (!seen.has(code)) {
      seen.set(code, {
        id: 'cat_' + m[1],
        code,
        name: m[5].trim(),
        price: Number(m[9]) || 0,
      });
    }
  }
  return Array.from(seen.values());
}

// ---------- API Handlers ----------
async function handleLiveStatus(req, res, urlObj) {
  const username = normalizeUsername(urlObj.searchParams.get('username'));
  if (!username) {
    return sendJson(res, 400, { error: 'Missing username' });
  }
  try {
    const conn = new TikTokLiveConnection(username);
    const isLive = typeof conn.fetchIsLive === 'function' ? await conn.fetchIsLive() : false;
    return sendJson(res, 200, { live: isLive ? 1 : 0, username });
  } catch (err) {
    console.error(`[LIVE] Kiểm tra @${username} lỗi: ${err?.message || err}`);
    return sendJson(res, 502, { live: 0, error: explainLiveError(err, username) });
  }
}

async function handleNlpProcess(req, res) {
  try {
    const body = JSON.parse((await readBody(req)) || '{}');
    const result = await nlpWorker.processComment({
      user_id: String(body.user_id || body.user?.id || 'unknown'),
      raw_text: String(body.raw_text || body.text || body.comment || ''),
      timestamp: body.timestamp || new Date().toISOString(),
    });
    return sendJson(res, 200, result);
  } catch (err) {
    return sendJson(res, 500, { error: err?.message || String(err) });
  }
}

function handleLiveStream(req, res, urlObj) {
  const username = normalizeUsername(urlObj.searchParams.get('username'));
  if (!username) {
    return sendJson(res, 400, { error: 'Missing username' });
  }

  setCors(res);
  res.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-cache, no-transform',
    Connection: 'keep-alive',
    'X-Accel-Buffering': 'no',
  });

  const sendEvent = (obj) => {
    if (!res.writableEnded) {
      res.write(`data: ${JSON.stringify(obj)}\n\n`);
    }
  };

  const heartbeat = setInterval(() => {
    if (!res.writableEnded) res.write(': ping\n\n');
  }, 20000);

  let closed = false;
  let reconnectTimer = null;
  let conn = null;
  let failures = 0;

  const cleanup = () => {
    if (closed) return;
    closed = true;
    clearInterval(heartbeat);
    if (reconnectTimer) clearTimeout(reconnectTimer);
    try {
      conn?.disconnect();
    } catch (_) {}
    if (!res.writableEnded) res.end();
  };

  req.on('close', cleanup);

  const connectLive = () => {
    if (closed) return;
    sendEvent({ type: 'system', state: 'connecting', ts: Date.now(), text: `Đang kết nối tới phòng live @${username}…` });
    conn = new TikTokLiveConnection(username, {
      processInitialData: false,
      enableExtendedGiftInfo: false,
      requestPollingIntervalMs: 1000,
    });

    conn.on(WebcastEvent.CHAT, async (data) => {
      const ts = extractTs(data);
      const user = extractUser(data);
      const text = extractText(data);
      if (!text) return; // Bỏ qua sự kiện chat rỗng (sticker/emote không có chữ)
      const ev = { type: 'comment', ts, user, text };
      try {
        const nlp = await nlpWorker.processComment({
          user_id: user.id,
          raw_text: text,
          timestamp: new Date(ts).toISOString(),
        });
        ev.nlp = nlp;
        ev.category = nlp.phan_loai; // DON_HOAN_CHINH | DON_THIEU | TIN_NHAN
        console.log(`[CHAT -> NLP] @${user.nickname}: "${text}" => ${nlp.intent} (${nlp.phan_loai})`);
      } catch (err) {
        ev.nlp_error = err?.message || String(err);
      }
      sendEvent(ev);
    });

    conn.on(WebcastEvent.LIKE, (data) => {
      sendEvent({
        type: 'like',
        ts: extractTs(data),
        user: extractUser(data),
        likeCount: Number(data?.likeCount ?? 1),
        totalLikeCount: Number(data?.totalLikeCount ?? 0),
      });
    });

    conn.on(WebcastEvent.GIFT, (data) => {
      sendEvent({
        type: 'gift',
        ts: extractTs(data),
        user: extractUser(data),
        giftId: data?.giftId ?? null,
        giftName: data?.giftName ?? data?.extendedGiftInfo?.name ?? '',
        repeatCount: Number(data?.repeatCount ?? 1),
      });
    });

    conn.on(WebcastEvent.MEMBER, (data) => {
      sendEvent({
        type: 'join',
        ts: extractTs(data),
        user: extractUser(data),
      });
    });

    conn.on(WebcastEvent.STREAM_END, () => {
      sendEvent({ type: 'system', state: 'ended', ts: Date.now(), text: `Phiên live @${username} đã kết thúc` });
      cleanup();
    });

    conn.on(ControlEvent.ERROR, (err) => {
      sendEvent({
        type: 'system',
        ts: Date.now(),
        text: `Lỗi kết nối TikTok: ${err?.info || err?.message || String(err)}`,
      });
    });

    conn.on(ControlEvent.DISCONNECTED, () => {
      if (!closed) {
        sendEvent({
          type: 'system',
          state: 'error',
          ts: Date.now(),
          text: `Mất kết nối @${username}, tự động kết nối lại sau 3s…`,
        });
        reconnectTimer = setTimeout(connectLive, 3000);
      }
    });

    conn
      .connect()
      .then((state) => {
        failures = 0;
        console.log(`[LIVE] Đã kết nối @${username}`);
        sendEvent({
          type: 'system',
          state: 'connected',
          ts: Date.now(),
          text: `Đã kết nối phòng live @${username} (roomId: ${state?.roomId || 'N/A'}) — đang parse liên tục`,
        });
      })
      .catch((err) => {
        if (closed) return;
        // Giãn dần 5, 10, 20, 40 rồi 60 giây để không dồn dập gọi TikTok.
        // Bị giới hạn số lần thử thì phải chờ hẳn hơn một phút, thử sớm chỉ bị chặn tiếp.
        const backoff = Math.min(60, 5 * 2 ** failures++);
        const wait = isRateLimited(String(err?.message || err)) ? 70 : backoff;
        console.error(`[LIVE] Kết nối @${username} lỗi: ${err?.message || err}`);
        sendEvent({
          type: 'system',
          state: 'error',
          ts: Date.now(),
          text: `${explainLiveError(err, username)} Tự thử lại sau ${wait} giây.`,
          detail: String(err?.message || err).slice(0, 1000),
        });
        reconnectTimer = setTimeout(connectLive, wait * 1000);
      });
  };

  connectLive();
}

function serveStatic(req, res, urlObj) {
  let reqPath = decodeURIComponent(urlObj.pathname);
  if (reqPath === '/') reqPath = '/index.html';
  const filePath = path.normalize(path.join(FRONTEND_DIR, reqPath));
  if (!filePath.startsWith(FRONTEND_DIR)) {
    res.writeHead(403);
    return res.end('Forbidden');
  }
  fs.readFile(filePath, (err, content) => {
    if (err) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      return res.end('Not Found');
    }
    const ext = path.extname(filePath).toLowerCase();
    res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'application/octet-stream' });
    res.end(content);
  });
}

const server = http.createServer((req, res) => {
  if (req.method === 'OPTIONS') {
    setCors(res);
    res.writeHead(204);
    return res.end();
  }

  const urlObj = new URL(req.url, `http://${req.headers.host || 'localhost'}`);

  if (req.method === 'GET' && urlObj.pathname === '/api/live/status') {
    return handleLiveStatus(req, res, urlObj);
  }
  if (req.method === 'GET' && urlObj.pathname === '/api/live/stream') {
    return handleLiveStream(req, res, urlObj);
  }
  if (req.method === 'GET' && urlObj.pathname === '/api/products') {
    return sendJson(res, 200, { products: loadProductsFromCatalog() });
  }
  if (req.method === 'POST' && urlObj.pathname === '/api/nlp/process') {
    return handleNlpProcess(req, res);
  }

  return serveStatic(req, res, urlObj);
});

server.listen(PORT, () => {
  console.log(`TikTok Live Manager server running at http://localhost:${PORT}`);
  console.log(`  - Frontend : http://localhost:${PORT}/`);
  console.log(`  - Products : http://localhost:${PORT}/api/products`);
  console.log(`  - NLP API  : POST http://localhost:${PORT}/api/nlp/process`);
  console.log(`  - Status   : http://localhost:${PORT}/api/live/status?username=<id>`);
  console.log(`  - SSE      : http://localhost:${PORT}/api/live/stream?username=<id>`);
});
