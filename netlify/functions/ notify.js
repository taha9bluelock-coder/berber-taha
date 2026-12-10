// netlify/functions/notify.js
// إرسال إشعارات FCM (HTTP v1) — بلا أي اعتماديات خارجية (يحتاج Node 18+ وهو الافتراضي في Netlify).
//
// المتغيرات المطلوبة (Netlify ← Site configuration ← Environment variables):
//   FIREBASE_SERVICE_ACCOUNT : محتوى ملف مفتاح حساب الخدمة (JSON كاملاً) — سري، لا يوضع في الكود أبداً
//   FIREBASE_WEB_API_KEY     : مفتاح الويب العام (apiKey في firebaseConfig داخل index.html)
//   ADMIN_UID                : معرّف حساب الحلاق (UID) من Firebase Authentication
//                              • إن تُرك فارغاً تعمل الدالة بدون توثيق (مرحلة انتقالية فقط)
// اختيارية:
//   SITE_URL        : رابط الموقع الذي يُفتح عند النقر على إشعار المتصفح
//   ALLOWED_ORIGINS : نطاقات المتصفح المسموحة مفصولة بفاصلة (الافتراضي: نطاقات Capacitor + SITE_URL)
//   HIDE_NAMES      : ضع 1 لإخفاء أسماء الزبائن من الإشعار العام

'use strict';
const crypto = require('crypto');

const MAX_TOKENS = 300;
const BATCH = 20;
const TYPES = ['turn', 'reminder', 'general'];
const TOKEN_RE = /^[A-Za-z0-9_:\-.]{20,600}$/;

// ── حساب الخدمة + توكن الوصول (يُخزَّن بين الطلبات داخل نفس الحاوية) ──
let _sa = null;
function serviceAccount() {
  if (_sa) return _sa;
  const raw = process.env.FIREBASE_SERVICE_ACCOUNT;
  if (!raw) throw new Error('FIREBASE_SERVICE_ACCOUNT غير مضبوط');
  const sa = JSON.parse(raw);
  if (sa.private_key) sa.private_key = sa.private_key.replace(/\\n/g, '\n');
  if (!sa.client_email || !sa.private_key || !sa.project_id) throw new Error('FIREBASE_SERVICE_ACCOUNT غير صالح');
  _sa = sa;
  return sa;
}

const b64u = (b) => Buffer.from(b).toString('base64').replace(/=/g, '').replace(/\+/g, '-').replace(/\//g, '_');

let _tok = { value: null, exp: 0 };
async function accessToken() {
  const now = Math.floor(Date.now() / 1000);
  if (_tok.value && _tok.exp - 60 > now) return _tok.value;
  const sa = serviceAccount();
  const header = b64u(JSON.stringify({ alg: 'RS256', typ: 'JWT' }));
  const claim = b64u(JSON.stringify({
    iss: sa.client_email,
    scope: 'https://www.googleapis.com/auth/firebase.messaging',
    aud: 'https://oauth2.googleapis.com/token',
    iat: now,
    exp: now + 3600
  }));
  const sig = crypto.createSign('RSA-SHA256').update(header + '.' + claim).sign(sa.private_key);
  const assertion = header + '.' + claim + '.' + b64u(sig);
  const res = await fetch('https://oauth2.googleapis.com/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: 'grant_type=' + encodeURIComponent('urn:ietf:params:oauth:grant-type:jwt-bearer') +
          '&assertion=' + encodeURIComponent(assertion)
  });
  const d = await res.json().catch(() => ({}));
  if (!res.ok || !d.access_token) throw new Error('oauth: ' + (d.error_description || d.error || res.status));
  _tok = { value: d.access_token, exp: now + (d.expires_in || 3600) };
  return _tok.value;
}

