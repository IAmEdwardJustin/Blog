"""Offline interchange and opt-in private manuscripts. No public build dependency."""
import base64
import hashlib
import hmac
import html
import io
import json
import os
import re
import secrets
import shutil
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

# 加密备份容器 ENBX1 的参数。格式一旦发布就不要改，只用版本号区分。
BACKUP_MAGIC = b"ENBX1"
BACKUP_VERSION = 1
BACKUP_ALGORITHM = 1          # 1 = PBKDF2-HMAC-SHA256 + AES-256-CBC + HMAC-SHA256
BACKUP_ITERATIONS = 200_000   # PBKDF2 迭代次数
BACKUP_MIN_PASSPHRASE = 12    # 口令最少字符数
BACKUP_SUFFIX = ".enbx"
BACKUP_MAX_BYTES = 512*1024**2  # 私稿室与解压结果的体积上限，避免内存被吃光
RESTORE_PREFIX = "Manuscripts-restored-"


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


# ---------------------------------------------------------------------------
# 加密备份与恢复（Windows CNG + 标准库；明文 ZIP 只在内存里存在）
#
# 容器 ENBX1 字节布局（多字节整数均为大端）：
#   magic      5 字节   b"ENBX1"
#   版本       1 字节   BACKUP_VERSION
#   算法       1 字节   BACKUP_ALGORITHM
#   迭代次数   4 字节   PBKDF2 次数
#   盐         16 字节  os.urandom
#   IV         16 字节  os.urandom
#   密文       16 字节对齐的 AES-256-CBC/PKCS#7 数据（内容是内存 ZIP）
#   HMAC       32 字节  HMAC-SHA256(mac_key, 前 43 字节 + 密文)
# 前 43 字节（magic 到 IV）作为附加认证数据，encrypt-then-MAC。
# ---------------------------------------------------------------------------
_CNG = None


def _vault():
    """私稿室目录，顺手做一次符号链接与仓库内路径校验。"""
    if VAULT.resolve()!=VAULT or VAULT.is_relative_to(ROOT):
        raise m.Error("私稿目录异常")
    return VAULT


def _passphrase(data):
    """取出并检查口令。任何错误信息都不得包含口令本身。"""
    value=data.get("passphrase")
    if not isinstance(value,str) or not value:
        raise m.Error("请先填写备份口令")
    if not value.strip():
        raise m.Error("口令不能只有空白字符")
    if len(value)<BACKUP_MIN_PASSPHRASE:
        raise m.Error(f"口令至少需要 {BACKUP_MIN_PASSPHRASE} 个字符")
    if len(value)>1024:
        raise m.Error("口令过长，请控制在 1024 个字符以内")
    return value


def _cng():
    """按需加载 bcrypt.dll。非 Windows 或加载失败时给中文错误，不抛栈。"""
    global _CNG
    if _CNG is not None:
        return _CNG
    if os.name!="nt":
        raise m.Error("加密备份仅支持 Windows：当前系统没有 CNG（bcrypt.dll）")
    try:
        import ctypes
        from ctypes import wintypes
        dll=ctypes.WinDLL("bcrypt.dll")

        def proto(name,args):
            fn=getattr(dll,name)
            fn.argtypes,fn.restype=args,ctypes.c_long
            return fn

        class Cng:
            pass

        cng=Cng()
        cng.ctypes,cng.wintypes,cng.dll=ctypes,wintypes,dll
        ptr=ctypes.POINTER(ctypes.c_void_p)
        cng.open=proto("BCryptOpenAlgorithmProvider",[ptr,ctypes.c_wchar_p,ctypes.c_wchar_p,wintypes.ULONG])
        cng.set=proto("BCryptSetProperty",[ctypes.c_void_p,ctypes.c_wchar_p,ctypes.c_char_p,wintypes.ULONG,wintypes.ULONG])
        cng.key=proto("BCryptGenerateSymmetricKey",[ctypes.c_void_p,ptr,ctypes.c_void_p,wintypes.ULONG,ctypes.c_char_p,wintypes.ULONG,wintypes.ULONG])
        crypt=[ctypes.c_void_p,ctypes.c_char_p,wintypes.ULONG,ctypes.c_void_p,ctypes.c_void_p,wintypes.ULONG,ctypes.c_void_p,wintypes.ULONG,ctypes.POINTER(wintypes.ULONG),wintypes.ULONG]
        cng.encrypt=proto("BCryptEncrypt",crypt)
        cng.decrypt=proto("BCryptDecrypt",crypt)
        cng.free=proto("BCryptDestroyKey",[ctypes.c_void_p])
        cng.close=proto("BCryptCloseAlgorithmProvider",[ctypes.c_void_p,wintypes.ULONG])
    except (AttributeError,ImportError,OSError,ValueError) as exc:
        raise m.Error("无法加载 Windows CNG（bcrypt.dll），暂时不能加密备份") from exc
    _CNG=cng
    return cng


