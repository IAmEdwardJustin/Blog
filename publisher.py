"""Publish one saved article from the existing Git worktree, without a force push."""
import json
import os
from datetime import datetime
from pathlib import Path
import re
import subprocess
import threading
import time
import urllib.request
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlsplit

import build

BASE = Path(__file__).resolve().parent
REPO = "IAmEdwardJustin/Blog"
ORIGIN = "https://github.com/" + REPO
LOCK = threading.Lock()
STATE = BASE / ".studio-state"
PUBLISH_LOG = STATE / "publish-log.json"
LOG_LIMIT = 50


class PublishError(Exception):
    pass


def settings():
    return {"repo": REPO, "branch": "main", "site": build.SITE_URL}


def read_log():
    """读取本地发布日志；文件缺失或损坏时返回空列表，不抛错。"""
    try:
        rows = json.loads(PUBLISH_LOG.read_text("utf8"))
    except (OSError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)][-LOG_LIMIT:]


def last_publish():
    """最近一次生成过提交的发布记录（含撤销）；暂无记录时返回 None。"""
    for row in reversed(read_log()):
        revision = str(row.get("revision") or "")
        if re.fullmatch("[a-f0-9]{7,40}", revision) and row.get("status") in {"pushed", "committed"}:
            return row
    return None


