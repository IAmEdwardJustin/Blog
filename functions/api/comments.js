/**
 * Cloudflare Pages Function — comments API backed by D1.
 *
 * GET    /api/comments?slug=post-slug
 * POST   /api/comments   { slug, author, content, website? }
 * DELETE /api/comments   { id, token }  (or an admin token)
 *
 * Native JavaScript only. No npm dependencies.
 */

const MAX_NAME = 40;
const MAX_CONTENT = 2000;
const MAX_SLUG = 160;
const MAX_BODY_BYTES = 32 * 1024;
const RATE_WINDOW_MS = 60 * 1000;
const RATE_LIMIT = 3;

const RESPONSE_HEADERS = {
  "Content-Type": "application/json; charset=utf-8",
  "Cache-Control": "no-store",
  "X-Content-Type-Options": "nosniff",
};

function json(payload, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { ...RESPONSE_HEADERS, ...extraHeaders },
  });
}

function fail(status, error, detail) {
  const payload = { error };
  if (detail) payload.detail = detail;
  return json(payload, status);
}

function cleanSlug(value) {
  const slug = String(value || "")
    .normalize("NFC")
    .trim()
    .toLowerCase();
  return /^[\p{L}\p{N}_-]{1,160}$/u.test(slug) && slug.length <= MAX_SLUG
    ? slug
    : "";
}

function cleanAuthor(value) {
  return String(value || "")
    .replace(/[\u0000-\u001f\u007f]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function cleanContent(value) {
  return String(value || "")
    .replace(/\r\n?/g, "\n")
    .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, "")
    .trim();
}

function isSameOrigin(request) {
  const origin = request.headers.get("Origin");
  return origin === new URL(request.url).origin;
}

function tooLarge(request) {
  const length = Number(request.headers.get("Content-Length") || "0");
  return Number.isFinite(length) && length > MAX_BODY_BYTES;
}

async function readJson(request) {
  const contentType = request.headers.get("Content-Type") || "";
  if (contentType.split(";")[0].trim().toLowerCase() !== "application/json") {
    throw new Error("UNSUPPORTED_CONTENT_TYPE");
  }
  const reader = request.body?.getReader();
  const decoder = new TextDecoder();
  let body = "", size = 0;
  while (reader) {
    const {value, done} = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY_BYTES) {
      await reader.cancel();
      throw Object.assign(new Error("BODY_TOO_LARGE"), {status: 413});
    }
    body += decoder.decode(value, {stream:true});
  }
  body += decoder.decode();
  try {
    const payload = JSON.parse(body);
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      throw new Error("INVALID_PAYLOAD");
    }
    return payload;
  } catch {
    const error = new Error("INVALID_JSON");
    error.status = 400;
    throw error;
  }
}

async function sha256Hex(value) {
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(value)
  );
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}

