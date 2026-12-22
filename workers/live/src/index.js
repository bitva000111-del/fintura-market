/**
 * Финтура Маркет — сервер прямых эфиров.
 *
 * Секреты хранятся только в настройках работника:
 * - SFU_APP_SECRET
 * - RESEND_API_KEY
 * - SESSION_SECRET
 *
 * Переменные:
 * - SFU_APP_ID
 * - EMAIL_FROM
 * - SITE_ORIGIN
 *
 * Этот серверный каркас не записывает видео.
 */

const json = (data, status = 200) =>
  new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "access-control-allow-origin": "*",
      "access-control-allow-headers": "content-type, authorization",
      "access-control-allow-methods": "GET, POST, DELETE, OPTIONS",
    },
  });

const randomCode = () => String(Math.floor(100000 + Math.random() * 900000));
const bytesToHex = (bytes) => [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("");

async function digest(value) {
  return bytesToHex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)));
}

async function sign(value, secret) {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  return bytesToHex(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(value)));
}

async function getUser(request, env) {
  const token = request.headers.get("authorization")?.replace(/^Bearer\s+/i, "");
  if (!token || !env.DB || !env.SESSION_SECRET) return null;
  const [id, signature] = token.split(".");
  if (!id || !signature) return null;
  const expected = await sign(id, env.SESSION_SECRET);
  if (signature !== expected) return null;
  const row = await env.DB.prepare(
    "SELECT id, email, display_name FROM users WHERE id = ?"
  ).bind(id).first();
  return row || null;
}

async function requestCode(request, env) {
  if (!env.DB || !env.RESEND_API_KEY || !env.EMAIL_FROM) {
    return json({ error: "Вход пока не настроен: не подключена база или почтовая отправка." }, 503);
  }
  const body = await request.json().catch(() => ({}));
  const email = String(body.email || "").trim().toLowerCase();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || email.length > 254) {
    return json({ error: "Укажите правильный адрес электронной почты." }, 400);
  }

  const code = randomCode();
  const codeHash = await digest(email + ":" + code + ":" + env.SESSION_SECRET);
  const expires = Date.now() + 10 * 60 * 1000;
  await env.DB.prepare(
    "INSERT INTO login_codes (email, code_hash, expires_at, attempts) VALUES (?, ?, ?, 0) ON CONFLICT(email) DO UPDATE SET code_hash=excluded.code_hash, expires_at=excluded.expires_at, attempts=0"
  ).bind(email, codeHash, expires).run();

  const sent = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: {
      authorization: "Bearer " + env.RESEND_API_KEY,
      "content-type": "application/json",
    },
    body: JSON.stringify({
      from: env.EMAIL_FROM,
      to: [email],
      subject: "Код входа — Финтура Маркет",
      text: "Ваш код входа: " + code + "\nКод действует 10 минут. Если вы не запрашивали вход, просто проигнорируйте это письмо.",
    }),
  });
  if (!sent.ok) {
    await env.DB.prepare("DELETE FROM login_codes WHERE email = ?").bind(email).run();
    return json({ error: "Не удалось отправить письмо. Проверьте настройки почты." }, 502);
  }
  return json({ ok: true, message: "Код отправлен на вашу почту." });
}

