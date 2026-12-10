// netlify/functions/admin-reset.js
// استعادة / تغيير كلمة مرور الأدمن عبر رمز يصل إلى الإيميل (OTP).
//
// لا يحتاج أي حزمة npm: يستعمل فقط fetch و crypto المدمجين في Node 18+.
//
// الطلبات (POST بصيغة JSON):
//   { action: 'request' }                       → يولّد رمزاً من 6 أرقام ويرسله إلى بريد الأدمن
//   { action: 'verify',  code }                 → يتحقق من الرمز فقط (لا يستهلكه)
//   { action: 'reset',   code, password }       → يتحقق ثم يغيّر كلمة المرور ويستهلك الرمز
//
// الحماية:
//   - الرمز لا يُخزَّن أبداً كما هو، بل HMAC بسرّ في السيرفر → حتى لو كانت قواعد القاعدة مكشوفة لا يمكن استخراجه
//   - صلاحية 10 دقائق، 5 محاولات خاطئة كحدّ أقصى، استعمال مرة واحدة، مقارنة ثابتة الزمن
//   - حدّ للإرسال: مرة كل 60 ثانية و3 مرات في الساعة
//   - كل التحديثات على الحالة بمعاملات ETag حتى لا تُتجاوز الحدود بطلبات متوازية
//   - بريد الأدمن في متغيّر بيئة، لا يظهر في كود الصفحة ولا في أي ردّ
//
// متغيّرات البيئة (Netlify → Site configuration → Environment variables):
//   ADMIN_RESET_EMAIL    بريد الأدمن الذي يصله الرمز                      (إلزامي)
//   RESEND_API_KEY       مفتاح Resend لإرسال البريد                        (إلزامي)
//   RESET_SECRET         نص عشوائي طويل (32+ حرفاً) لتوقيع الرموز         (إلزامي)
//   RESEND_FROM          المرسل، مثال: "Berber Taha <noreply@yourdomain.com>"
//                        الافتراضي: onboarding@resend.dev (يرسل فقط لبريد حساب Resend نفسه)
//   FIREBASE_SERVICE_ACCOUNT   JSON حساب الخدمة (أو base64 له)           (إلزامي، أو الثلاثة التالية)
//   FIREBASE_PROJECT_ID / FIREBASE_CLIENT_EMAIL / FIREBASE_PRIVATE_KEY   بديل عن المتغيّر السابق
//   FIREBASE_DATABASE_URL  الافتراضي https://hlaqe-anis-default-rtdb.firebaseio.com
//   FIREBASE_AUTH_ADMIN  ضع 1 إذا كان الدخول عبر Firebase Authentication (ADMIN_EMAIL في الصفحة غير فارغ)
//   MIN_PASSWORD_LEN     الحدّ الأدنى لطول كلمة المرور الجديدة (الافتراضي 8)

'use strict';
const crypto = require('crypto');

// ── إعدادات ثابتة ────────────────────────────────
const CODE_TTL_MS     = 10 * 60 * 1000;   // صلاحية الرمز
const MAX_ATTEMPTS    = 5;                // محاولات خاطئة قبل إبطال الرمز
const RESEND_GAP_MS   = 60 * 1000;        // أقل فاصل بين إرسالين
const SEND_WINDOW_MS  = 60 * 60 * 1000;   // نافذة حدّ الإرسال
const SEND_PER_WINDOW = 3;                // أقصى عدد إرسالات في النافذة
const PBKDF2_ITER     = 150000;           // يجب أن يطابق ما تستعمله الصفحة (يُخزَّن مع الهاش فتقرؤه الصفحة)
const STATE_PATH      = 'authReset/state';   // خاص بالسيرفر (يجب أن تمنع القواعد قراءته وكتابته)
const CONFIG_PATH     = 'authConfig';        // قراءة عامة، كتابة للسيرفر فقط

const DEFAULT_DB = 'https://hlaqe-anis-default-rtdb.firebaseio.com';

// ── أدوات عامة ───────────────────────────────────
const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Content-Type',
  'Cache-Control': 'no-store'
};
function reply(status, obj) {
  return { statusCode: status, headers: Object.assign({ 'Content-Type': 'application/json; charset=utf-8' }, CORS), body: JSON.stringify(obj) };
}
class HttpError extends Error {
  constructor(status, error, extra) { super(error); this.status = status; this.error = error; this.extra = extra || {}; }
}
function env(name) { return (process.env[name] || '').trim(); }
function b64url(buf) { return Buffer.from(buf).toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); }
function safeEqualHex(a, b) {
  const x = Buffer.from(String(a), 'hex'), y = Buffer.from(String(b), 'hex');
  return x.length === y.length && x.length > 0 && crypto.timingSafeEqual(x, y);
}
function minPasswordLen() {
  const n = parseInt(env('MIN_PASSWORD_LEN'), 10);
  return n >= 6 && n <= 64 ? n : 8;
}