// ── التحقق من أن الطلب من الأدمن (توكن Firebase Auth) ──
const _adminCache = new Map();           // idToken -> وقت انتهاء الصلاحية بالمللي ثانية
const ADMIN_CACHE_MS = 5 * 60 * 1000;
async function verifyAdmin(event) {
  const adminUid = process.env.ADMIN_UID;
  if (!adminUid) return { ok: true, warn: 'ADMIN_UID غير مضبوط — الطلبات غير موثّقة' };
  const h = event.headers || {};
  const m = /^Bearer\s+(.+)$/i.exec(h.authorization || h.Authorization || '');
  if (!m) return { ok: false, status: 401, error: 'missing token' };
  const hit = _adminCache.get(m[1]);
  if (hit && hit > Date.now()) return { ok: true };
  const key = process.env.FIREBASE_WEB_API_KEY;
  if (!key) throw new Error('FIREBASE_WEB_API_KEY غير مضبوط');
  const r = await fetch('https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=' + encodeURIComponent(key), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ idToken: m[1] })
  });
  if (!r.ok) return { ok: false, status: 401, error: 'invalid token' };
  const d = await r.json().catch(() => ({}));
  const u = d && d.users && d.users[0];
  if (!u || u.localId !== adminUid || u.disabled) return { ok: false, status: 403, error: 'forbidden' };
  if (_adminCache.size > 20) _adminCache.clear();
  _adminCache.set(m[1], Date.now() + ADMIN_CACHE_MS);
  return { ok: true };
}

// ── بناء نص الإشعار (المدخلات تُنقّى هنا ولا يُوثق بالعميل) ──
const clean = (s) => String(s == null ? '' : s)
  .replace(/[\u0000-\u001F\u007F​-‏‪-‮⁦-⁩﻿]/g, '')
  .replace(/\s+/g, ' ').trim().slice(0, 40);

function buildMessage(body) {
  const name = clean(body.name);
  const hide = process.env.HIDE_NAMES === '1';
  let title, text, ttl;
  if (body.type === 'general') {
    if (body.action === 'next') {
      title = hide ? '✂️ القائمة تقدّمت' : '✂️ ' + (name || 'الأول') + ' خلّص!';
      text = 'القائمة تقدّمت — شوف مكانك الآن';
    } else if (body.action === 'delete') {
      title = hide ? '✂️ تحديث في القائمة' : '🗑️ حُذف ' + (name || 'شخص');
      text = 'القائمة تقدّمت — شوف مكانك الآن';
    } else {
      title = '✂️ تحديث في القائمة';
      text = 'شوف مكانك الآن';
    }
    ttl = 120;
  } else if (body.type === 'reminder') {
    if (!name) return null;
    const n = Math.max(1, Math.min(10, parseInt(body.before, 10) || 1));
    title = '⏳ دورك اقترب!';
    text = 'بقي ' + n + (n === 1 ? ' دور' : ' أدوار') + ' قبل ' + name + ' — استعد';
    ttl = 300;
  } else {
    if (!name) return null;
    title = '✂️ دورك جاء يا ' + name + '!';
    text = 'تفضّل للحلاقة الآن 🎉';
    ttl = 300;
  }
  return { title, text, ttl, type: body.type };
}

// ── إرسال رسالة واحدة ──
async function sendOne(token, msg, projectId, at, siteUrl) {
  const res = await fetch('https://fcm.googleapis.com/v1/projects/' + encodeURIComponent(projectId) + '/messages:send', {
    method: 'POST',
    headers: { Authorization: 'Bearer ' + at, 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message: {
        token,
        notification: { title: msg.title, body: msg.text },
        data: { type: msg.type },
        android: { priority: 'HIGH', ttl: msg.ttl + 's', notification: msg.type === 'turn'
          ? { channel_id: 'turn_ring_v2', sound: 'ring', notification_priority: 'PRIORITY_MAX', visibility: 'PUBLIC' }
          : { channel_id: 'turns', sound: 'default' } },
        webpush: {
          headers: { TTL: String(msg.ttl), Urgency: 'high' },
          fcm_options: siteUrl ? { link: siteUrl } : undefined
        }
      }
    })
  });
  if (res.ok) return { ok: true };
  const d = await res.json().catch(() => ({}));
  const err = d.error || {};
  const blob = JSON.stringify(err);
  const dead = res.status === 404 || err.status === 'NOT_FOUND' || /UNREGISTERED/.test(blob) ||
               (res.status === 400 && /registration token/i.test(String(err.message || '')));
  return { ok: false, dead, status: res.status };
}

