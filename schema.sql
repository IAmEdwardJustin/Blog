-- Edward's Notes — Cloudflare D1 comment schema.
-- Run this once in the D1 console, or with:
--   npx wrangler d1 execute edward-notes-comments --remote --file=./schema.sql

CREATE TABLE IF NOT EXISTS comments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  post_slug TEXT NOT NULL,
  author TEXT NOT NULL,
  content TEXT NOT NULL,
  delete_token_hash TEXT NOT NULL,
  ip_hash TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  CHECK (length(post_slug) BETWEEN 1 AND 160),
  CHECK (length(author) BETWEEN 1 AND 40),
  CHECK (length(content) BETWEEN 1 AND 2000)
);

CREATE INDEX IF NOT EXISTS idx_comments_post_created
  ON comments (post_slug, created_at);

CREATE INDEX IF NOT EXISTS idx_comments_ip_created
  ON comments (ip_hash, created_at);
