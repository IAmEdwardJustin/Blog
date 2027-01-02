"""Local-only diagnostics, image provenance and Git-based publication comparisons."""
import difflib
import hashlib
import io
import json
import os
from datetime import datetime
from pathlib import Path

import build
import publisher


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record(base, source):
    return base / ".studio-state" / "variants" / (source.name+".json")


COMPRESS_MAX_EDGE = 2000      # 原图最长边超过它就缩到 2000 像素
COMPRESS_QUALITY = 82         # JPEG / WebP 有损压缩质量
COMPRESS_MIN_SAVING = 0.05    # 至少省 5% 才替换原图


def _encode_web(im, suffix):
    """按原扩展名重新编码为适合网页的文件，返回 bytes。"""

    buf = io.BytesIO()
    if suffix in (".jpg", ".jpeg"):
        out = im if im.mode in ("RGB", "L") else im.convert("RGB")
        out.save(buf, "JPEG", quality=COMPRESS_QUALITY, optimize=True, progressive=True)
    elif suffix == ".webp":
        out = im if im.mode in ("RGB", "RGBA") else im.convert("RGBA" if im.mode in ("LA", "P") else "RGB")
        out.save(buf, "WEBP", quality=COMPRESS_QUALITY, method=4)
    elif suffix == ".png":
        out = im.convert("RGBA") if im.mode == "P" else im
        out.save(buf, "PNG", optimize=True)
    else:
        return b""
    return buf.getvalue()


def optimize(base, source):
    """兼容旧调用：只返回派生图文件名列表。"""
    return optimize_ex(base, source)["variants"]


def optimize_ex(base, source):
    """上传后的自动优化：先压缩过大的原图，再生成 WebP/AVIF 响应式变体。

    - 只有确实更小（至少省 5%）才替换原图；替换前把原始文件备份到
      `.studio-state/originals/`，不会丢失用户原始照片。
    - 重新编码会去掉 EXIF/GPS 等元数据，这是自动压缩的附带隐私收益；
      未被替换的小图仍保留原样。
    - 只在新上传 / 私稿转出时调用，绝不回头修改已有图片。
    """

    result = {"variants": [], "compressed": None}
    if source.suffix.lower() not in build.WEBP_SOURCE_SUFFIXES:
        return result
    made = {}
    try:
        from PIL import Image, ImageOps, features
        with Image.open(source) as original:
            if original.width*original.height > 32000000 or getattr(original,"is_animated",False):
                return result
            im = ImageOps.exif_transpose(original)
            im.load()
        suffix = source.suffix.lower()
        if suffix in (".jpg", ".jpeg", ".png", ".webp"):
            before = source.stat().st_size
            candidate = im
            if max(im.size) > COMPRESS_MAX_EDGE:
                ratio = COMPRESS_MAX_EDGE / max(im.size)
                candidate = im.resize((max(1, round(im.width*ratio)), max(1, round(im.height*ratio))), Image.Resampling.LANCZOS)
            try:
                data = _encode_web(candidate, suffix)
            except (OSError, ValueError, KeyError):
                data = b""
            if data and before >= 8192 and len(data) <= before * (1 - COMPRESS_MIN_SAVING):
                backup = base / ".studio-state" / "originals" / source.name
                if backup.resolve() != backup:
                    raise OSError("unsafe path")
                backup.parent.mkdir(parents=True, exist_ok=True)
                if not backup.exists():
                    backup.write_bytes(source.read_bytes())
                temporary = source.with_name(source.name + ".tmp")
                try:
                    temporary.write_bytes(data)
                    os.replace(temporary, source)
                finally:
                    if temporary.exists():
                        temporary.unlink(missing_ok=True)
                result["compressed"] = {"before": before, "after": len(data), "width": candidate.width, "height": candidate.height}
                im = candidate
        current_size = source.stat().st_size
        modes = [("webp",82)]
        if features.check("avif"):
            modes.append(("avif",58))
        for width in (480,960,1440):
            if width>im.width:
                continue
            thumb=im.resize((width,max(1,round(width*im.height/im.width))),Image.Resampling.LANCZOS)
            thumb.info.clear()
            for fmt, quality in modes:
                dest=source.with_name(f"{source.stem}-w{width}.{fmt}")
                if dest.exists():
                    continue
                buf=io.BytesIO()
                try:
                    thumb.save(buf,fmt.upper(),quality=quality)
                    if buf.tell()>=current_size:
                        continue
                    with dest.open("xb") as stream:
                        stream.write(buf.getvalue())
                    made[dest.name]=digest(dest)
                except (OSError,ValueError,KeyError):
                    continue
        if made or result["compressed"]:
            info=record(base,source)
            if info.resolve()!=info:
                raise OSError("unsafe path")
            info.parent.mkdir(parents=True,exist_ok=True)
            info.write_text(json.dumps(dict(source=digest(source),files=made,compressed=result["compressed"])),"utf8")
    except Exception:
        # A missing local codec must not break original uploads.
        for name in made:
            path=source.with_name(name)
            if path.is_file() and digest(path)==made[name]:
                path.unlink()
        return {"variants": [], "compressed": result["compressed"]}
    finally:
        build.image_variants.cache_clear()
    result["variants"] = list(made)
    return result


