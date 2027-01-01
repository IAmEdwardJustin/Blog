"""Offline interchange and opt-in private manuscripts. No public build dependency."""
import base64
import hashlib
import html
import io
import json
import os
import re
import secrets
import uuid
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
from xml.etree import ElementTree as ET

import build
import management as m

ROOT = Path(__file__).resolve().parent
VAULT = Path(os.environ.get("LOCALAPPDATA", Path.home()/".local/share"))/"EdwardNotes"/"Manuscripts"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
LIMIT = 8*1024*1024


def image_type(raw):
    for magic, suffix in [(b"\x89PNG\r\n\x1a\n","png"),(b"\xff\xd8\xff","jpg"),(b"GIF89a","gif"),(b"GIF87a","gif")]:
        if raw.startswith(magic):
            return suffix
    return ""


def docx(raw, title):
    if len(raw)>LIMIT:
        raise m.Error("Word 文件上限 8 MB")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        files=z.infolist()
        if len(files)>1500 or sum(f.file_size for f in files)>32*1024**2 or len(set(z.namelist()))!=len(files):
            raise m.Error("文档解压体积过大或条目重复")
        for f in files:
            if ".." in PurePosixPath(f.filename).parts or re.search(r"^/|\\|:",f.filename) or f.flag_bits&1:
                raise m.Error("不支持的路径或加密文档")
        def xml(name):
            b=z.read(name)
            if len(b)>6*1024**2 or b"\0" in b or b"<!DOCTYPE" in b.upper() or b"<!ENTITY" in b.upper():
                raise m.Error("无法安全读取文档 XML")
            return ET.fromstring(b)
        root=xml("word/document.xml")
        links={}
        rels="word/_rels/document.xml.rels"
        if rels in z.namelist():
            for rel in xml(rels):
                dst=rel.get("Target","")
                if rel.get("TargetMode")!="External" and re.fullmatch(r"media/[\w.-]+",dst):
                    links[rel.get("Id")]="word/"+dst
        assets={}
        embedded={}
        notes={}
        warnings=set()
        if "word/footnotes.xml" in z.namelist():
            for foot in xml("word/footnotes.xml"):
                notes[foot.get(W+"id")]=" ".join(t.text or "" for t in foot.iter(W+"t"))
        used=set()
        def plain(s):
            return re.sub(r'([\\*_\x60\[\]<>])',r'\\\1',s)
        def paragraph(p):
            parts=[]
            style=p.find(W+"pPr/"+W+"pStyle")
            name=style.get(W+"val","") if style is not None else ""
            for el in p.iter():
                if el.tag==W+"t":
                    parts.append(plain(el.text or ""))
                elif el.tag==W+"tab":
                    parts.append("    ")
                elif el.tag==W+"br":
                    parts.append("  \n")
                elif el.tag==W+"footnoteReference":
                    i=el.get(W+"id","")
                    if i.isdigit() and i in notes:
                        used.add(i)
                        parts.append("[^"+i+"]")
                elif el.tag.endswith("}blip"):
                    path=links.get(el.get(R+"embed"))
                    if not path or path not in z.namelist():
                        warnings.add("未加载外部或缺失图片")
                        continue
                    if path in embedded:
                        parts.append("\n\n![](images/"+embedded[path]+")\n\n")
                        continue
                    data=z.read(path)
                    ext=image_type(data)
                    if not ext:
                        warnings.add("跳过不支持的图片格式")
                        continue
                    key="upload-"+hashlib.sha256(data).hexdigest()[:24]+"."+ext
                    assets[key]=base64.b64encode(data).decode()
                    embedded[path]=key
                    parts.append("\n\n![](images/"+key+")\n\n")
                elif el.tag.endswith("}oMath"):
                    warnings.add("Word 公式转为线性文字，请核对分式与上下标")
                    parts.append("".join(t.text or "" for t in el.iter() if t.tag.endswith("}t")))
            line="".join(parts).strip()
            h=re.fullmatch(r"(?:Heading|标题)\s*([1-6])",name,re.I)
            if h and line:
                line="#"*min(6,int(h[1])+1)+" "+line
            if p.find(W+"pPr/"+W+"numPr") is not None:
                line="- "+line
            return line
        lines=[]
        for item in root.find(W+"body"):
            if item.tag==W+"p":
                lines.append(paragraph(item))
            elif item.tag==W+"tbl":
                rows=[]
                for row in item.findall(W+"tr"):
                    cells=[" ".join(paragraph(p) for p in cell.findall(W+"p")).replace("|",r"\|") for cell in row.findall(W+"tc")]
                    rows.append("| "+" | ".join(cells)+" |")
                    if len(rows)==1:
                        rows.append("|"+"---|"*len(cells))
                lines.append("\n".join(rows))
        lines.extend("[^"+i+"]: "+plain(notes[i]) for i in sorted(used))
        content="\n\n".join(filter(None,lines))
        if len(content.encode())>2*1024**2 or sum(map(len,assets.values()))>10*1024**2:
            raise m.Error("正文或图片过多，请拆分后导入")
        if not content:
            raise m.Error("没有可导入的段落")
        return dict(title=title[:160],content=content,assets=assets,warnings=sorted(warnings))