function newToken() {
  const bytes = crypto.getRandomValues(new Uint8Array(24));
  let binary = "";
  bytes.forEach((byte) => {
    binary += String.fromCharCode(byte);
  });
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

function timingSafeEqual(left, right) {
  const a = String(left || "");
  const b = String(right || "");
  if (a.length !== b.length) return false;
  let result = 0;
  for (let index = 0; index < a.length; index += 1) {
    result |= a.charCodeAt(index) ^ b.charCodeAt(index);
  }
  return result === 0;
}

async function clientFingerprint(request, env) {
  const ip =
    request.headers.get("CF-Connecting-IP") ||
    request.headers.get("X-Forwarded-For")?.split(",")[0]?.trim();
  if (!ip) return null;
  const salt = env.COMMENTS_IP_SALT || "edward-notes-default-salt";
  return sha256Hex(`${salt}:${ip}`);
}

function databaseUnavailable(env) {
  return !env || !env.DB;
}

async function readComments(env, slug) {
  const rows = await env.DB.prepare(
    `SELECT id, post_slug AS slug, author, content, created_at
       FROM comments
      WHERE post_slug = ?
      ORDER BY created_at ASC
      LIMIT 200`
  )
    .bind(slug)
    .all();

  const countRow = await env.DB.prepare(
    "SELECT COUNT(*) AS total FROM comments WHERE post_slug = ?"
  )
    .bind(slug)
    .first();

  return {
    comments: Array.isArray(rows.results) ? rows.results : [],
    count: Number(countRow?.total || 0),
    mode: "cloudflare",
  };
}

export async function onRequestGet(context) {
  const { request, env } = context;
  if (databaseUnavailable(env)) {
    return fail(
      503,
      "评论数据库尚未连接",
      "请在 Cloudflare Pages 项目中绑定名为 DB 的 D1 数据库。"
    );
  }

  const url = new URL(request.url);
  const slug = cleanSlug(url.searchParams.get("slug"));
  if (!slug) {
    return fail(400, "缺少或无效的文章 slug");
  }

  try {
    return json(await readComments(env, slug));
  } catch (error) {
    console.error("comments GET failed", error);
    return fail(
      500,
      "读取留言失败",
      "请确认已经执行 schema.sql 创建 comments 表。"
    );
  }
}

export async function onRequestPost(context) {
  const { request, env } = context;
  if (!isSameOrigin(request)) {
    return fail(403, "不允许跨站提交留言");
  }
  if (tooLarge(request)) {
    return fail(413, "留言内容过大");
  }
  if (databaseUnavailable(env)) {
    return fail(
      503,
      "评论数据库尚未连接",
      "请在 Cloudflare Pages 项目中绑定名为 DB 的 D1 数据库。"
    );
  }

  let payload;
  try {
    payload = await readJson(request);
  } catch (error) {
    if (error.status === 413) return fail(413, "留言内容过大");
    if (error.status === 400) return fail(400, "JSON 格式不正确");
    return fail(415, "请使用 application/json 提交留言");
  }

  // Honeypot: real readers never fill this hidden field. Respond as if the
  // comment succeeded so simple bots do not learn that they were rejected.
  if (payload.website) {
    return json({ ok: true, accepted: true }, 202);
  }

  if (![payload.slug, payload.author, payload.content].every(value => typeof value === "string")) {
    return fail(400, "留言字段必须为文本");
  }
  const slug = cleanSlug(payload.slug);
  const author = cleanAuthor(payload.author);
  const content = cleanContent(payload.content);

  if (!slug) return fail(400, "文章 slug 无效");
  if (!author) return fail(400, "请填写你的名字");
  if (!content) return fail(400, "留言内容不能为空");
  if (author.length > MAX_NAME || content.length > MAX_CONTENT) {
    return fail(400, "留言长度超出限制");
  }

  try {
    const fingerprint = await clientFingerprint(request, env);
    const since = new Date(Date.now() - RATE_WINDOW_MS).toISOString();
    const deleteToken = newToken();
    const deleteTokenHash = await sha256Hex(deleteToken);
    const createdAt = new Date().toISOString();
    const result = await env.DB.prepare(
      `INSERT INTO comments
         (post_slug, author, content, delete_token_hash, ip_hash, created_at)
       SELECT ?, ?, ?, ?, ?, ?
       WHERE (SELECT COUNT(*) FROM comments WHERE ip_hash = ? AND created_at >= ?) < ?`
    )
      .bind(slug, author, content, deleteTokenHash, fingerprint, createdAt, fingerprint, since, RATE_LIMIT)
      .run();

    if (result.meta?.changes === 0) {
      return json({ error: "留言太频繁了", detail: "请稍等一分钟再试。" }, 429, { "Retry-After": "60" });
    }
    const id = Number(result?.meta?.last_row_id);
    if (!id) {
      return fail(500, "留言保存后没有返回编号");
    }

    return json(
      {
        ok: true,
        comment: {
          id,
          slug,
          author,
          content,
          created_at: createdAt,
        },
        deleteToken,
        mode: "cloudflare",
      },
      201
    );
  } catch (error) {
    console.error("comments POST failed", error);
    return fail(
      500,
      "留言保存失败",
      "请确认 D1 已完成 schema.sql 初始化，并检查数据库绑定。"
    );
  }
}

export async function onRequestDelete(context) {
  const { request, env } = context;
  const authorization = request.headers.get("Authorization") || "";
  const bearer = /^Bearer (\S+)$/i.exec(authorization)?.[1];
  const admin = bearer || request.headers.get("X-Admin-Token");
  const isAdmin = Boolean(env?.COMMENTS_ADMIN_TOKEN && admin &&
    timingSafeEqual(env.COMMENTS_ADMIN_TOKEN, admin));
  const adminCLI = !request.headers.has("Origin") && bearer && isAdmin;
  if (!isSameOrigin(request) && !adminCLI) {
    return fail(403, "不允许跨站删除留言");
  }
  if (databaseUnavailable(env)) {
    return fail(503, "评论数据库尚未连接");
  }

  const url = new URL(request.url);
  let payload = {};
  if (tooLarge(request)) return fail(413, "请求内容过大");
  if (request.body) {
    try {
      payload = await readJson(request);
    } catch (error) {
      if (error.status === 413) return fail(413, "请求内容过大");
      return fail(400, "删除请求格式不正确");
    }
  }

  const rawId = payload.id ?? url.searchParams.get("id");
  const id = Number(rawId);
  if (!["number","string"].includes(typeof rawId) || !/^[1-9]\d*$/.test(String(rawId)) || !Number.isSafeInteger(id)) {
    return fail(400, "留言编号无效");
  }

  const token =
    payload.token ||
    request.headers.get("X-Delete-Token") ||
    "";
  if (!isAdmin && (typeof token !== "string" || !token)) {
    return fail(403, "缺少删除凭证");
  }

  try {
    const row = await env.DB.prepare(
      "SELECT id, delete_token_hash FROM comments WHERE id = ?"
    )
      .bind(id)
      .first();
    if (!row) return fail(404, "这条留言不存在或已被删除");

    if (!isAdmin) {
      const tokenHash = await sha256Hex(String(token));
      if (!timingSafeEqual(tokenHash, row.delete_token_hash || "")) {
        return fail(403, "删除凭证不正确");
      }
    }

    await env.DB.prepare("DELETE FROM comments WHERE id = ?").bind(id).run();
    return json({ ok: true, deleted: id, mode: "cloudflare" });
  } catch (error) {
    console.error("comments DELETE failed", error);
    return fail(500, "删除留言失败", "请稍后再试，或检查 D1 绑定。");
  }
}

export async function onRequestOptions() {
  return new Response(null, {
    status: 204,
    headers: {
      Allow: "GET, POST, DELETE, OPTIONS",
      ...RESPONSE_HEADERS,
    },
  });
}

export async function onRequest(context) {
  const method = context.request.method.toUpperCase();
  return fail(405, "不支持这个请求方法", `请使用 GET、POST 或 DELETE；收到 ${method}。`);
}