def log_publish(slug, title, revision, status, files, seconds, kind="publish", note=""):
    """追加一条发布记录，保留最近 LOG_LIMIT 条。磁盘不可写时静默失败。"""
    try:
        count = max(0, int(files or 0))
        spent = round(max(0.0, float(seconds or 0.0)), 1)
    except (TypeError, ValueError):
        count, spent = 0, 0.0
    row = {
        "time": datetime.now(build.BEIJING_TIME).isoformat(timespec="seconds"),
        "kind": kind,
        "slug": str(slug or "")[:160],
        "title": str(title or "")[:160],
        "revision": str(revision or ""),
        "status": status if status in {"pushed", "committed", "failed"} else "failed",
        "files": count,
        "seconds": spent,
        "note": str(note or "")[:160],
    }
    tmp = None
    try:
        rows = read_log()
        rows.append(row)
        data = json.dumps(rows[-LOG_LIMIT:], ensure_ascii=False, indent=2).encode("utf8") + b"\n"
        STATE.mkdir(parents=True, exist_ok=True)
        tmp = PUBLISH_LOG.with_name("." + PUBLISH_LOG.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, PUBLISH_LOG)
        return True
    except (OSError, ValueError):
        return False
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def git(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1")
    try:
        result = subprocess.run(
            ["git", "-c", "core.quotePath=false", *args], cwd=BASE, env=env,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PublishError("Git 未启动或超时，请核对本地 Git 和网络。") from exc
    if result.returncode:
        raise PublishError(f"Git {args[0]} 未完成，请检查仓库、登录权限和网络。")
    return result.stdout.decode("utf8").strip()


def check_main(allow_parent=None):
    if Path(git("rev-parse", "--show-toplevel")).resolve() != BASE or git("branch", "--show-current") != "main":
        raise PublishError("请在博客仓库的 main 分支操作。")
    for flags in ((), ("--push",)):
        urls = git("remote", "get-url", *flags, "--all", "origin").splitlines()
        if len(urls) != 1 or urls[0].removesuffix(".git") != ORIGIN:
            raise PublishError("origin 不是本站 GitHub 仓库，已停止。")
    for name in ("MERGE_HEAD", "REBASE_HEAD", "rebase-merge", "rebase-apply",
                 "CHERRY_PICK_HEAD", "REVERT_HEAD", "sequencer"):
        if (BASE / git("rev-parse", "--git-path", name)).exists():
            raise PublishError("检测到未完成的 Git 操作，请先处理。")
    if git("diff", "--cached", "--name-only") or git("ls-files", "-u"):
        raise PublishError("有暂存内容或未解决的冲突，请先处理。")
    if git("ls-files", "--deleted", "--", "posts"):
        raise PublishError("检测到文章改名或删除，请先在 Git 中确认变更。")
    head = git("rev-parse", "HEAD")
    remote = git("ls-remote", "--heads", "origin", "refs/heads/main")
    if remote not in {h + "\trefs/heads/main" for h in (head,allow_parent) if h}:
        raise PublishError("本地与远端 main 不同步，请先核对提交并同步。")
    return head


class Images(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        if tag != "img":
            return
        src = urlsplit(dict(attrs).get("src") or "")
        if src.netloc or src.scheme:
            return
        name = unquote(src.path).removeprefix("../").lstrip("/")
        if name.startswith("static/images/"):
            self.paths.add(name)


def files_for(post):
    article = post.source.relative_to(BASE).as_posix()
    if post.draft or post.source.is_symlink() or post.source.resolve().parent != BASE / "posts":
        raise PublishError("请检查文章文件或草稿状态。")
    images = Images()
    body, _ = build.markdown_to_html(post.content, "../")
    images.feed(body)
    if post.content_en:
        images.feed(build.markdown_to_html(post.content_en, "../")[0])
    if post.cover:
        images.handle_starttag("img", [("src", build.resolve_cover(post.cover, "../"))])
    paths = [article]
    if post.cover and post.cover.startswith("static/portfolio/"):
        import media_library
        from creation_common import sha256_file
        name = post.cover
        file = BASE / name
        if not (file.resolve()==file and file.parent==BASE/"static/portfolio" and file.is_file()
                and file.suffix.lower() in {".png",".jpg",".jpeg",".webp"}):
            raise PublishError("请重新选择有效的素材库封面")
        if git("ls-files","--",name):
            if git("diff","--name-only","HEAD","--",name):
                raise PublishError("共享封面已修改，请先核对引用")
        else:
            digest = sha256_file(file)
            if not any(p.get("path")==name and p.get("sha256")==digest
                       for p in (a.get("public") or {} for a in media_library.list_assets(BASE))):
                raise PublishError("封面尚未确认公开或内容已改变")
            paths.append(name)
    for name in sorted(images.paths):
        file = BASE / name
        if (file.resolve().parent != BASE / "static/images" or file.is_symlink()
                or not file.is_file() or file.relative_to(BASE).as_posix() != name):
            raise PublishError("文章引用的本地图片路径无效或文件不存在。")
        if git("ls-files", "--", name):
            if git("diff", "--name-only", "HEAD", "--", name):
                raise PublishError("文章引用了已修改的旧图片，请先手动核对。")
            continue
        if file.suffix.lower() not in {".jpg", ".jpeg", ".gif", ".png", ".webp"}:
            raise PublishError("自动发布仅支持新增的 PNG、JPEG、GIF 和 WebP 图片。")
        paths.append(name)
        from workbench import verified
        paths.extend(verified(BASE,file))
    # Only include rendered attachments, never examples inside code fences.
    rendered = body + (build.markdown_to_html(post.content_en, "../")[0] if post.content_en else "")
    media = set(re.findall(r'<a href="\.\./static/media/(asset-[a-f0-9]{24}\.(?:mp3|pdf|mid|musicxml))" download>',rendered))
    for filename in sorted(media):
        path="static/media/"+filename
        source=BASE/path
        if not source.is_file() or source.resolve()!=source:
            raise PublishError("作品附件缺失或路径异常")
        if not git("ls-files","--",path):
            paths.append(path)
        elif git("diff","--name-only","HEAD","--",path):
            raise PublishError("已发布附件有变化，请另存新文件")
    return list(dict.fromkeys(paths))


def _page_rows(post):
    """按现有 URL 规则推导会受影响的页面，不联网。"""
    site = build.SITE_URL.rstrip("/")
    rows = [
        {"label": "中文文章页", "path": "/posts/" + quote(post.slug, safe="")},
        {"label": "中文首页", "path": "/"},
    ]
    if post.content_en:
        rows.append({"label": "英文文章页", "path": "/en/posts/" + quote(post.slug, safe="")})
    rows.append({"label": "英文首页", "path": "/en/"})
    if post.section in build.SECTIONS:
        section_zh, section_en, _ = build.SECTIONS[post.section]
        rows.append({"label": "中文栏目 · " + section_zh, "path": "/sections/" + post.section})
        rows.append({"label": "英文栏目 · " + section_en, "path": "/en/sections/" + post.section})
    return [{"url": site + row["path"], **row} for row in rows]


def audit_build(output):
    from tools.check_public_assets import audit, load_draft_titles
    report = audit(output, draft_titles=load_draft_titles(BASE / "posts"))
    if not report["ok"]:
        raise PublishError("公开资产审计失败，请核对私稿、素材或敏感信息后重试")


def article_manifest(post):
    from creation_common import sha256_file
    return {name: sha256_file(BASE/name) for name in files_for(post)}


def impact(slug):
    """只读预览：将提交的文件、受影响的页面、上次发布与前置条件。"""
    slug = str(slug or "")
    result = {"slug": slug, "title": "", "ok": False, "reason": "", "files": [],
              "pages": [], "last": None, "head": "", "target": settings()}
    if not slug or build.sanitize_slug(slug) != slug:
        result["reason"] = "文章网址标识无效。"
        return result
    try:
        posts, _ = build.load_posts()
    except build.BuildError as exc:
        result["reason"] = str(exc)
        return result
    post = next((item for item in posts if item.slug == slug), None)
    if post is None:
        result["reason"] = "找不到这篇文章，请刷新文章列表后重试。"
        return result
    result["title"] = post.title or post.title_en or slug
    result["pages"] = _page_rows(post)
    result["last"] = last_publish()
    try:
        paths = files_for(post)
        changed = set(git("diff", "--name-only", "HEAD", "--", *paths).splitlines()) if paths else set()
        rows = [{"path": path, "new": not git("ls-files", "--", path), "changed": path in changed}
                for path in paths]
    except (PublishError, build.BuildError) as exc:
        result["reason"] = str(exc)
        return result
    result["files"] = rows
    if not any(row["new"] or row["changed"] for row in rows):
        result["reason"] = "这篇文章与当前 main 一致，没有需要发布的改动。"
        return result
    try:
        result["head"] = check_main()
    except PublishError as exc:
        result["reason"] = str(exc)
        return result
    result["ok"] = True
    return result


def push(post, on_commit=None):
    head = check_main()
    paths = files_for(post)
    started = time.monotonic()
    revision = commit_paths(head, paths, "Publish " + post.slug)
    if on_commit:
        on_commit(head, revision)
    title = post.title or post.title_en
    try:
        send_revision(revision)
    except PublishError:
        log_publish(post.slug, title, revision, "committed", len(paths), time.monotonic() - started)
        raise
    log_publish(post.slug, title, revision, "pushed", len(paths), time.monotonic() - started)
    return revision


def commit_paths(head, paths, message, deleting=False):
    if not paths or (not deleting and not git("status", "--porcelain", "--", *paths)):
        raise PublishError("所选文章没有可提交的改动。")
    if git("rev-parse", "HEAD") != head or git("branch", "--show-current") != "main" or git("diff","--cached","--name-only"):
        raise PublishError("分支或暂存区已更新，请重新检查。")
    # Limit every operation to the paths selected by the server.
    new = []
    if not deleting:
        new = git("ls-files","--others","--exclude-standard","-z","--",*paths).strip("\0").split("\0")
        new = [name for name in new if name]
        if new:
            git("add", "--intent-to-add", "--", *new)
    try:
        if deleting:
            # Leave withdrawn drafts on disk throughout the transaction.
            git("rm", "--cached", "--", *paths)
            staged = git("diff", "--cached", "--no-renames", "--name-only", "-z")
            if (set(staged.rstrip("\0").split("\0")) != set(paths)
                    or git("diff", "--cached", "--no-renames", "--diff-filter=d", "--name-only")):
                raise PublishError("暂存区发生变化，取消移除。")
            git("commit", "-m", message)
        else:
            git("commit", "--only", "-m", message, "--", *paths)
    except PublishError:
        if deleting and git("rev-parse", "HEAD") == head:
            deleted = git("diff", "--cached", "--no-renames", "--diff-filter=D", "--name-only", "-z", "--", *paths)
            if deleted:
                git("restore", "--staged", "--", *deleted.rstrip("\0").split("\0"))
        if new and git("rev-parse", "HEAD") == head:
            git("restore", "--staged", "--", *new)
        raise
    revision = git("rev-parse", "HEAD")
    changed = set(git("diff", "--no-renames", "--name-only", "-z", head, revision).rstrip("\0").split("\0"))
    if (git("rev-parse", "HEAD^") != head or not changed.issubset(paths)
            or git("branch", "--show-current") != "main"):
        raise PublishError("本地提交范围或分支异常，未推送，请检查 Git 记录。")
    if deleting and (changed != set(paths) or git("diff","--diff-filter=d","--name-only",head,revision)):
        raise PublishError("移除范围异常，未推送，请检查 Git 记录。")
    return revision


def send_revision(revision):
    try:
        git("push", "origin", revision + ":refs/heads/main")
    except PublishError as exc:
        raise PublishError(f"本地已提交 {revision[:8]}，尚未确认推送成功。请检查网络与远端。") from exc


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def site_opener():
    opener = urllib.request.build_opener(NoRedirect)
    opener.addheaders = [("User-Agent", f"EdwardNotesStudio/1.0 (+{build.SITE_URL})"),
                         ("Accept", "text/html,text/plain")]
    return opener


def live(revision, slug):
    if not re.fullmatch("[a-f0-9]{40}", revision) or not slug or build.sanitize_slug(slug) != slug:
        return False
    opener = site_opener()
    marker = f'data-deploy="{revision}"'.encode("ascii")
    try:
        # Use the same public URLs as readers. A cache-busted status file
        # can update before the actual pages reach this location.
        for path in ("/", "/posts/" + quote(slug, safe="")):
            with opener.open(build.SITE_URL + path, timeout=5) as response:
                if response.status != 200 or marker not in response.read(1024):
                    return False
        with opener.open(build.SITE_URL + "/studio-version.txt", timeout=5) as response:
            return response.status == 200 and response.read(128) == revision.encode("ascii")
    except OSError:
        return False


def deploy_status(revision=""):
    """只读：读取官网版本文件与首页 data-deploy，供发布后自动确认。"""
    revision = str(revision or "")
    known = revision if re.fullmatch("[a-f0-9]{40}", revision) else ""
    opener = site_opener()
    version = deploy = ""
    try:
        with opener.open(build.SITE_URL + "/studio-version.txt", timeout=5) as response:
            version = response.read(128).decode("ascii", "replace").strip()
    except (OSError, UnicodeError):
        version = ""
    try:
        with opener.open(build.SITE_URL + "/", timeout=5) as response:
            head = response.read(1024)
    except OSError:
        head = b""
    version = version if re.fullmatch("[a-f0-9]{40}", version) else ""
    match = re.search(rb'data-deploy="([a-f0-9]{40})"', head)
    deploy = match.group(1).decode("ascii") if match else ""
    return {"revision": known, "version": version, "deploy": deploy,
            "reachable": bool(version or deploy),
            "live": bool(known and version == known and deploy == known),
            "time": datetime.now(build.BEIJING_TIME).isoformat(timespec="seconds")}
