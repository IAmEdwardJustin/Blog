"""Local article operations. No private records are written to dist or static."""
from __future__ import annotations

from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
import hashlib
import json
import os
import re
import secrets
import urllib.request
import urllib.error

import build
import publisher

BASE = Path(__file__).resolve().parent
POSTS = BASE / "posts"
STATE = BASE / ".studio-state"
TRASH = STATE / "trash"
PENDING = STATE / "pending.json"
REMOVED = STATE / "withdrawn.json"
ACTIONS = {"copy", "pin", "unpin", "draft", "publish", "withdraw", "delete", "restore"}
Error = publisher.PublishError


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + secrets.token_hex(12) + ".tmp")
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def store(path, value):
    write(path, json.dumps(value, ensure_ascii=False).encode())


def read(path):
    return json.loads(path.read_text("utf8")) if path.exists() else {}


def edit_metadata(raw, **fields):
    """Keep unknown keys and both bodies, including the author's whitespace."""
    text = raw.decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in text else "\n"
    match = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?=\r?\n|$)", text, re.S)
    lines = match[1].splitlines() if match else []
    for field, value in fields.items():
        lines = [line for line in lines if not re.match(rf"^{field}\s*:", line, re.I)]
        lines.append(f"{field}: {json.dumps(value, ensure_ascii=False)}")
    body = text[match.end():] if match else nl + nl + text
    return (nl.join(["---", *lines, "---"]) + body).encode("utf8")


def validate_paths():
    for folder in (POSTS, STATE, TRASH):
        if folder.resolve() != folder:
            raise Error("文章目录或回收站路径异常，已停止。")


def recycle_entries():
    validate_paths()
    rows = []
    for item in sorted(TRASH.glob("*.json"), reverse=True):
        if not re.fullmatch(r"[a-f0-9]{32}", item.stem) or item.is_symlink():
            continue
        meta = read(item)
        path = item.with_suffix(".md")
        if path.is_file() and not path.is_symlink():
            rows.append({**meta, "id": item.stem, "version": digest(path)})
    return sorted(rows, key=lambda row: row["removed"], reverse=True)


def mark_published(slug):
    removed = read(REMOVED)
    if removed.pop(slug, None) is not None:
        store(REMOVED, removed)


def tracked_files():
    if not (BASE / ".git").exists():
        raise Error("此目录未连接正式 Git 仓库。")
    return set(publisher.git("ls-tree", "-r", "-z", "--name-only", "HEAD", "--", "posts").split("\0"))


class LiveList(HTMLParser):
    def __init__(self):
        super().__init__()
        self.slugs = set()
        self.revision = ""

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "html":
            self.revision = attr.get("data-deploy", "")
        if tag == "a" and "post-card" in attr.get("class", "").split() and attr.get("data-slug"):
            self.slugs.add(attr["data-slug"])


def online():
    """Use the reader-facing homepage and marker together. Never infer live from draft=false."""
    opener = publisher.site_opener()
    try:
        with opener.open(build.SITE_URL + "/", timeout=6) as response:
            parser = LiveList()
            parser.feed(response.read(4_000_001).decode("utf8"))
        with opener.open(build.SITE_URL + "/studio-version.txt", timeout=6) as response:
            revision = response.read(128).decode().strip()
        if not re.fullmatch("[a-f0-9]{40}", revision) or revision != parser.revision:
            raise Error("首页与版本文件还未同步，请稍后核对。")
        return {"revision": revision, "slugs": sorted(parser.slugs)}
    except (OSError, UnicodeError) as exc:
        raise Error("暂时无法连接官网，未确认线上状态。") from exc


def verify_pages(data):
    from urllib.parse import quote
    revision, slugs, removed = data.get("revision"), data.get("slugs"), data.get("removed")
    if (not isinstance(revision, str) or not re.fullmatch("[a-f0-9]{40}", revision)
            or not isinstance(slugs, list) or not 1 <= len(slugs) <= 4 or type(removed) is not bool):
        return False
    opener = publisher.site_opener()
    for slug in slugs:
        if not isinstance(slug, str) or not slug or build.sanitize_slug(slug) != slug:
            return False
        for prefix in ("/posts/", "/en/posts/"):
            try:
                with opener.open(build.SITE_URL + prefix + quote(slug, safe=""), timeout=5) as response:
                    if removed or response.status != 200 or f'data-deploy="{revision}"'.encode() not in response.read(1024):
                        return False
            except urllib.error.HTTPError as exc:
                exc.close()
                if not removed or exc.code != 404:
                    return False
            except OSError:
                return False
    return True