// ── حساب الخدمة + رمز OAuth (بدون مكتبات) ────────
function loadServiceAccount() {
  let raw = env('FIREBASE_SERVICE_ACCOUNT');
  if (raw) {
    try {
      if (raw[0] !== '{') raw = Buffer.from(raw, 'base64').toString('utf8');
      const j = JSON.parse(raw);
      if (j.client_email && j.private_key) {
        return { projectId: j.project_id || env('FIREBASE_PROJECT_ID'), clientEmail: j.client_email, privateKey: String(j.private_key).replace(/\\n/g, '\n') };
      }
    } catch (e) { /* يسقط إلى المتغيّرات المنفصلة */ }
  }
  const pid = env('FIREBASE_PROJECT_ID'), em = env('FIREBASE_CLIENT_EMAIL'), pk = env('FIREBASE_PRIVATE_KEY');
  if (pid && em && pk) return { projectId: pid, clientEmail: em, privateKey: pk.replace(/\\n/g, '\n') };
  return null;
}

let _tok = null; // { value, exp }
async function accessToken(sa) {
  const now = Math.floor(Date.now() / 1000);
  if (_tok && _tok.exp - 60 > now) return _tok.value;
  const header = b64url(JSON.stringify({ alg: 'RS256', typ: 'JWT' }));
  const claim = b64url(JSON.stringify({
    iss: sa.clientEmail,
    scope: 'https://www.googleapis.com/auth/firebase.database https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/cloud-platform',
    aud: 'https://oauth2.googleapis.com/token',
    iat: now, exp: now + 3600
  }));
  const sig = crypto.createSign('RSA-SHA256').update(header + '.' + claim).sign(sa.privateKey);
  const r = await fetch('https://oauth2.googleapis.com/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: 'grant_type=' + encodeURIComponent('urn:ietf:params:oauth:grant-type:jwt-bearer') + '&assertion=' + header + '.' + claim + '.' + b64url(sig)
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok || !j.access_token) throw new Error('oauth failed: ' + r.status + ' ' + (j.error || ''));
  _tok = { value: j.access_token, exp: now + (j.expires_in || 3600) };
  return _tok.value;
}

// ── Realtime Database عبر REST (يتجاوز القواعد بصلاحية حساب الخدمة) ──
function dbBase() { return (env('FIREBASE_DATABASE_URL') || DEFAULT_DB).replace(/\/+$/, ''); }
async function dbGet(sa, path) {
  const r = await fetch(dbBase() + '/' + path + '.json?access_token=' + encodeURIComponent(await accessToken(sa)), {
    headers: { 'X-Firebase-ETag': 'true' }
  });
  if (!r.ok) throw new Error('db get ' + r.status);
  return { val: await r.json(), etag: r.headers.get('etag') };
}
async function dbPut(sa, path, value, etag) {
  const headers = { 'Content-Type': 'application/json' };
  if (etag) headers['if-match'] = etag;
  const r = await fetch(dbBase() + '/' + path + '.json?access_token=' + encodeURIComponent(await accessToken(sa)), {
    method: 'PUT', headers, body: JSON.stringify(value)
  });
  if (r.status === 412) return false;           // تغيّرت القيمة بين القراءة والكتابة
  if (!r.ok) throw new Error('db put ' + r.status);
  return true;
}
// يقرأ الحالة، يطبّق mutate(state) → { state, result }، ويكتب بشرط ETag. يعيد المحاولة عند التعارض.
async function updateState(sa, mutate) {
  for (let i = 0; i < 6; i++) {
    const cur = await dbGet(sa, STATE_PATH);
    const out = mutate(cur.val || {});
    if (out.state === undefined) return out.result;          // لا تغيير مطلوب
    if (await dbPut(sa, STATE_PATH, out.state, cur.etag)) return out.result;
  }
  throw new HttpError(503, 'busy');
}

// ── الرمز ────────────────────────────────────────
function hmacCode(nonce, code) {
  return crypto.createHmac('sha256', env('RESET_SECRET')).update(nonce + ':' + code).digest('hex');
}