def _aes_cbc(key,iv,data,encrypt):
    """AES-256-CBC + PKCS#7。句柄一律在 finally 里关闭。"""
    cng=_cng()
    ctypes,wintypes=cng.ctypes,cng.wintypes
    if len(key) not in (16,24,32) or len(iv)!=16 or (not encrypt and (not data or len(data)%16)):
        raise m.Error("加密参数异常，已停止")
    state=ctypes.c_void_p()
    secret=ctypes.c_void_p()
    if cng.open(ctypes.byref(state),"AES",None,0):
        raise m.Error("无法初始化 Windows 加密算法")
    try:
        mode="ChainingModeCBC".encode("utf-16-le")+b"\0\0"
        if cng.set(state,"ChainingMode",mode,len(mode),0):
            raise m.Error("无法启用 AES-CBC 模式")
        if cng.key(state,ctypes.byref(secret),None,0,key,len(key),0):
            raise m.Error("无法创建加密密钥")
        try:
            if cng.set(secret,"IV",iv,16,0):
                raise m.Error("无法设置加密向量")
            out=ctypes.create_string_buffer(len(data)+16)
            used=wintypes.ULONG()
            call=cng.encrypt if encrypt else cng.decrypt
            if call(secret,data,len(data),None,None,0,out,len(out),ctypes.byref(used),1):
                raise m.Error("无法完成加密，请重试" if encrypt else "备份口令错误或备份文件已损坏")
            return out.raw[:used.value]
        finally:
            cng.free(secret)
    finally:
        cng.close(state,0)


def _derive(passphrase,salt,iterations):
    material=hashlib.pbkdf2_hmac("sha256",passphrase.encode("utf-8"),salt,iterations,64)
    return material[:32],material[32:]