def snapshot(posts):
    validate_paths()
    removed = read(REMOVED)
    pending = read(PENDING)
    try:
        tracked = tracked_files()
        head = publisher.git("rev-parse", "HEAD")
        changed = set(publisher.git("diff", "--name-only", "-z", "HEAD", "--", "posts").split("\0"))
    except Error:
        tracked = changed = set()
        head = ""
    return {
        "head": head,
        "pending": pending.get("revision", ""),
        "trash": recycle_entries(),
        "files": {p.slug: {
            "version": digest(p.source),
            "tracked": "posts/" + p.source.name in tracked,
            "changed": "posts/" + p.source.name in changed,
            "withdrawn": p.slug in removed,
        } for p in posts},
    }


def selection(payload):
    items = payload.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise Error("请每次选择 1 到 100 篇文章。")
    selected = {}
    for item in items:
        if not isinstance(item, dict):
            raise Error("选择数据无效。")
        name, version = item.get("id"), item.get("version")
        if not isinstance(name, str) or not name or name in selected or not isinstance(version, str):
            raise Error("选择重复或无效。")
        selected[name] = version
    return selected


def confirm_target(payload):
    if payload.get("target") != publisher.settings():
        raise Error("发布目标已变化，请刷新。")
    head = publisher.check_main()
    if payload.get("head") != head:
        raise Error("文章列表已过期，请刷新。")
    return head


def retry(payload):
    pending = read(PENDING)
    rev = pending.get("revision")
    if not rev or payload.get("revision") != rev or payload.get("target") != publisher.settings():
        raise Error("没有匹配的待推送任务。")
    head = publisher.check_main(allow_parent=pending["parent"])
    if head != rev or publisher.git("rev-parse", "HEAD^") != pending["parent"]:
        raise Error("本地提交已变化，请手动核对。")
    publisher.send_revision(rev)
    if not pending["removed"]:
        for slug in pending["slugs"]:
            mark_published(slug)
    PENDING.unlink(missing_ok=True)
    return {"ok": True, "revision": rev, "count": len(pending["slugs"]),
            "slugs": pending["slugs"], "removed": pending["removed"]}


