"""Plan one interactive release from immutable local publication records."""
import json
import re
import build
import creation_common as common
import interactive
import management
import media_library
import publisher
import works_registry as registry

def require(ok, message):
    if not ok:
        raise publisher.PublishError(message)

def plan(wid):
    root = publisher.BASE
    require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,95}", wid), "作品标识无效")
    head = publisher.git("rev-parse", "HEAD")
    before = json.loads(publisher.git("show", head + ":works.json"))
    after = json.loads((root/"works.json").read_text("utf8"))
    def others(doc):
        return {**doc, "works": [w for w in doc["works"] if w.get("id") != wid]}
    require(others(before) == others(after), "作品登记含其他改动，未提交。请先核对其他作品。")
    entries = [w for w in after["works"] if w.get("id") == wid]
    if not entries:
        old = next((w for w in before["works"] if w.get("id")==wid),None)
        require(old and old.get("kind")=="interactive" and
                any(v["reason"]=="unpublish" and registry.get_version(root,wid,v["id"]).get("public_entry")==old
                    for v in registry.list_versions(root,wid)), "请先本地下架或发布该作品")
        prefix = "static/interactive/"+wid+"/"
        removed = sorted(filter(None,publisher.git("ls-files","-z","--",prefix).split("\0")))
        require(not (root/prefix).exists() and len(removed)<500, "资源仍在公开目录或数量超限")
        return dict(head=head,work=old,withdraw=True,files=["works.json"]+removed,deleted=removed,
                    hashes={"works.json":common.sha256_file(root/"works.json")},target=publisher.settings())
    require(len(entries) == 1 and entries[0].get("kind") == "interactive", "请先本地发布该交互作品")
    work = entries[0]
    require(any(registry.get_version(root,wid,v["id"]).get("public_entry") == work
                for v in registry.list_versions(root,wid) if v["public"]), "登记与发布快照不符")
    require((root/"works.json").read_text("utf8") == json.dumps(after,ensure_ascii=False,indent=2)+"\n",
            "登记文件格式已变，请重新本地发布")
    if work.get("post"):
        post = next((p for p in build.load_posts()[0] if p.slug == work["post"] and not p.draft),None)
        require(post and not publisher.git("status","--porcelain","--",post.source.relative_to(root).as_posix())
                and publisher.git("ls-files","--",post.source.relative_to(root).as_posix()),"请先上线关联文章或解除关联")
    current = next((r for r in interactive.list_releases(root,wid) if r["published"]),None)
    require(current and current["version"] == work["interactive"]["version"], "资源版本不同，请重新本地发布")
    paths = {"works.json": common.sha256_file(root/"works.json")}
    prefix = "static/interactive/"+wid+"/"
    for f in current["files"]:
        paths[prefix+common.safe_relpath(f["path"]).as_posix()] = f["sha256"]
    cover = work.get("cover","")
    if cover:
        public = [a.get("public") or {} for a in media_library.list_assets(root)]
        match = next((p for p in public if p.get("path")==cover),None)
        if match and cover.startswith("static/portfolio/"):
            paths[cover] = match["sha256"]
        else:
            require(re.fullmatch(r"static/(images|portfolio)/[^/]+\.(png|jpg|jpeg|webp)",cover,re.I)
                    and publisher.git("ls-files","--",cover)
                    and not publisher.git("status","--porcelain","--",cover),"请用素材库选择已确认公开的封面")
    for name,digest in paths.items():
        path = root/name
        require(path.resolve()==path and path.is_file() and common.sha256_file(path)==digest,
                "文件已变更或缺失，请重新确认 · "+name)
    removed = sorted(set(publisher.git("ls-files","-z","--",prefix).strip("\0").split("\0"))-set(paths)-{""})
    require(all(not (root/name).exists() for name in removed),"旧版资源尚未清理")
    files = sorted(paths)+removed
    require(len(files)<500 and sum(map(len,files))<20000,"文件过多，请精简资源")
    return dict(head=head,work=work,files=files,deleted=removed,hashes=paths,target=publisher.settings())

def handle(data):
    wid = str(data.get("id",""))
    pending = management.read(management.PENDING)
    if data["action"]=="release.article":
        post = next((p for p in build.load_posts()[0] if p.slug == data.get("slug") and not p.draft),None)
        require(post, "请先保存非草稿文章")
        return {"manifest":publisher.article_manifest(post)}
    if data["action"]=="release.queue":
        root = publisher.BASE
        old = json.loads(publisher.git("show","HEAD:works.json"))
        previous = {w["id"]: w for w in old["works"]}
        current = json.loads((root/"works.json").read_text("utf8"))["works"]
        works = [dict(id=w["id"],title=w["title"]) for w in current
                 if w.get("kind")=="interactive" and previous.get(w["id"])!=w]
        works.extend(dict(id=wid,title="下架 · "+w["title"]) for wid,w in previous.items()
                     if w.get("kind")=="interactive" and not any(c.get("id")==wid for c in current))
        changed = set(publisher.git("diff","--name-only","-z","HEAD","--","posts").split("\0"))
        changed.update(publisher.git("ls-files","-z","--others","--exclude-standard","--","posts").split("\0"))
        articles = [dict(slug=p.slug,title=p.title or p.title_en) for p in build.load_posts()[0]
                    if not p.draft and p.source.relative_to(root).as_posix() in changed]
        return dict(works=works,articles=articles,pending=pending.get("work",""))
    if data["action"]=="release.status":
        return {**publisher.deploy_status(str(data.get("revision",""))),"site":publisher.settings()["site"]}
    if pending:
        require(pending.get("work")==wid,"请先处理已有待推送任务")
        if data["action"]=="release.send" and data.get("confirm") is True and data.get("revision")==pending["revision"]:
            return management.retry(data)
        return {"pending":{**pending,"target":publisher.settings()}}
    proposal = plan(wid)
    if data["action"]=="release.plan":
        return {"plan":proposal}
    require(data["action"]=="release.send" and data.get("confirm") is True and data.get("plan")==proposal,
            "请重新确认清单")
    head = publisher.check_main()
    result = build.build_site(include_drafts=False)
    publisher.audit_build(result.output)
    require(head==proposal["head"] and plan(wid)==proposal,"文件有变，请重新确认")
    rev = publisher.commit_paths(head,proposal["files"],("Withdraw " if proposal.get("withdraw") else "Publish interactive ")+wid)
    management.store(management.PENDING,dict(parent=head,revision=rev,work=wid,slugs=[],removed=False,
                     title=proposal["work"]["title"],files=len(proposal["files"])))
    publisher.send_revision(rev)
    management.PENDING.unlink(missing_ok=True)
    publisher.log_publish(wid,proposal["work"]["title"],rev,"pushed",len(proposal["files"]),0)
    return {"revision":rev}
