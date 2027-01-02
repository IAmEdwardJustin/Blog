"""Private local Studio snapshots and Beijing-time release queue."""
from dataclasses import replace
from datetime import datetime
import time
import secrets
import hashlib

import build
import publisher as pub
import management as m

QUEUE = m.STATE / "queue.json"
HISTORY = m.STATE / "history"


def folder(slug):
    path = HISTORY / hashlib.sha256(slug.encode()).hexdigest()
    if path.resolve() != path:
        raise m.Error("历史目录异常")
    return path


def backup(data):
    m.validate_paths()
    directory = folder(data["slug"])
    versions = sorted(directory.glob("*.json"), reverse=True)
    if versions and m.read(versions[0])["version"] == data["version"]:
        return
    m.store(directory / f"{time.time_ns()}.json", data)
    for path in versions[39:]:
        path.unlink(missing_ok=True)


def images():
    posts = [p.read_text("utf8") for p in m.POSTS.glob("*.md")]
    return [dict(name=p.name, size=p.stat().st_size, uses=sum(p.name in text for text in posts))
            for p in sorted((m.BASE / "static/images").iterdir(), key=lambda p:p.stat().st_mtime, reverse=True)
            if p.is_file() and not p.is_symlink() and not build.VARIANT_NAME_RE.search(p.stem) and p.suffix.lower() in {".jpg",".jpeg",".png",".gif",".webp"}]


def assets(post):
    return {p:m.digest(m.BASE / p) for p in pub.files_for(replace(post, draft=False))[1:]}


def handle(data):
    m.validate_paths()
    action = data.get("op")
    slug = str(data.get("slug", ""))
    if action == "history":
        versions = sorted(folder(slug).glob("*.json"), reverse=True)
        return {"versions":[dict(id=p.stem, size=p.stat().st_size) for p in versions]}
    if action == "read":
        for p in folder(slug).glob("*.json"):
            if p.stem == data.get("id") and not p.is_symlink():
                return m.read(p)
        raise m.Error("该版本不存在")
    if action == "images":
        return {"images":images()}
    queue = m.read(QUEUE)
    if action == "cancel":
        if queue.get(slug, {}).get("id") != data.get("id") or slug not in queue:
            raise m.Error("排期已变化，请刷新")
        del queue[slug]
    elif action == "schedule":
        post = next((p for p in build.load_posts()[0] if p.slug == slug), None)
        if not post or not post.draft or m.digest(post.source) != data.get("version"):
            raise m.Error("仅可安排已保存且版本一致的本地草稿")
        if not (post.content.strip() or post.content_en.strip()) or slug in queue:
            raise m.Error("请填写正文，已有排期请先取消")
        try:
            due = datetime.strptime(str(data.get("due")), "%Y-%m-%dT%H:%M").replace(tzinfo=build.BEIJING_TIME)
        except ValueError:
            raise m.Error("请选择北京时间")
        if due.timestamp() <= time.time() or data.get("target") != pub.settings():
            raise m.Error("请核对发布目标和未来时间")
        queue[slug] = dict(id=secrets.token_hex(12), due=due.timestamp(), title=post.title or post.title_en,
                           version=data["version"], images=assets(post), target=data["target"], status="等待发布")
    elif action != "queue":
        raise m.Error("无效操作")
    if action != "queue":
        m.store(QUEUE, queue)
    return {"queue":queue}


def tick():
    queue = m.read(QUEUE)
    for slug, task in queue.items():
        if task["status"] != "等待发布" or task["due"] > time.time():
            continue
        task["status"] = "正在提交，若中断请核对 Git"
        m.store(QUEUE, queue)
        try:
            post = next((p for p in build.load_posts()[0] if p.slug == slug), None)
            if (not post or not post.draft or m.digest(post.source) != task["version"]
                    or assets(post) != task["images"]):
                raise m.Error("稿件或图片已变化，请重新安排")
            result = m.operate(dict(action="publish", sync=True, target=task["target"],
                                    head=pub.git("rev-parse","HEAD"), items=[dict(id=slug,version=task["version"])]))
            task["status"] = "已推送 " + result["revision"][:8] + " · 请在文章管理核对官网"
        except Exception as exc:
            task["status"] = "暂停 · " + str(exc)
        m.store(QUEUE, queue)
        break


def run(lock):
    while True:
        time.sleep(15)
        try:
            if QUEUE.exists():
                with pub.LOCK, lock:
                    m.validate_paths()
                    tick()
        except Exception as exc:
            print("排期读取失败", exc)