def operate(payload):
    validate_paths()
    action = payload.get("action")
    if action == "retry":
        return retry(payload)
    if not isinstance(action, str) or action not in ACTIONS:
        raise Error("未知的文章操作。")
    selected = selection(payload)
    posts = {p.slug: p for p in build.load_posts()[0]}
    bins = {r["id"]: r for r in recycle_entries()}
    # A plan contains every write or removal and its exact previous bytes.
    before, after = {}, {}
    results = []
    reserved = set(posts)
    removed = read(REMOVED)
    original_removed = removed.copy()
    def plan(path, data):
        if path in after or path.is_symlink() or path.resolve() != path:
            raise Error("存在重复文件或不安全路径。")
        before[path] = path.read_bytes() if path.exists() else None
        after[path] = data

    if action == "restore":
        for key, version in selected.items():
            item = bins.get(key)
            if not item or item["version"] != version:
                raise Error("回收站内容已变化，请刷新。")
            name, slug = item["filename"], item["slug"]
            target = POSTS / name
            if target.parent != POSTS or target.suffix != ".md" or slug in reserved or target.exists() or not re.fullmatch(r"[\w.-]+\.md", name):
                raise Error("同名文章已存在或文件名无效。恢复不会覆盖原文件。")
            reserved.add(slug)
            source = TRASH / (key + ".md")
            plan(target, edit_metadata(source.read_bytes(), draft=True))
            plan(source, None)
            plan(source.with_suffix(".json"), None)
            results.append(slug)
    else:
        for slug, version in selected.items():
            post = posts.get(slug)
            if not post or post.source.is_symlink() or digest(post.source) != version:
                raise Error("文章已在别处修改或移除。请刷新后重新选择。")
    paths = ["posts/" + posts[k].source.name for k in selected] if action != "restore" else []
    tracked = tracked_files() if action in {"withdraw", "delete"} else set()
    remove_paths = [p for p in paths if p in tracked]
    if action == "withdraw" and len(remove_paths) != len(paths):
        raise Error("仅可下架已纳入 main 的文章。本地稿请使用转为草稿。")
    sync = action == "publish" or (action in {"delete", "withdraw"} and bool(remove_paths))
    if sync and payload.get("sync") is not True:
        raise Error("此操作涉及官网，请重新确认。")
    if sync and read(PENDING):
        raise Error("上次推送尚未确认，请先重试或核对。")
    head = confirm_target(payload) if sync else ""
    # A network preflight can take time; recheck every version afterwards.
    for slug, version in selected.items() if action != "restore" else ():
        post = posts[slug]
        raw = post.source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != version:
            raise Error("原文件已发生变化。")
        if action == "copy":
            stem = slug[:65] + "-copy"
            clone = stem
            n = 2
            while clone in reserved:
                clone, n = f"{stem}-{n}", n+1
            reserved.add(clone)
            name = POSTS / f"{post.date_iso}-{clone}.md"
            if name.exists():
                raise Error("副本文件已存在。")
            fields = dict(draft=True, pinned=False, section=post.section or "none")
            if post.title:
                fields["title"] = post.title[:155] + "（副本）"
            if post.title_en:
                fields["title_en"] = post.title_en[:153] + " (copy)"
            if "slug" in build.parse_front_matter(raw.decode("utf8"))[0]:
                fields["slug"] = clone
            plan(name, edit_metadata(raw, **fields))
            results.append(clone)
            continue
        results.append(slug)
        if action == "delete":
            key = secrets.token_hex(16)
            info = dict(slug=slug, title=post.title or post.title_en, filename=post.source.name,
                        section=post.section, removed=datetime.now(build.BEIJING_TIME).isoformat(timespec="seconds"),
                        draft=post.draft, pinned=post.pinned, bilingual=bool(post.content and post.content_en))
            plan(TRASH / (key+".md"), raw)
            plan(TRASH / (key+".json"), json.dumps(info, ensure_ascii=False).encode())
            plan(post.source, None)
        elif action in {"pin","unpin"}:
            plan(post.source, edit_metadata(raw, pinned=action=="pin"))
        else:
            if action == "publish" and not (post.content.strip() or post.content_en.strip()):
                raise Error("请先补全所选文章的正文。")
            plan(post.source, edit_metadata(raw, draft=action!="publish"))
        if action == "publish":
            removed.pop(slug, None)
        elif action in {"withdraw","delete"} and "posts/"+post.source.name in tracked:
            removed[slug] = post.source.name

    if removed != original_removed:
        plan(REMOVED, json.dumps(removed, ensure_ascii=False).encode())
    applied = []
    revision = ""
    try:
        for path, data in after.items():
            if (path.read_bytes() if path.exists() else None) != before[path]:
                raise Error("文件发生变化，已停止操作。")
            if data is None:
                path.unlink()
            else:
                write(path, data)
            applied.append(path)
        build.build_site()
        if sync:
            for path in applied:
                if (path.read_bytes() if path.exists() else None) != after[path]:
                    raise Error("文章或回收站已改变，取消同步。")
            if action == "publish":
                commit_files = list(dict.fromkeys(f for slug in selected
                                    for f in publisher.files_for(build.read_post(posts[slug].source))))
            else:
                commit_files = remove_paths
            revision = publisher.commit_paths(head, commit_files, f"Studio {action}: {len(selected)} post(s)",
                                              deleting=action != "publish")
            store(PENDING, {"revision":revision,"parent":head,"slugs":results,"removed":action!="publish"})
            publisher.send_revision(revision)
            PENDING.unlink(missing_ok=True)
    except Exception:
        # Never undo a created commit or discard files edited outside this transaction.
        if not revision and (not sync or publisher.git("rev-parse", "HEAD") == head):
            for path in reversed(applied):
                actual = path.read_bytes() if path.exists() else None
                if actual != after[path]:
                    continue
                if before[path] is None:
                    path.unlink(missing_ok=True)
                else:
                    write(path,before[path])
            build.build_site()
        raise
    return {"ok":True,"count":len(selected),"slugs":results,"revision":revision,"removed":action!="publish"}