def checked_assets(data):
    images={}
    for name,value in data.get("assets",{}).items():
        raw=base64.b64decode(value,validate=True)
        ext=image_type(raw)
        if not ext or name!="upload-"+hashlib.sha256(raw).hexdigest()[:24]+"."+ext:
            raise m.Error("图片校验失败")
        images[name]=raw
    return images


class XHTML(HTMLParser):
    allowed=set("p h1 h2 h3 h4 h5 h6 blockquote ul ol li pre code strong em sup sub table thead tbody tr th td a span div hr br img figure figcaption".split())

    def __init__(self,assets):
        super().__init__()
        self.assets=assets
        self.files={}
        self.out=[]
        self.stack=[]
        self.chapters=[]
        self.skip=0
        self.missing=0

    def handle_starttag(self,tag,attrs):
        if tag in ("script","style"):
            self.skip+=1
        if self.skip or tag not in self.allowed:
            return
        a=dict(attrs)
        if tag=="img":
            name=unquote(a.get("src","")).removeprefix("static/images/")
            path=ROOT/"static/images"/name
            raw=None
            if re.fullmatch(r"[\w .-]+\.(?:png|jpe?g|gif)",name,re.I):
                raw=self.assets.get(name)
                if raw is None and path.resolve()==path and path.is_file() and path.stat().st_size<=LIMIT:
                    raw=path.read_bytes()
            ext=image_type(raw or b"")
            if not ext:
                self.missing+=1
                self.out.append(html.escape(a.get("alt") or "[图片未嵌入]"))
                return
            dest="pic"+hashlib.sha256(raw).hexdigest()[:20]+"."+ext
            self.files[dest]=raw
            self.out.append(f'<img src="{dest}" alt="{html.escape(a.get("alt") or "")}"/>')
            return
        if tag in ("br","hr"):
            self.out.append("<"+tag+"/>")
            return
        extra=""
        if a.get("id"):
            extra=' id="'+html.escape(a["id"])+'"'
        if tag=="a" and re.match(r"^(?:#|https?://)",a.get("href") or ""):
            extra+=' href="'+html.escape(a["href"])+'"'
        if tag=="h2" and a.get("id"):
            self.chapters.append([a["id"],""])
        self.out.append("<"+tag+extra+">")
        self.stack.append(tag)

    def handle_endtag(self,tag):
        if tag in ("script","style"):
            self.skip=max(0,self.skip-1)
        if not self.skip and self.stack and self.stack[-1]==tag:
            self.out.append("</"+self.stack.pop()+">")

    def handle_data(self,data):
        if not self.skip:
            self.out.append(html.escape(data))
            if "h2" in self.stack and self.chapters:
                self.chapters[-1][1]+=data


