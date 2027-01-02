"""Private Studio operations. Never serve archives, admin credentials or analytics."""
from pathlib import Path
import base64
import json
import os
import secrets
import time
import urllib.request
import urllib.error
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

import management as m
import publisher
import build

BASE = Path(__file__).resolve().parent
ARCHIVES = BASE / ".studio-state/backups"


def moderate(data):
    token = os.environ.get("COMMENTS_ADMIN_TOKEN", "")
    if not token:
        raise m.Error("请在本机环境变量配置 COMMENTS_ADMIN_TOKEN 并重启 Studio。")
    op = data.get("action")
    if op not in ("list","pinned","hidden","delete","reply"):
        raise m.Error("无效的操作")
    deleting = op == "delete"
    payload = {k:data[k] for k in ("before","value","id") if k in data}
    payload["op"] = op
    url = build.SITE_URL + "/api/comments" + ("" if deleting else "?manage=1")
    req = urllib.request.Request(url, data=json.dumps(payload,ensure_ascii=False).encode(),
        headers={"Content-Type":"application/json","Authorization":"Bearer "+token},
        method="DELETE" if deleting else "POST")
    try:
        with publisher.site_opener().open(req,timeout=12) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        raise m.Error(f"官网请求返回 {e.code}，请检查管理员密钥、留言状态与 D1 绑定。") from None
    except (OSError,ValueError):
        raise m.Error("官网未确认，请刷新核对。") from None


def backup():
    m.validate_paths()
    if ARCHIVES.resolve()!=ARCHIVES:
        raise m.Error("备份路径异常")
    ARCHIVES.mkdir(parents=True,exist_ok=True)
    now=datetime.now(build.BEIJING_TIME)
    target=ARCHIVES/(now.strftime("%Y%m%d-%H%M%S-")+secrets.token_hex(3)+".zip")
    temp=target.with_suffix(".part")
    comment_status="未配置管理员密钥，未备份留言"
    try:
        with zipfile.ZipFile(temp,"x",zipfile.ZIP_DEFLATED) as z:
            for folder in ("posts","static/images","static/media",".studio-state/trash",".studio-state/history"):
                for file in (BASE/folder).rglob("*"):
                    if file.is_file() and file.resolve()==file and file.suffix.lower() in {
                        ".md",".json",".jpg",".jpeg",".svg",".webp",".gif",".png",".pdf",".mid",".mp3",".musicxml"}:
                        z.write(file,file.relative_to(BASE))
            for name in (".studio-state/queue.json",".studio-state/withdrawn.json"):
                f=BASE/name
                if f.is_file() and f.resolve()==f:
                    z.write(f,name)
            if os.environ.get("COMMENTS_ADMIN_TOKEN"):
                comments=[]
                try:
                    page=moderate({"action":"list"})
                    while True:
                        comments.extend(page["comments"])
                        if not page["more"]:
                            break
                        page=moderate({"action":"list","before":comments[-1]["id"]})
                except m.Error:
                    comment_status="留言备份未完成，请核对密钥与网络后重试"
                else:
                    z.writestr("comments.json",json.dumps(comments,ensure_ascii=False))
                    comment_status=f"已备份 {len(comments)} 条留言"
            z.writestr("status.txt",comment_status)
        with zipfile.ZipFile(temp) as z:
            if z.testzip():
                raise m.Error("备份校验失败")
        temp.replace(target)
        return {"archive":str(target),"status":comment_status}
    finally:
        temp.unlink(missing_ok=True)


def daily(lock):
    while True:
        try:
            day=datetime.now(build.BEIJING_TIME).strftime("%Y%m%d")
            if not any(ARCHIVES.glob(day+"-*.zip")):
                with lock:
                    backup()
        except Exception as e:
            print("备份未完成", type(e).__name__)
        time.sleep(3600)


class Audit(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.path=path
        self.errors=[]

    def handle_starttag(self, tag, attrs):
        item=dict(attrs)
        url=item.get("src") or item.get("href") or item.get("action")
        if not url:
            return
        value=urlsplit(url)
        if value.scheme or value.netloc or not value.path:
            return
        path=unquote(value.path)
        dest=((build.DIST_DIR/path.lstrip("/")) if path.startswith("/") else self.path.parent/path).resolve()
        if not dest.is_relative_to(build.DIST_DIR) or not (dest.is_file() or (dest/"index.html").is_file() or (not dest.suffix and dest.with_suffix(".html").is_file())):
            self.errors.append(str(self.path.relative_to(build.DIST_DIR))+" → "+url)


def handle(data):
    op=data.get("op")
    m.validate_paths()
    if op=="moderate":
        return moderate(data)
    if op=="backup":
        return backup()
    if op=="verify-backup":
        archives=sorted(ARCHIVES.glob("*.zip"))
        if not archives or archives[-1].resolve()!=archives[-1]:
            raise m.Error("没有安全可读的普通备份")
        try:
            with zipfile.ZipFile(archives[-1]) as z:
                if z.testzip():
                    raise m.Error("备份 CRC 校验失败")
                return dict(name=archives[-1].name,count=sum(n.startswith("posts/") for n in z.namelist()))
        except (OSError,zipfile.BadZipFile):
            raise m.Error("普通备份不可读")
    if op=="audit":
        build.build_site()
        errors=[]
        pages=list(build.DIST_DIR.rglob("*.html"))
        for page in pages:
            parser=Audit(page)
            parser.feed(page.read_text("utf8"))
            errors.extend(parser.errors)
        return dict(errors=errors,pages=len(pages))
    if op=="stats":
        posts=build.load_posts()[0]
        archives=sorted(ARCHIVES.glob("*.zip"))
        status=""
        if archives:
            try:
                with zipfile.ZipFile(archives[-1]) as z:
                    status=z.read("status.txt").decode()
            except (KeyError,ValueError,OSError,zipfile.BadZipFile):
                status="无法读取备份状态，请检查压缩包"
        from workbench import activity
        return dict(**activity(posts),posts=len(posts),words=sum(p.word_count for p in posts),drafts=sum(p.draft for p in posts),
                    sections={v[0]:sum(p.section==k for p in posts) for k,v in build.SECTIONS.items()},
                    admin=bool(os.environ.get("COMMENTS_ADMIN_TOKEN")),folder=str(ARCHIVES),status=status,
                    last=archives[-1].name if archives else "",size=sum(p.stat().st_size for p in archives))
    if op=="upload":
        ext=Path(str(data.get("filename"))).suffix.lower()
        try:
            raw=base64.b64decode(data["data"],validate=True)
        except (ValueError,KeyError,TypeError):
            raise m.Error("无效附件")
        if len(raw)>10485760 or not {".mp3":raw.startswith(b"ID3") or (len(raw)>1 and raw[0]==255 and raw[1]&224==224),
                ".pdf":raw.startswith(b"%PDF-"),".mid":raw.startswith(b"MThd"),
                ".musicxml":b"<score-partwise" in raw[:4096] or b"<score-timewise" in raw[:4096]}.get(ext):
            raise m.Error("请检查附件格式及文件大小")
        name="asset-"+secrets.token_hex(12)+ext
        dest=BASE/"static/media"/name
        if dest.resolve()!=dest:
            raise m.Error("附件路径异常")
        m.write(dest,raw)
        return dict(name=name)
    raise m.Error("未知操作")