def backup_encrypted(data):
    """把整个私稿室打包成内存 ZIP，加密后写到 Backups。明文 ZIP 不落盘。"""
    passphrase=_passphrase(data)
    _cng()
    vault=_vault()
    folder=vault.parent/"Backups"
    if not vault.is_dir():
        raise m.Error("本机私稿目录不存在，没有可备份的内容")
    entries=[]
    total=0
    for path in sorted(vault.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.resolve()!=path:
            continue
        rel=path.relative_to(vault)
        if rel.is_absolute() or any(part in ("","..") for part in rel.parts):
            raise m.Error("私稿目录内存在异常路径，已停止备份")
        raw=path.read_bytes()
        total+=len(raw)
        if total>BACKUP_MAX_BYTES:
            raise m.Error("私稿总量超过 512 MB，请先清理大图再加密备份")
        entries.append((rel.as_posix(),raw))
    if not entries:
        raise m.Error("私稿目录为空，没有可备份的内容")
    plain=io.BytesIO()
    with zipfile.ZipFile(plain,"w",zipfile.ZIP_DEFLATED) as archive:
        for name,raw in entries:
            archive.writestr(name,raw)
    salt,iv=os.urandom(16),os.urandom(16)
    enc_key,mac_key=_derive(passphrase,salt,BACKUP_ITERATIONS)
    cipher=_aes_cbc(enc_key,iv,plain.getvalue(),True)
    header=BACKUP_MAGIC+bytes([BACKUP_VERSION,BACKUP_ALGORITHM])+BACKUP_ITERATIONS.to_bytes(4,"big")+salt
    tag=hmac.new(mac_key,header+iv+cipher,hashlib.sha256).digest()
    blob=header+iv+cipher+tag
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
    target=folder/("EdwardNotes-vault-"+stamp+BACKUP_SUFFIX)
    number=2
    while target.exists():
        target=folder/("EdwardNotes-vault-"+stamp+"-"+str(number)+BACKUP_SUFFIX)
        number+=1
    m.write(target,blob)
    return dict(ok=True,path=str(target),files=len(entries),bytes=len(blob))


def list_encrypted(data=None):
    """列出 Backups 目录里可恢复的 .enbx，新的在前。"""
    folder=_vault().parent/"Backups"
    items=[]
    if folder.is_dir():
        found=[p for p in folder.glob("*"+BACKUP_SUFFIX)
               if p.is_file() and not p.is_symlink() and p.resolve()==p
               and re.fullmatch(r"EdwardNotes-vault-[\w.-]+\.enbx",p.name)]
        for path in sorted(found,key=lambda p:p.stat().st_mtime,reverse=True):
            info=path.stat()
            items.append(dict(path=str(path),name=path.name,size=info.st_size,
                              modified=datetime.fromtimestamp(info.st_mtime).isoformat(timespec="seconds")))
    return dict(ok=True,backups=items)


def _restore_target(vault):
    """恢复目标只能是由私稿室目录派生的 Manuscripts-restored-<时间戳>。"""
    folder=vault.parent
    folder.mkdir(parents=True,exist_ok=True)
    if folder.is_symlink() or folder.resolve()!=folder:
        raise m.Error("私稿目录异常，已停止恢复")
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
    target=folder/(RESTORE_PREFIX+stamp)
    number=2
    while target.exists() or target.is_symlink():
        target=folder/(RESTORE_PREFIX+stamp+"-"+str(number))
        number+=1
    if target==vault or target.name==vault.name or target.parent!=folder or target.resolve()!=target:
        raise m.Error("恢复目标目录异常，已停止恢复")
    return target


def restore_encrypted(data):
    """解密所选备份，解压到新的 Manuscripts-restored-* 目录，绝不覆盖现有私稿室。"""
    passphrase=_passphrase(data)
    _cng()
    vault=_vault()
    folder=vault.parent/"Backups"
    source=data.get("path")
    if source:
        if not isinstance(source,str) or not source.strip():
            raise m.Error("备份路径无效")
        try:
            candidate=Path(source)
        except (OSError,ValueError) as exc:
            raise m.Error("备份路径无效") from exc
        path=candidate if candidate.is_absolute() else folder/candidate
    elif folder.is_dir():
        found=[p for p in folder.glob("*"+BACKUP_SUFFIX) if p.is_file() and not p.is_symlink()]
        if not found:
            raise m.Error("备份目录里还没有 .enbx 文件")
        path=max(found,key=lambda p:p.stat().st_mtime)
    else:
        raise m.Error("找不到可恢复的加密备份（.enbx）")
    path=path.resolve()
    if path.suffix.lower()!=BACKUP_SUFFIX or not path.is_file():
        raise m.Error("找不到可恢复的加密备份（.enbx）")
    head=len(BACKUP_MAGIC)+1+1+4+16
    if not head+16+16+32<=path.stat().st_size<=2*BACKUP_MAX_BYTES+4096:
        raise m.Error("备份文件不完整或体积异常，无法恢复")
    blob=path.read_bytes()
    if blob[:len(BACKUP_MAGIC)]!=BACKUP_MAGIC:
        raise m.Error("这不是 Edward's Notes 的加密备份文件")
    version=blob[len(BACKUP_MAGIC)]
    algorithm=blob[len(BACKUP_MAGIC)+1]
    if version!=BACKUP_VERSION or algorithm!=BACKUP_ALGORITHM:
        raise m.Error("该备份的版本或算法不受支持")
    iterations=int.from_bytes(blob[len(BACKUP_MAGIC)+2:len(BACKUP_MAGIC)+6],"big")
    if not 10_000<=iterations<=2_000_000:
        raise m.Error("备份文件的密钥参数异常，可能已损坏")
    salt=blob[len(BACKUP_MAGIC)+6:head]
    iv=blob[head:head+16]
    cipher=blob[head+16:-32]
    tag=blob[-32:]
    if not cipher or len(cipher)%16:
        raise m.Error("备份文件已损坏（密文长度异常）")
    enc_key,mac_key=_derive(passphrase,salt,iterations)
    if not hmac.compare_digest(hmac.new(mac_key,blob[:head+16]+cipher,hashlib.sha256).digest(),tag):
        raise m.Error("备份口令错误或备份文件已损坏")
    plain=_aes_cbc(enc_key,iv,cipher,False)
    try:
        archive=zipfile.ZipFile(io.BytesIO(plain))
    except zipfile.BadZipFile as exc:
        raise m.Error("备份内容已损坏，无法解压") from exc
    with archive:
        members=archive.infolist()
        if not members or len(members)>20000:
            raise m.Error("备份内容条目异常，已停止恢复")
        plans=[]
        seen=set()
        total=0
        for info in members:
            name=info.filename
            parts=PurePosixPath(name).parts
            if (not name or "\\" in name or name.startswith("/") or re.match(r"[A-Za-z]:",name)
                    or "" in parts or ".." in parts or info.flag_bits&1):
                raise m.Error("备份内容包含不安全路径，已停止恢复")
            if info.is_dir():
                continue
            if name.casefold() in seen:
                raise m.Error("备份内容存在重复条目，已停止恢复")
            seen.add(name.casefold())
            total+=info.file_size
            if total>BACKUP_MAX_BYTES:
                raise m.Error("备份解压后超过 512 MB，已停止恢复")
            plans.append((name,info))
        if not plans:
            raise m.Error("备份里没有可恢复的文件")
        target=_restore_target(vault)
        root=target.resolve()
        written=0
        try:
            target.mkdir(parents=True,exist_ok=False)
            for name,info in plans:
                dest=target/name
                if dest.is_symlink() or not dest.resolve().is_relative_to(root):
                    raise m.Error("备份内容包含不安全路径，已停止恢复")
                m.write(dest,archive.read(info))
                written+=1
        except BaseException:
            shutil.rmtree(target,ignore_errors=True)
            raise
    return dict(ok=True,target=str(target),files=written)


ENCRYPTED_ACTIONS={"backup-encrypted":backup_encrypted,
                   "restore-encrypted":restore_encrypted,
                   "list-encrypted":list_encrypted}


# ---------------------------------------------------------------------------
# 私稿全文搜索（只读，纯本机）
#
# 私稿室目录结构（依据 list / versions / save 三处的读写方式）：
#   Manuscripts/<32 位十六进制 id>.json              当前正稿，只存在于顶层
#   Manuscripts/history/<32 位十六进制 id>/<sha256>.json   保存时留下的旧版本快照
# 历史快照在独立子目录里，正稿一律由顶层 *.json 承载，所以这里沿用 list 的
# 非递归 glob("*.json")：既覆盖全部正稿，也不会把历史版本当成正文搜出来。
#
# 索引只放在进程内内存（按 mtime+size 判断失效），绝不落盘、不写日志；
# 搜索全程只读，不创建、不修改、不删除任何私稿文件。
# ---------------------------------------------------------------------------
SEARCH_DEFAULT_LIMIT = 20
SEARCH_MAX_LIMIT = 50
SEARCH_MAX_QUERY = 80          # 超长查询截断，避免离谱的匹配片段
SEARCH_SNIPPET_SIDE = 40       # 片段在命中位置前后各取约 40 个字符
SEARCH_CACHE_LIMIT = 2000      # 进程内最多缓存多少篇，防止内存无限增长
SEARCH_MAX_FILE = 64*1024**2   # 单篇私稿超过 64 MB 时跳过，避免一次读入撑爆内存
_SEARCH_CACHE = {}


def _search_text(value):
    """把私稿字段安全转成可搜索的纯文本；非字符串只做保守展开。"""
    if isinstance(value,str):
        return value
    if isinstance(value,(list,tuple)):
        return "\n".join(t for t in (_search_text(v) for v in value) if t)
    if isinstance(value,dict):
        return "\n".join(t for t in (_search_text(v) for v in value.values()) if t)
    return ""


def _search_snippet(text,query):
    """命中位置前后约 40 字的纯文本片段：压缩空白、用 … 表示截断，不含任何标记。"""
    flat=re.sub(r"\s+"," ",text).strip()
    if not flat:
        return ""
    hay,needle=flat.lower(),query.lower()
    if len(hay)!=len(flat):
        # 极少数字符 lower() 会改变长度，退回原样比较，保证下标对得上。
        hay,needle=flat,query
    at=hay.find(needle)
    if at<0:
        head=flat[:SEARCH_SNIPPET_SIDE*2]
        return head+("…" if len(head)<len(flat) else "")
    start=max(0,at-SEARCH_SNIPPET_SIDE)
    end=min(len(flat),at+len(needle)+SEARCH_SNIPPET_SIDE)
    return ("…" if start else "")+flat[start:end].strip()+("…" if end<len(flat) else "")


def _search_entry(path,info):
    """按 mtime+size 缓存一篇私稿的搜索文本；明文只留在内存里。"""
    key=path.stem
    stamp=(info.st_mtime_ns,info.st_size)
    cached=_SEARCH_CACHE.get(key)
    if cached and cached[0]==stamp:
        return cached[1]
    obj=m.read(path)
    if not isinstance(obj,dict):
        obj={}
    # 顺序：中文标题、英文标题、中文正文、英文正文、标签（若将来加了这个字段）
    texts=[_search_text(obj.get(name)) for name in ("title","title_en","content","content_en","tags")]
    texts[4]+=" "+str(obj.get("folder",""))+" "+str(obj.get("labels",""))
    entry=dict(key=key,title=texts[0].strip(),title_en=texts[1].strip(),
               updated=datetime.fromtimestamp(info.st_mtime).isoformat(timespec="seconds"),
               texts=texts,lowered=[t.lower() for t in texts])
    _SEARCH_CACHE[key]=(stamp,entry)
    if len(_SEARCH_CACHE)>SEARCH_CACHE_LIMIT:
        for old in list(_SEARCH_CACHE)[:len(_SEARCH_CACHE)-SEARCH_CACHE_LIMIT]:
            _SEARCH_CACHE.pop(old,None)
    return entry


def search_manuscripts(data):
    """只读搜索本机私稿，返回 {ok,query,total,results}；历史版本不参与。"""
    raw=data.get("query")
    query=(raw.strip() if isinstance(raw,str) else "")[:SEARCH_MAX_QUERY]
    try:
        limit=int(data.get("limit",SEARCH_DEFAULT_LIMIT))
    except (TypeError,ValueError):
        limit=SEARCH_DEFAULT_LIMIT
    limit=max(1,min(SEARCH_MAX_LIMIT,limit))
    if not query:
        return dict(ok=True,query="",total=0,results=[])
    vault=_vault()
    items=[]
    if vault.is_dir():
        for path in vault.glob("*.json"):
            try:
                # 只认顶层 32 位十六进制正稿；目录、软链接和异常路径一律跳过。
                if (path.is_symlink() or not path.is_file() or path.resolve()!=path
                        or not re.fullmatch("[a-f0-9]{32}",path.stem)):
                    continue
                items.append((path,path.stat()))
            except OSError:
                continue
    items.sort(key=lambda pair:pair[1].st_mtime,reverse=True)
    existing={path.stem for path, _ in items}
    for stale in [k for k in _SEARCH_CACHE if k not in existing]:
        _SEARCH_CACHE.pop(stale,None)
    needle=query.lower()
    matched=[]
    for path,info in items:
        if info.st_size>SEARCH_MAX_FILE:
            continue
        try:
            entry=_search_entry(path,info)
        except (OSError,ValueError,UnicodeError):
            # 损坏或读不到的私稿直接跳过，不把路径或内容带进错误信息。
            continue
        if not any(needle in low for low in entry["lowered"]):
            continue
        # 正文优先：命中正文时片段更有上下文，否则退回标题或标签。
        source=next((entry["texts"][i] for i in (2,3,0,1,4) if needle in entry["lowered"][i]),entry["texts"][0])
        matched.append(dict(key=entry["key"],title=entry["title"],title_en=entry["title_en"],
                            updated=entry["updated"],snippet=_search_snippet(source,query)))
    return dict(ok=True,query=query,total=len(matched),results=matched[:limit])


def handle(data,studio):
    op=data.get("op") or data.get("action")
    if op=="epub":
        return epub(data)
    if op=="docx":
        try:
            return docx(base64.b64decode(data["data"],validate=True),Path(data["name"]).stem)
        except (ET.ParseError,ValueError,KeyError,zipfile.BadZipFile,RuntimeError,TypeError):
            raise m.Error("无法解析 DOCX，请使用未加密的标准 Word 文档")
    if VAULT.resolve()!=VAULT or VAULT.is_relative_to(ROOT):
        raise m.Error("私稿目录异常")
    if op in ENCRYPTED_ACTIONS:
        try:
            return ENCRYPTED_ACTIONS[op](data)
        except m.Error:
            raise
        except (OSError,ValueError,MemoryError,OverflowError) as exc:
            raise m.Error("加密备份操作失败，请检查备份目录权限与磁盘空间") from exc
    if op=="search-manuscripts":
        return search_manuscripts(data)
    trash=VAULT/"trash"
    if trash.resolve()!=trash:
        raise m.Error("回收站路径异常")
    if op=="bin":
        return dict(items=[dict(id=p.stem,title=o["title"] or o["title_en"],version=m.digest(p))
            for p in trash.glob("*.json") if p.resolve()==p and re.fullmatch("[a-f0-9]{32}",p.stem)
            for o in [m.read(p)]])
    if op=="list":
        entries=[]
        for file in sorted(VAULT.glob("*.json"),key=lambda f:f.stat().st_mtime,reverse=True):
            if file.is_symlink() or not re.fullmatch("[a-f0-9]{32}",file.stem):
                continue
            obj=m.read(file)
            entries.append(dict(id=file.stem,title=obj["title"] or obj["title_en"],
                                folder=obj.get("folder",""),star=obj.get("star",False),tags=obj.get("labels","")))
        return dict(items=entries,
                    drafts=[p.title or p.title_en for p in build.load_posts()[0] if p.draft])
    key=data.get("id") or secrets.token_hex(16)
    if not re.fullmatch("[a-f0-9]{32}",key):
        raise m.Error("私稿标识无效")
    f=VAULT/(key+".json")
    history=VAULT/"history"/key
    if f.resolve()!=f or history.resolve()!=history:
        raise m.Error("私稿路径异常")
    if op in ("trash","recover"):
        item=trash/f.name
        source,target=(f,item) if op=="trash" else (item,f)
        if (data.get("confirm") is not True or item.resolve()!=item or target.exists()
                or not source.is_file() or m.digest(source)!=data.get("version")):
            raise m.Error("版本变化或重名，未移动私稿")
        target.parent.mkdir(parents=True,exist_ok=True)
        source.rename(target)
        return {"ok":True}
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
        obj.update(folder=str(data.get("folder","")).strip()[:60],labels=str(data.get("labels","")).strip()[:200],
                   star=data.get("star") is True)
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
                from workbench import optimize
                optimize(ROOT,image)
        studio.write_post_file(target,studio.serialize_post(post))
        return {"slug":post["slug"]}
    raise m.Error("私稿操作无效")