async function verifyCode(request, env) {
  if (!env.DB || !env.SESSION_SECRET) return json({ error: "Вход пока не настроен." }, 503);
  const body = await request.json().catch(() => ({}));
  const email = String(body.email || "").trim().toLowerCase();
  const code = String(body.code || "").trim();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || !/^\d{6}$/.test(code)) {
    return json({ error: "Проверьте почту и шестизначный код." }, 400);
  }

  const row = await env.DB.prepare(
    "SELECT code_hash, expires_at, attempts FROM login_codes WHERE email = ?"
  ).bind(email).first();
  if (!row || row.expires_at < Date.now() || row.attempts >= 5) {
    return json({ error: "Код истёк или больше недоступен. Запросите новый." }, 400);
  }
  const supplied = await digest(email + ":" + code + ":" + env.SESSION_SECRET);
  if (supplied !== row.code_hash) {
    await env.DB.prepare("UPDATE login_codes SET attempts = attempts + 1 WHERE email = ?").bind(email).run();
    return json({ error: "Неверный код." }, 400);
  }

  const id = crypto.randomUUID();
  await env.DB.prepare(
    "INSERT INTO users (id, email, display_name, created_at) VALUES (?, ?, ?, ?) ON CONFLICT(email) DO NOTHING"
  ).bind(id, email, email.split("@")[0], Date.now()).run();
  const user = await env.DB.prepare("SELECT id, email, display_name FROM users WHERE email = ?").bind(email).first();
  const referralCode = String(body.referralCode || "").trim().toUpperCase();
  if (referralCode) {
    const referral = await env.DB.prepare("SELECT user_id FROM referral_codes WHERE code = ?").bind(referralCode).first();
    if (referral && referral.user_id !== user.id) {
      await env.DB.prepare(
        "INSERT INTO referral_links (referred_user_id, referrer_user_id, code, status, reward_cents, created_at) VALUES (?, ?, ?, 'pending', 0, ?) ON CONFLICT(referred_user_id) DO NOTHING"
      ).bind(user.id, referral.user_id, referralCode, Date.now()).run();
    }
  }
  await ensureReferralCode(user.id, env);
  await env.DB.prepare("DELETE FROM login_codes WHERE email = ?").bind(email).run();
  const token = user.id + "." + await sign(user.id, env.SESSION_SECRET);
  return json({ ok: true, token, user });
}

async function ensureReferralCode(userId, env) {
  const existing = await env.DB.prepare("SELECT code FROM referral_codes WHERE user_id = ?").bind(userId).first();
  if (existing) return existing.code;
  const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  for (let attempt = 0; attempt < 8; attempt++) {
    const bytes = crypto.getRandomValues(new Uint8Array(8));
    const code = [...bytes].map((b) => alphabet[b % alphabet.length]).join("");
    try {
      await env.DB.prepare("INSERT INTO referral_codes (code, user_id, created_at) VALUES (?, ?, ?)")
        .bind(code, userId, Date.now()).run();
      return code;
    } catch (error) {
      const raced = await env.DB.prepare("SELECT code FROM referral_codes WHERE user_id = ?").bind(userId).first();
      if (raced) return raced.code;
    }
  }
  throw new Error("Не удалось создать уникальный реферальный код.");
}

async function referralSummary(user, env) {
  if (!env.DB) return json({ error: "База данных ещё не подключена." }, 503);
  const code = await ensureReferralCode(user.id, env);
  const stats = await env.DB.prepare(
    "SELECT COUNT(*) AS invited, SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending, SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END) AS confirmed, COALESCE(SUM(reward_cents), 0) AS earned_cents FROM referral_links WHERE referrer_user_id = ?"
  ).bind(user.id).first();
  return json({
    code,
    link: (env.SITE_ORIGIN || "https://vinturamarket-bhx.pages.dev") + "/?ref=" + encodeURIComponent(code),
    invited: stats?.invited || 0,
    pending: stats?.pending || 0,
    confirmed: stats?.confirmed || 0,
    earnedCents: stats?.earned_cents || 0,
    rewardRate: 3
  });
}