def verified(base,source):
    info=record(base,source)
    if not info.is_file():
        return []
    if info.resolve()!=info:
        raise publisher.PublishError("图片记录路径异常")
    try:
        data=json.loads(info.read_text("utf8"))
        if not isinstance(data,dict) or not isinstance(data.get("files"),dict) or "source" not in data:
            raise ValueError()
    except (OSError,ValueError):
        raise publisher.PublishError("派生图记录无法读取，请重新上传原图")
    if data["source"]!=digest(source):
        raise publisher.PublishError("原图有修改，请重新上传图片")
    allowed={f"{source.stem}-w{w}.{ext}" for w in (480,960,1440) for ext in ("webp","avif")}
    result=[]
    for name,checksum in data["files"].items():
        if name not in allowed:
            raise publisher.PublishError("派生图名称异常")
        file=source.with_name(name)
        if file.resolve()!=file or not file.is_file() or digest(file)!=checksum:
            raise publisher.PublishError("派生图缺失或被修改，请重新上传图片")
        result.append(file.relative_to(base).as_posix())
    return result


def compare(data):
    slug=str(data.get("slug",""))
    if not slug or slug!=build.sanitize_slug(slug):
        raise publisher.PublishError("请先保存有效的网址标识")
    head=publisher.git("rev-parse","HEAD")
    import management
    try:
        live=management.online()["revision"]
    except (publisher.PublishError,OSError):
        live=""
    rev=head
    if live and live!=head:
        try:
            if publisher.git("rev-parse","--verify",live+"^{commit}")==live:
                rev=live
        except publisher.PublishError:
            pass
    path=next((p.source for p in build.load_posts()[0] if p.slug==slug),None)
    if not path or path.parent!=build.POSTS_DIR:
        raise publisher.PublishError("请先保存文章")
    name="posts/"+path.name
    previous=""
    if publisher.git("ls-tree","--name-only",rev,"--",name):
        previous=publisher.git("show",rev+":"+name)
    current=path.read_text("utf-8-sig")
    lines=difflib.unified_diff(previous.splitlines(),current.strip().splitlines(),
                              fromfile=rev[:8],tofile="本机已保存",n=2,lineterm="")
    import itertools
    diff=list(itertools.islice(lines,801))
    return dict(revision=rev,live=live==rev,exists=bool(previous),lines=diff[:800],truncated=len(diff)>800)


def activity(posts):
    import management
    from datetime import timedelta
    today=datetime.now(build.BEIJING_TIME).date()
    days={(today-timedelta(days=n)).isoformat():0 for n in reversed(range(28))}
    for file in (management.STATE/"history").glob("*/*.json"):
        if file.stem.isdigit() and len(file.stem)==19:
            day=datetime.fromtimestamp(int(file.stem)/1e9,build.BEIJING_TIME).date().isoformat()
            if day in days:
                days[day]+=1
    queue=management.read(management.STATE/"queue.json")
    recent=sorted(posts,key=lambda p:p.source.stat().st_mtime,reverse=True)
    dates={}
    for post in posts:
        key=post.date_iso[:7]
        if not post.draft:
            dates[key]=dates.get(key,0)+build.count_words(post.content)+build.count_words(post.content_en)
    return dict(days=days,scheduled=sum(t.get("status")=="等待发布" for t in queue.values()),
        paused=sum(t.get("status","").startswith("暂停") for t in queue.values()),
        pending=management.PENDING.exists(),recent=[dict(title=p.title or p.title_en,slug=p.slug,draft=p.draft,
        date=datetime.fromtimestamp(p.source.stat().st_mtime,build.BEIJING_TIME).strftime("%m-%d %H:%M"))
        for p in recent[:6]],months=sorted(dates.items(),reverse=True)[:12],
        missing=sum(not(p.content and p.content_en) for p in posts))
