"""Publish one saved article from the existing Git worktree, without a force push."""
import os
from pathlib import Path
import re
import subprocess
import threading
import urllib.request
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlsplit

import build

BASE = Path(__file__).resolve().parent
REPO = "IAmEdwardJustin/Blog"
ORIGIN = "https://github.com/" + REPO
LOCK = threading.Lock()


class PublishError(Exception):
    pass


def settings():
    return {"repo": REPO, "branch": "main", "site": build.SITE_URL}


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
    return paths


def push(post, on_commit=None):
    head = check_main()
    paths = files_for(post)
    revision = commit_paths(head, paths, "Publish " + post.slug)
    if on_commit:
        on_commit(head, revision)
    send_revision(revision)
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