// ── البريد (Resend) ──────────────────────────────
async function sendMail(subject, html, text) {
  const r = await fetch('https://api.resend.com/emails', {
    method: 'POST',
    headers: { 'Authorization': 'Bearer ' + env('RESEND_API_KEY'), 'Content-Type': 'application/json' },
    body: JSON.stringify({
      from: env('RESEND_FROM') || 'Berber Taha <onboarding@resend.dev>',
      to: [env('ADMIN_RESET_EMAIL')],
      subject, html, text
    })
  });
  if (!r.ok) {
    const t = await r.text().catch(() => '');
    throw new Error('resend ' + r.status + ' ' + t.slice(0, 200));
  }
}
function codeMail(code) {
  const digits = String(code).split('').join(' ');
  return {
    subject: 'رمز استعادة كلمة المرور: ' + code,
    text: 'رمز التحقق الخاص بك: ' + code + '\nصالح لمدة 10 دقائق ويُستعمل مرة واحدة.\nإذا لم تطلبه فتجاهل هذه الرسالة.',
    html:
      '<div dir="rtl" style="font-family:Segoe UI,Tahoma,Arial,sans-serif;max-width:420px;margin:0 auto;padding:28px;background:#0c1210;color:#e8f0ec;border-radius:20px">' +
      '<div style="font-size:15px;color:#9fb3aa;margin-bottom:6px">Berber Taha</div>' +
      '<div style="font-size:18px;font-weight:600;margin-bottom:18px">رمز استعادة كلمة المرور</div>' +
      '<div dir="ltr" style="font-size:34px;font-weight:700;letter-spacing:.2em;text-align:center;padding:18px;border-radius:16px;background:#16201c;color:#4ade80">' + digits + '</div>' +
      '<p style="font-size:13px;line-height:1.8;color:#9fb3aa;margin:18px 0 0">صالح لمدة 10 دقائق ويُستعمل مرة واحدة فقط.<br>إذا لم تطلب هذا الرمز فتجاهل الرسالة، ولن يتغيّر أي شيء.</p>' +
      '</div>'
  };
}
function changedMail() {
  return {
    subject: 'تم تغيير كلمة مرور لوحة التحكم',
    text: 'تم تغيير كلمة مرور لوحة التحكم للتو. إذا لم تكن أنت، غيّرها فوراً وراجع حساب البريد.',
    html: '<div dir="rtl" style="font-family:Segoe UI,Tahoma,Arial,sans-serif;max-width:420px;margin:0 auto;padding:24px;line-height:1.8">' +
          '<b>تم تغيير كلمة مرور لوحة التحكم للتو.</b><br>إذا لم تكن أنت، غيّرها فوراً وراجع أمان حساب البريد.</div>'
  };
}

// ── تطبيق كلمة المرور الجديدة ────────────────────
async function applyPassword(sa, password) {
  if (env('FIREBASE_AUTH_ADMIN') === '1') {
    // الدخول عبر Firebase Authentication: نحدّث كلمة سر الحساب نفسه
    const tok = await accessToken(sa);
    const base = 'https://identitytoolkit.googleapis.com/v1/projects/' + encodeURIComponent(sa.projectId) + '/accounts';
    const H = { 'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json' };
    const lk = await fetch(base + ':lookup', { method: 'POST', headers: H, body: JSON.stringify({ email: [env('ADMIN_RESET_EMAIL')] }) });
    const lj = await lk.json().catch(() => ({}));
    const uid = lk.ok && lj.users && lj.users[0] && lj.users[0].localId;
    if (!uid) throw new Error('auth lookup failed: ' + lk.status);
    const up = await fetch(base + ':update', { method: 'POST', headers: H, body: JSON.stringify({ localId: uid, password }) });
    if (!up.ok) throw new Error('auth update failed: ' + up.status);
    // إنهاء الجلسات القديمة (غير حرج إن فشل)
    await fetch(base + ':update', { method: 'POST', headers: H, body: JSON.stringify({ localId: uid, validSince: String(Math.floor(Date.now() / 1000)) }) }).catch(() => {});
    return;
  }
  // الدخول القديم (هاش محلي في الصفحة): نخزّن PBKDF2 بملح عشوائي في عقدة عامة القراءة وخاصة الكتابة
  const salt = crypto.randomBytes(16).toString('hex');
  const hash = crypto.pbkdf2Sync(password, salt, PBKDF2_ITER, 32, 'sha256').toString('hex');
  await dbPut(sa, CONFIG_PATH, { algo: 'pbkdf2-sha256', salt, iter: PBKDF2_ITER, hash, v: Date.now() });
}

