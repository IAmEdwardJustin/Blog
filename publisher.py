"""Studio-only publisher. Never copies the author's Git working tree."""
from pathlib import Path
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import urllib.request

BASE = Path(__file__).resolve().parent
CONFIG = BASE / ".studio-publish.json"
BRANCH = "edward-pages"
LOCK = threading.Lock()


class PublishError(Exception):
    pass


def settings(data=None):
    if data is None:
        data = json.loads(CONFIG.read_text("utf8")) if CONFIG.exists() else {}
    repo = str(data.get("repo", "")).strip().removeprefix("https://github.com/").rstrip("/").removesuffix(".git")
    project = str(data.get("project", "")).strip().lower().removeprefix("https://").rstrip("/").removesuffix(".pages.dev")
    if repo and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", repo):
        raise PublishError("仓库请填写 GitHub 用户名/仓库名。")
    if project and not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", project):
        raise PublishError("请填写 Cloudflare Pages 项目名或项目的 pages.dev 地址。")
    if not repo and project:
        raise PublishError("请先填写 GitHub 仓库。")
    return dict(repo=repo, project=project)


def configure(data):
    cfg = settings(data)
    if cfg["repo"]:
        with tempfile.TemporaryDirectory() as temp:
            remote_head(Path(temp), remote(cfg))
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg), "utf8")
    tmp.replace(CONFIG)
    return cfg


def remote(cfg):
    return "https://github.com/" + cfg["repo"] + ".git"


def git(folder, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME="Edward Studio",
               GIT_AUTHOR_EMAIL="studio@localhost", GIT_COMMITTER_NAME="Edward Studio",
               GIT_COMMITTER_EMAIL="studio@localhost")
    try:
        result = subprocess.run(["git", "-c", "core.autocrlf=false", *args],
                                cwd=folder, stdin=subprocess.DEVNULL,
                                capture_output=True, env=env, timeout=120,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        raise PublishError("没有找到 Git，请安装 Git for Windows 后重启后台。")
    except subprocess.TimeoutExpired:
        raise PublishError("Git 操作超时，请检查网络和 GitHub 登录状态后重试。")
    if result.returncode:
        reason = result.stderr.lower()
        if b"403" in reason or b"permission" in reason or b"authentication" in reason:
            raise PublishError("GitHub 拒绝访问，请登录有写入权限的账号。")
        if b"non-fast-forward" in reason or b"fetch first" in reason:
            raise PublishError("远端刚有新提交，已停止写入。请检查后重试。")
        raise PublishError("Git 操作失败，请检查仓库、网络、登录状态及分支写入权限。")
    return result.stdout.decode("utf8", "replace").strip()


def remote_head(folder, url):
    return git(folder, "ls-remote", "--heads", url, "refs/heads/" + BRANCH)


def push(cfg):
    url = remote(cfg)
    revision = secrets.token_hex(12)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        git(folder, "init", "-q", "-b", BRANCH)
        if remote_head(folder, url):
            git(folder, "fetch", "--depth=1", url, "refs/heads/" + BRANCH)
            if ".edward-studio" not in git(folder, "ls-tree", "--name-only", "FETCH_HEAD").splitlines():
                raise PublishError("该仓库的 edward-pages 分支已有其他内容，请选择专用仓库。")
            git(folder, "update-ref", "HEAD", "FETCH_HEAD")
        # Empty index, no checkout. Never run files from the remote branch.
        shutil.copytree(BASE / "dist", folder / "dist")
        functions = folder / "functions" / "api"
        functions.mkdir(parents=True)
        shutil.copyfile(BASE / "functions/api/comments.js", functions / "comments.js")
        (folder / ".edward-studio").write_text("Edward Studio\n", "utf8")
        (folder / "dist/studio-version.txt").write_text(revision, "ascii")
        git(folder, "add", "-f", "--", "dist", "functions", ".edward-studio")
        git(folder, "commit", "-q", "-m", "Publish website " + revision)
        git(folder, "push", url, "HEAD:refs/heads/" + BRANCH)
    return revision


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def live(cfg, revision):
    if not cfg["project"] or not re.fullmatch("[a-f0-9]{24}", revision):
        return False
    url = "https://" + cfg["project"] + ".pages.dev/studio-version.txt?v=" + revision
    try:
        with urllib.request.build_opener(NoRedirect).open(url, timeout=5) as response:
            return response.read(128) == revision.encode("ascii")
    except OSError:
        return False