async function sfu(path, method, body, env) {
  if (!env.SFU_APP_ID || !env.SFU_APP_SECRET) {
    return json({ error: "Служба прямых эфиров ещё не подключена." }, 503);
  }
  const response = await fetch(
    "https://rtc.live.cloudflare.com/v1/apps/" + env.SFU_APP_ID + path,
    {
      method,
      headers: {
        authorization: "Bearer " + env.SFU_APP_SECRET,
        "content-type": "application/json",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    }
  );
  const data = await response.json().catch(() => ({}));
  return json(data, response.status);
}

export class LiveRoom {
  constructor(state, env) {
    this.state = state;
    this.env = env;
  }

  async fetch(request) {
    const url = new URL(request.url);
    if (request.headers.get("Upgrade") === "websocket") {
      const pair = new WebSocketPair();
      const [client, server] = Object.values(pair);
      server.serializeAttachment({ name: request.headers.get("x-user-name") || "Гость" });
      this.state.acceptWebSocket(server);
      server.send(JSON.stringify({ type: "ready" }));
      return new Response(null, { status: 101, webSocket: client });
    }
    return json({ error: "Не найдено." }, 404);
  }

  async webSocketMessage(socket, message) {
    let data;
    try { data = JSON.parse(message); } catch { return; }
    const text = String(data.text || "").trim().slice(0, 1000);
    const attachment = socket.deserializeAttachment() || {};
    const name = String(attachment.name || "Гость").trim().slice(0, 40);
    if (!text) return;
    const packet = JSON.stringify({ type: "message", name, text, at: Date.now() });
    for (const client of this.state.getWebSockets()) {
      try { client.send(packet); } catch {}
    }
  }

  async webSocketClose(socket) {
    try { socket.close(); } catch {}
  }
}

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: {
          "access-control-allow-origin": "*",
          "access-control-allow-headers": "content-type, authorization",
          "access-control-allow-methods": "GET, POST, DELETE, OPTIONS",
          "access-control-max-age": "86400",
        },
      });
    }
    const url = new URL(request.url);
    if (url.pathname === "/api/live/health") {
      return json({ ok: true, service: "fintura-live", message: "Сервер прямых эфиров доступен." });
    }
    if (url.pathname === "/api/live/auth/request-code" && request.method === "POST") {
      return requestCode(request, env);
    }
    if (url.pathname === "/api/live/auth/verify" && request.method === "POST") {
      return verifyCode(request, env);
    }
    if (url.pathname === "/api/live/me" && request.method === "GET") {
      const user = await getUser(request, env);
      return user ? json({ user }) : json({ error: "Нужно войти по электронной почте." }, 401);
    }
    if (url.pathname === "/api/referral/me" && request.method === "GET") {
      const user = await getUser(request, env);
      return user ? referralSummary(user, env) : json({ error: "Войдите по электронной почте." }, 401);
    }
    if (url.pathname === "/api/live/streams" && request.method === "GET") {
      if (!env.DB) return json({ error: "База данных ещё не подключена." }, 503);
      const result = await env.DB.prepare(
        "SELECT id, title, host_name, started_at, viewer_count FROM live_streams WHERE status = 'live' ORDER BY started_at DESC"
      ).all();
      return json({ streams: result.results || [] });
    }
    if (url.pathname === "/api/live/streams" && request.method === "POST") {
      const user = await getUser(request, env);
      if (!user) return json({ error: "Сначала войдите по электронной почте." }, 401);
      if (!env.DB) return json({ error: "База данных ещё не подключена." }, 503);
      const body = await request.json().catch(() => ({}));
      const title = String(body.title || "").trim().slice(0, 100);
      if (!title) return json({ error: "Укажите название эфира." }, 400);
      const sessionResponse = await sfu("/sessions/new", "POST", undefined, env);
      const session = await sessionResponse.json();
      if (!sessionResponse.ok || !session.sessionId) return json({ error: "Не удалось начать видеосессию.", details: session }, 502);
      const id = crypto.randomUUID();
      await env.DB.prepare(
        "INSERT INTO live_streams (id, user_id, title, host_name, publisher_session_id, status, started_at, viewer_count) VALUES (?, ?, ?, ?, ?, 'live', ?, 0)"
      ).bind(id, user.id, title, user.display_name, session.sessionId, Date.now()).run();
      return json({ id, sessionId: session.sessionId, message: "Эфир создан. Следующий шаг — подключение камеры." }, 201);
    }
    const endMatch = url.pathname.match(/^\/api\/live\/streams\/([\w-]+)\/end$/);
    if (endMatch && request.method === "POST") {
      const user = await getUser(request, env);
      if (!user || !env.DB) return json({ error: "Нужно войти." }, 401);
      await env.DB.prepare(
        "UPDATE live_streams SET status = 'ended', ended_at = ? WHERE id = ? AND user_id = ? AND status = 'live'"
      ).bind(Date.now(), endMatch[1], user.id).run();
      return json({ ok: true });
    }
    const chatMatch = url.pathname.match(/^\/api\/live\/rooms\/([\w-]+)\/chat$/);
    if (chatMatch) {
      const user = await getUser(request, env);
      if (!user) return json({ error: "Войдите, чтобы писать в чат." }, 401);
      const id = env.LIVE_ROOMS.idFromName(chatMatch[1]);
      const headers = new Headers(request.headers);
      headers.set("x-user-name", user.display_name);
      const roomRequest = new Request(request, { headers });
      return env.LIVE_ROOMS.get(id).fetch(roomRequest);
    }
    return json({ error: "Не найдено." }, 404);
  },
};