// ── المعالج ──────────────────────────────────────
async function handle(body) {
  const action = body && body.action;
  if (!['request', 'verify', 'reset'].includes(action)) throw new HttpError(400, 'bad_request');

  const sa = loadServiceAccount();
  if (!env('ADMIN_RESET_EMAIL') || !env('RESET_SECRET') || env('RESET_SECRET').length < 16 || !sa ||
      (action === 'request' && !env('RESEND_API_KEY'))) {
    console.error('admin-reset: missing configuration');
    throw new HttpError(503, 'not_configured');
  }

  // ── طلب إرسال رمز ──
  if (action === 'request') {
    const now = Date.now();
    const code = String(crypto.randomInt(0, 1000000)).padStart(6, '0');
    const nonce = crypto.randomBytes(12).toString('hex');
    // نحجز الإرسال (ونطبّق الحدود) قبل إرسال البريد؛ إن فشل البريد نُرجع الحجز
    const prev = await updateState(sa, function (s) {
      const sends = (s.sends || []).filter(t => now - t < SEND_WINDOW_MS);
      if (s.lastSent && now - s.lastSent < RESEND_GAP_MS) {
        return { result: { limited: true, wait: Math.ceil((RESEND_GAP_MS - (now - s.lastSent)) / 1000) } };
      }
      if (sends.length >= SEND_PER_WINDOW) {
        return { result: { limited: true, wait: Math.ceil((SEND_WINDOW_MS - (now - sends[0])) / 1000) } };
      }
      sends.push(now);
      return {
        state: { h: hmacCode(nonce, code), n: nonce, exp: now + CODE_TTL_MS, att: 0, lastSent: now, sends },
        result: { limited: false }
      };
    });
    if (prev.limited) throw new HttpError(429, 'rate', { wait: prev.wait });
    try {
      const m = codeMail(code);
      await sendMail(m.subject, m.html, m.text);
    } catch (e) {
      console.error('admin-reset: mail failed:', e.message);
      // نُبطل الرمز الذي لم يصل ونحرّر الفاصل حتى يعيد المستخدم المحاولة مباشرة
      await updateState(sa, function (s) {
        const sends = (s.sends || []).slice(0, -1);   // لا نحتسب إرسالاً فشل
        return { state: Object.assign({}, s, { h: null, exp: 0, lastSent: 0, sends }), result: 1 };
      }).catch(() => {});
      throw new HttpError(502, 'send_failed');
    }
    return { ok: true, expiresIn: Math.floor(CODE_TTL_MS / 1000), resendIn: Math.floor(RESEND_GAP_MS / 1000) };
  }

  // ── verify / reset: التحقق من الرمز ──
  const code = String((body && body.code) || '').replace(/\D/g, '');
  if (code.length !== 6) throw new HttpError(400, 'bad_code');

  let password = '';
  if (action === 'reset') {
    password = String(body.password || '');
    if (password.length < minPasswordLen()) throw new HttpError(400, 'weak_password', { min: minPasswordLen() });
    if (password.length > 128) throw new HttpError(400, 'weak_password', { min: minPasswordLen() });
  }

  const now = Date.now();
  const check = await updateState(sa, function (s) {
    if (!s.h || !s.n || !s.exp) return { result: { err: 'no_code' } };
    if (now > s.exp) return { state: Object.assign({}, s, { h: null, exp: 0 }), result: { err: 'expired' } };
    if ((s.att || 0) >= MAX_ATTEMPTS) return { state: Object.assign({}, s, { h: null, exp: 0 }), result: { err: 'locked' } };
    if (safeEqualHex(s.h, hmacCode(s.n, code))) {
      // reset يستهلك الرمز فوراً (قبل التطبيق) حتى لا يمكن إعادة استعماله حتى لو فشل شيء لاحقاً
      return action === 'reset'
        ? { state: Object.assign({}, s, { h: null, exp: 0, att: 0 }), result: { ok: true } }
        : { result: { ok: true } };
    }
    const att = (s.att || 0) + 1;
    if (att >= MAX_ATTEMPTS) return { state: Object.assign({}, s, { att, h: null, exp: 0 }), result: { err: 'locked' } };
    return { state: Object.assign({}, s, { att }), result: { err: 'invalid', left: MAX_ATTEMPTS - att } };
  });

  if (!check.ok) {
    const map = { no_code: 400, expired: 410, locked: 429, invalid: 400 };
    throw new HttpError(map[check.err] || 400, check.err, check.left !== undefined ? { left: check.left } : {});
  }
  if (action === 'verify') return { ok: true };

  try {
    await applyPassword(sa, password);
  } catch (e) {
    console.error('admin-reset: apply failed:', e.message);
    throw new HttpError(500, 'apply_failed');
  }
  try { const m = changedMail(); await sendMail(m.subject, m.html, m.text); } catch (e) { /* إشعار فقط */ }
  return { ok: true };
}

exports.handler = async function (event) {
  if (event.httpMethod === 'OPTIONS') return { statusCode: 204, headers: CORS, body: '' };
  if (event.httpMethod !== 'POST') return reply(405, { ok: false, error: 'method' });
  let body;
  try { body = JSON.parse(event.body || '{}'); } catch (e) { return reply(400, { ok: false, error: 'bad_request' }); }
  try {
    return reply(200, await handle(body));
  } catch (e) {
    if (e instanceof HttpError) return reply(e.status, Object.assign({ ok: false, error: e.error }, e.extra));
    console.error('admin-reset: unexpected:', e && e.message);
    return reply(500, { ok: false, error: 'server' });
  }
};

// للاختبار فقط
exports._internal = { hmacCode, safeEqualHex, PBKDF2_ITER };