def epub(data):
    lang="en" if data.get("language")=="en" else "zh-CN"
    suffix="_en" if lang=="en" else ""
    title=html.escape(data.get("title"+suffix) or data.get("title") or data.get("title_en") or "Edward")
    text=data.get("content"+suffix,"")
    if not text.strip():
        raise m.Error("当前语言没有正文，请切换语言")
    book=XHTML(checked_assets(data))
    cover=data.get("cover","")
    if cover:
        book.handle_starttag("img",[("src",cover.removeprefix("images/"))])
    book.feed(build.markdown_to_html(text,"")[0])
    book.close()
    uid="urn:uuid:"+str(uuid.uuid4())
    now=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    nav=f'<li><a href="book.xhtml">{title}</a></li>'
    for anchor,label in book.chapters:
        nav+=f'<li><a href="book.xhtml#{html.escape(anchor)}">{html.escape(label)}</a></li>'
    pictures=""
    for i,name in enumerate(book.files):
        mime="jpeg" if name.endswith("jpg") else name.split(".")[-1]
        pictures+=f'<item id="img{i}" href="{name}" media-type="image/{mime}"/>'
    package=f"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
    <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">{uid}</dc:identifier><dc:title>{title}</dc:title>
    <dc:creator>{html.escape(build.AUTHOR)}</dc:creator><dc:language>{lang}</dc:language>
    <meta property="dcterms:modified">{now}</meta></metadata>
    <manifest><item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>
    <item id="book" href="book.xhtml" media-type="application/xhtml+xml"/>{pictures}</manifest>
    <spine><itemref idref="book"/></spine></package>"""
    head=f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}"><head><title>{title}</title>'
    pages={"META-INF/container.xml":'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
           "package.opf":package,"nav.xhtml":head+f'</head><body><nav epub:type="toc"><h1>{title}</h1><ol>{nav}</ol></nav></body></html>',
           "book.xhtml":head+'<style>body{line-height:1.8}img{max-width:100%}h2{break-before:page}pre{white-space:pre-wrap}</style></head><body><h1>'+title+'</h1>'+"".join(book.out)+'</body></html>'}
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w") as archive:
        archive.writestr("mimetype","application/epub+zip")
        for name,page in pages.items():
            ET.fromstring(page)
            archive.writestr(name,page,zipfile.ZIP_DEFLATED)
        for name,raw in book.files.items():
            archive.writestr(name,raw)
    return dict(data=base64.b64encode(buf.getvalue()).decode(),missing=book.missing)


def handle(data,studio):
    op=data.get("op")
    if op=="epub":
        return epub(data)
    if op=="docx":
        try:
            return docx(base64.b64decode(data["data"],validate=True),Path(data["name"]).stem)
        except (ET.ParseError,ValueError,KeyError,zipfile.BadZipFile,RuntimeError,TypeError):
            raise m.Error("无法解析 DOCX，请使用未加密的标准 Word 文档")
    if VAULT.resolve()!=VAULT or VAULT.is_relative_to(ROOT):
        raise m.Error("私稿目录异常")
    if op=="list":
        entries=[]
        for file in sorted(VAULT.glob("*.json"),key=lambda f:f.stat().st_mtime,reverse=True):
            if file.is_symlink() or not re.fullmatch("[a-f0-9]{32}",file.stem):
                continue
            obj=m.read(file)
            entries.append(dict(id=file.stem,title=obj["title"] or obj["title_en"]))
        return dict(items=entries,
                    drafts=[p.title or p.title_en for p in build.load_posts()[0] if p.draft])
    key=data.get("id") or secrets.token_hex(16)
    if not re.fullmatch("[a-f0-9]{32}",key):
        raise m.Error("私稿标识无效")
    f=VAULT/(key+".json")
    history=VAULT/"history"/key
    if f.resolve()!=f or history.resolve()!=history:
        raise m.Error("私稿路径异常")
    if op=="versions":
        return dict(entries=[dict(id=p.stem,at=p.stat().st_mtime) for p in
                    sorted(history.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)
                    if p.resolve()==p and re.fullmatch("[a-f0-9]{64}",p.stem)])
    if op=="previous" and re.fullmatch("[a-f0-9]{64}",str(data.get("snapshot",""))):
        previous=history/(data["snapshot"]+".json")
        if previous.resolve()==previous and previous.is_file() and m.digest(previous)==data["snapshot"]:
            return m.read(previous)
    if op=="read" and f.is_file():
        return dict(**m.read(f),id=key,version=m.digest(f))
    if data.get("version","")!=(m.digest(f) if f.exists() else ""):
        raise m.Error("私稿已变化，请重新打开")
    if op=="save":
        checked_assets(data)
        obj={k:data.get(k,"") for k in ("title","content","title_en","content_en")}
        obj["assets"]=data.get("assets",{})
        if not (obj["title"].strip() or obj["title_en"].strip()):
            raise m.Error("请先填写标题")
        if f.exists():
            old=m.read(f)
            if old!=obj:
                m.write(history/(m.digest(f)+".json"),f.read_bytes())
        m.store(f,obj)
        return dict(id=key,version=m.digest(f))
    if op=="transfer" and f.is_file() and data.get("confirm") is True:
        obj=m.read(f)
        post=studio.normalize_payload(dict(obj,slug="draft-"+secrets.token_hex(6),draft=True))
        target=studio.target_path(post["date"],post["slug"])
        if target.exists() or studio.slug_exists(post["slug"]):
            raise m.Error("同名冲突，请重试")
        for name,raw in checked_assets(obj).items():
            if name not in obj["content"]+obj["content_en"]:
                continue
            image=ROOT/"static/images"/name
            if image.resolve()!=image or (image.exists() and image.read_bytes()!=raw):
                raise m.Error("图片路径冲突")
            if not image.exists():
                m.write(image,raw)
        studio.write_post_file(target,studio.serialize_post(post))
        return {"slug":post["slug"]}
    raise m.Error("私稿操作无效")