function corsHeaders(origin) {
  const allowed = (process.env.ALLOWED_ORIGINS || 'https://localhost,capacitor://localhost,http://localhost')
    .split(',').map((s) => s.trim()).filter(Boolean);
  try { if (process.env.SITE_URL) allowed.push(new URL(process.env.SITE_URL).origin); } catch (e) {}
  const h = {
    'Access-Control-Allow-Headers': 'Content-Type, Authorization',
    'Access-Control-Allow-Methods': 'POST, OPTIONS',
    'Vary': 'Origin'
  };
  if (origin && allowed.includes(origin)) h['Access-Control-Allow-Origin'] = origin;
  return h;
}

exports.handler = async function (event) {
  const hdr = event.headers || {};
  const headers = corsHeaders(hdr.origin || hdr.Origin || '');
  const json = (status, obj) => ({
    statusCode: status,
    headers: Object.assign({ 'Content-Type': 'application/json' }, headers),
    body: JSON.stringify(obj)
  });

  if (event.httpMethod === 'OPTIONS') return { statusCode: 204, headers, body: '' };
  if (event.httpMethod !== 'POST') return json(405, { ok: false, error: 'Method Not Allowed' });
  if ((event.body || '').length > 100000) return json(413, { ok: false, error: 'Payload too large' });

  try {
    const tokP = accessToken();          // يبدأ فوراً بالتوازي مع التحقق من الأدمن
    tokP.catch(function () {});          // لا نترك رفضاً غير معالَج إن فشل التحقق أولاً
    const auth = await verifyAdmin(event);
    if (!auth.ok) return json(auth.status, { ok: false, error: auth.error });

    let body;
    try {
      body = JSON.parse(event.isBase64Encoded ? Buffer.from(event.body || '', 'base64').toString() : (event.body || ''));
    } catch (e) { return json(400, { ok: false, error: 'Invalid JSON' }); }
    if (!body || typeof body !== 'object') return json(400, { ok: false, error: 'Invalid body' });

    if (TYPES.indexOf(body.type) === -1) return json(400, { ok: false, error: 'Invalid type' });
    const tokens = Array.from(new Set((Array.isArray(body.tokens) ? body.tokens : [])
      .filter((t) => typeof t === 'string' && TOKEN_RE.test(t))));
    if (!tokens.length) return json(400, { ok: false, error: 'Missing tokens' });
    if (tokens.length > MAX_TOKENS) return json(400, { ok: false, error: 'Too many tokens' });
    const msg = buildMessage(body);
    if (!msg) return json(400, { ok: false, error: 'Missing name' });

    const sa = serviceAccount();
    const at = await tokP;
    const siteUrl = process.env.SITE_URL || '';

    let sent = 0, failed = 0;
    const invalid = [];
    for (let i = 0; i < tokens.length; i += BATCH) {
      const chunk = tokens.slice(i, i + BATCH);
      const results = await Promise.all(chunk.map((t) => sendOne(t, msg, sa.project_id, at, siteUrl).catch(() => ({ ok: false }))));
      results.forEach((r, k) => {
        if (r.ok) sent++;
        else { failed++; if (r.dead) invalid.push(chunk[k]); }
      });
    }
    const out = { ok: true, sent, failed, invalid };
    if (auth.warn) out.warn = auth.warn;
    return json(200, out);
  } catch (e) {
    console.error('notify error:', e && e.message);
    return json(500, { ok: false, error: 'Server error' });
  }
};

exports._test = { buildMessage, clean };
