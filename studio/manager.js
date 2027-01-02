"use strict";
/* Local Studio only. All displayed article text is inserted as text, never as HTML. */
function createArticleManager({api,formatError,onEdit,onChange,columns,target}) {

  const $ = selector => document.querySelector(selector);
  const panel = $("#library"), menu = $("#post-actions"), confirmBox = $("#lib-confirm");
  const rows = $("[data-lib-rows]"), tabs = Array.from(panel.querySelectorAll("[data-tab]"));
  const query = $("[data-lib-query]"), section = $("[data-lib-section]");
  const filter = $("[data-lib-state]"), order = $("[data-lib-order]");
  const all = $("[data-lib-all]"), retry = $("[data-lib-retry]");
  const message = $("[data-lib-message]"), refresh = $("[data-lib-refresh]");
  const selected = new Set();
  let data, published, tab="posts", view=[], busy=false, sequence=0, timer;
  let deployTimer, previewBox, revertBtn;
  const labels = {live:"已上线",local:"仅本地",changed:"待更新",off:"已下架",unknown:"待核对",deploying:"部署中"};
  const verbs = {edit:"编辑文章",copy:"复制为新草稿",pin:"置顶",unpin:"取消置顶",draft:"转为本地草稿",
    publish:"发布到网站",withdraw:"从网站下架",delete:"移入回收站",restore:"恢复为草稿",retry:"重试推送"};
  const request = (name,body={}) => api("/api/manage/"+name,{method:"POST",body});
  function elem(tag,cls,text) {
    const el=document.createElement(tag);
    if(cls) el.className=cls;
    if(text!==undefined) el.textContent=text;
    return el;
  }
  function button(text,fn,cls="") {
    const el=elem("button",cls,text);
    el.type="button";
    el.onclick=fn;
    return el;
  }
  function notice(text,kind="") {
    message.textContent=text;
    message.dataset.kind=kind;
  }
  function setBusy(value) {
    busy=value;
    panel.querySelector(".library-shell").inert=value;
    panel.setAttribute("aria-busy",String(value));
  }
  function status(post) {
    const file=data.files[post.slug];
    if(!file || !data.head) return "unknown";
    if(!published) return !file.tracked && !file.withdrawn ? "local" : "unknown";
    const present=published.slugs.includes(post.slug);
    if(published.revision!==data.head) return "unknown";
    if(present) return (file.changed || post.draft || !file.tracked) ? "changed" : "live";
    return file.withdrawn ? "off" : "local";
  }
  function matches(p) {
    if(section.value && (p.section||"none")!==section.value) return false;
    if(tab==="posts" && filter.value) {
      const ok = filter.value==="draft" ? p.draft : filter.value==="pinned" ? p.pinned : status(p)===filter.value;
      if(!ok) return false;
    }
    const haystack=[p.title,p.title_en,p.slug,...(p.tags||[])].join(" ").toLowerCase();
    return query.value.trim().toLowerCase().split(/\s+/).every(word=>haystack.includes(word));
  }
  function key(p) { return tab==="bin"?p.id:p.slug; }
  function selection() { return view.filter(p=>selected.has(key(p))); }
  function updateBar() {
    const list=selection();
    const bar=$("[data-batch]");
    bar.replaceChildren();
    all.indeterminate=list.length>0 && list.length<view.length;
    all.checked=view.length>0 && list.length===view.length;
    all.disabled=!view.length;
    $("[data-lib-count]").textContent="全选本页 · "+view.length+" 篇";
    $("[data-lib-selected]").textContent=list.length ? "已选 "+list.length+" 篇" :
      tab==="bin" ? "恢复后仅在本机保留草稿" : "勾选文章可批量管理";
    if(!list.length) return;
    const actions=tab==="bin"?["restore"]:["pin","unpin","draft","publish","withdraw","delete"];
    for(const action of actions) {
      const b=button(verbs[action],()=>ask(action,list),action==="delete"?"lib-red":"");
      if(action==="withdraw" && list.some(p=>!data.files[p.slug]?.tracked)) {
        b.disabled=true;
        b.title="下架只适用于已纳入 main 的文章";
      }
      bar.append(b);
    }
  }
  function render() {
    const bin=tab==="bin";
    tabs.forEach(b=>{
      b.setAttribute("aria-pressed",String(b.dataset.tab===tab));
      b.querySelector("span").textContent=(b.dataset.tab==="bin"?data.trash:data.posts).length;
    });
    filter.hidden=bin;
    retry.hidden=!data.pending;
    view=(bin?data.trash:data.posts).filter(matches);
    view.sort((a,b)=>{
      if(order.value==="name") return a.title.localeCompare(b.title,"zh-CN");
      return (a.removed||a.date).localeCompare(b.removed||b.date)*(order.value==="old"?1:-1);
    });
    const visible=new Set(view.map(key));
    for(const id of selected) if(!visible.has(id)) selected.delete(id);
    rows.replaceChildren();
    if(!view.length) rows.append(elem("p","lib-empty",bin&&!data.trash.length?"回收站是空的":"没有找到符合条件的文章"));
    for(const p of view) {
      const row=elem("div","lib-row");
      const first=elem("div","lib-first");
      const cb=elem("input");
      cb.type="checkbox";
      cb.checked=selected.has(key(p));
      cb.setAttribute("aria-label","选择 "+p.title);
      row.classList.toggle("is-selected",cb.checked);
      cb.onchange=()=>{
        if(cb.checked) selected.add(key(p)); else selected.delete(key(p));
        row.classList.toggle("is-selected",cb.checked);
        updateBar();
      };
      const info=elem("div","lib-info");
      const title=bin?elem("strong","lib-name",p.title):button(p.title,()=>edit(p.slug),"lib-name");
      title.title=p.title;
      const line=elem("div","lib-title");
      if(p.pinned) line.append(elem("span","lib-pin","置顶"));
      line.append(title);
      info.append(line,elem("small","",bin?
        p.removed.slice(0,16).replace("T"," ")+" 移除 · "+p.slug :
        [p.date,p.draft?"本地草稿":"",p.has_en&&p.has_zh?"双语":"",p.slug].filter(Boolean).join("  ·  ")));
      first.append(cb,info);
      row.append(first,elem("span","lib-col",columns()[p.section]||"未分类"));
      const state=bin?"bin":status(p);
      const badge=elem("span","lib-badge "+state,bin?"已回收":labels[state]);
      if(!bin && published?.slugs.includes(p.slug)) badge.title="当前官网首页仍列出这篇文章";
      row.append(badge);
      const buttons=elem("div","lib-buttons");
      if(bin) buttons.append(button("恢复",()=>ask("restore",[p]),"lib-edit"));
      else {
        buttons.append(button("编辑",()=>edit(p.slug),"lib-edit"));
        const more=button("···",()=>options(p),"lib-more");
        more.setAttribute("aria-label","管理 "+p.title);
        buttons.append(more);
      }
      row.append(buttons);
      rows.append(row);
    }
    updateBar();
    updateRevert();
  }
  function edit(slug) {
    if(busy) return;
    menu.close();
    panel.close();
    onEdit(slug);
  }
  function options(p) {
    if(!p||busy) return;
    $("#post-action-title").textContent=p.title;
    const optionsBox=$("[data-post-options]");
    optionsBox.replaceChildren();
    const actions=["edit","copy",p.pinned?"unpin":"pin",...(!p.draft?["draft"]:[]),"publish",
                   ...(data.files[p.slug]?.tracked?["withdraw"]:[]),"delete"];
    for(const action of actions) {
      const syncDelete=action==="delete"&&data.files[p.slug]?.tracked;
      const label=syncDelete?"同步删除并移入回收站":verbs[action];
      const b=button(label,()=>{
        menu.close();
        if(action==="edit") edit(p.slug);
        else ask(action,[p]);
      },action==="delete"?"lib-red":"");
      b.dataset.operation=action;
      if(action==="publish" && status(p)==="live") b.disabled=true;
      optionsBox.append(b);
    }
    if(!menu.open) menu.showModal();
  }
  function ask(action,list) {
    if(busy||(!list.length&&action!=="retry")) return;
    if(action==="publish"&&list.length===1){preview(list[0]);return;}
    confirmAction(action,list);
  }
  function confirmAction(action,list) {
    const tracked=list.filter(p=>data.files[p.slug]?.tracked).length;
    const sync=["publish","withdraw","retry"].includes(action)||(action==="delete"&&tracked>0);
    const hints={
      copy:"生成独立网址标识，复制两种语言的内容及图片引用。副本默认不置顶，不会自动上线。",
      pin:"在首页、所属栏目置顶。先保存到本机，发布后官网更新。",
      unpin:"取消置顶并保存到本机，发布后官网更新。",
      draft:"只改本地草稿标记。已上线的版本仍可访问。要撤下官网页面，请选择「从网站下架」。",
      publish:"将所选文章转为非草稿并提交两种语言的内容和引用的新增图片，推送至 main。请确认内容可公开。",
      withdraw:"从 main 移除所选文章，部署后中英文页面均下架。本机保留原稿并转为草稿，图片和评论不变。",
      delete:(tracked ? "其中 "+tracked+" 篇将从 main 移除，部署后官网同步删除。" : "所选文章不在当前 main 中，不推送。")+
        "本机原稿存入回收站，可恢复为草稿。图片、评论与 Git 历史保留。",
      restore:"保留原网址标识和两种语言内容，恢复到本机草稿。同名时停止，不覆盖现有文章。",
      retry:"仅重试上次已生成的提交 "+(data.pending||"").slice(0,8)+"，不会添加新修改。"
    };
    $("[data-impact]").textContent=sync?"GITHUB  /  MAIN　·　影响官网":"LOCAL　·　仅在本机";
    $("#action-heading").textContent=verbs[action]+(list.length?" · "+list.length+" 篇":"");
    $("[data-lib-summary]").textContent=hints[action];
    const titles=$("[data-lib-titles]");
    titles.replaceChildren(...list.map(p=>elem("li","",p.title+"  /  "+p.slug)));
    const accept=$("[data-lib-accept]");
    accept.textContent=action==="delete"&&sync?"确认同步删除":"确认"+verbs[action];
    accept.className=["withdraw","delete"].includes(action)?"danger":"";
    const payload={action,head:data.head,revision:data.pending,sync,target:target(),
      items:list.map(p=>({id:key(p),version:p.version}))};
    accept.onclick=()=>{confirmBox.close();apply(payload);};
    confirmBox.showModal();
    $("[data-lib-cancel]").focus();
  }
  async function pagesConfirmed(id,result,task) {
    for(let i=0;i<task.slugs.length;i+=4) {
      if(id!==sequence||!panel.open) return false;
      const part=task.slugs.slice(i,i+4);
      if(!part.every(s=>result.slugs.includes(s)!==task.removed)) return false;
      if(!(await request("verify",{revision:task.revision,slugs:part,removed:task.removed})).verified) return false;
    }
    return true;
  }
  async function confirmLive(id,task,elapsed) {
    const revision=task?.revision;
    let ok=false;
    try {
      const result=await request("online");
      if(id!==sequence||!panel.open) return;
      published=result;render();
      ok=result.revision===revision&&(!task.slugs.length||await pagesConfirmed(id,result,task));
    } catch(_) {}
    if(id!==sequence||!panel.open) return;
    notice("已上线 · "+(revision||"").slice(0,8)+" · 用时 "+elapsed+" 秒"+(ok?" · 页面已核对":" · 页面待核对"));
  }
  function watchDeploy(id,task) {
    const revision=task?.revision;
    if(!revision||id!==sequence||!panel.open) return;
    const started=Date.now();
    let paused=false;
    const resume=()=>{
      paused=false;
      if(id===sequence&&panel.open) tick();
    };
    const tick=async()=>{
      if(id!==sequence||!panel.open) return;
      if(document.hidden) {
        if(!paused){paused=true;document.addEventListener("visibilitychange",resume,{once:true});}
        return;
      }
      let status=null;
      try {status=await request("deploy",{revision});} catch(_) {}
      if(id!==sequence||!panel.open) return;
      const elapsed=Math.round((Date.now()-started)/1000);
      if(status&&status.live) {
        notice("已上线 · "+revision.slice(0,8)+" · 用时 "+elapsed+" 秒");
        confirmLive(id,task,elapsed);
        return;
      }
      if(elapsed>=120) {
        notice("超时未确认 · "+revision.slice(0,8)+" · 已等待 "+elapsed+" 秒，请稍后点「核对官网」");
        return;
      }
      notice("仍在部署 · "+revision.slice(0,8)+" · 已等待 "+elapsed+" 秒");
      deployTimer=setTimeout(tick,8000);
    };
    tick();
  }
  function previewDialog() {
    if(previewBox) return previewBox;
    previewBox=document.createElement("dialog");
    previewBox.className="lib-popup pub-preview";
    previewBox.setAttribute("aria-label","发布前预览");
    const close=elem("button","lib-x","×");
    close.type="button";
    close.onclick=()=>previewBox.close();
    previewBox.append(close,elem("small","","PUBLISH PREVIEW　/　MAIN"));
    const title=elem("h3","");
    title.dataset.pubTitle="";
    previewBox.append(title);
    const state=elem("div","pub-status","");
    state.dataset.pubStatus="";
    previewBox.append(state);
    previewBox.append(elem("h4","","将提交的文件"));
    const files=elem("ul","pub-files");
    files.dataset.pubFiles="";
    previewBox.append(files);
    previewBox.append(elem("h4","","会影响的页面"));
    const pages=elem("ul","pub-pages");
    pages.dataset.pubPages="";
    previewBox.append(pages);
    const last=elem("p","pub-last","");
    last.dataset.pubLast="";
    previewBox.append(last);
    const actions=elem("div","lib-confirm-actions");
    const cancel=elem("button","","取消");
    cancel.type="button";
    cancel.onclick=()=>previewBox.close();
    const go=elem("button","","继续发布");
    go.type="button";
    go.dataset.pubGo="";
    go.disabled=true;
    actions.append(cancel,go);
    previewBox.append(actions);
    document.body.append(previewBox);
    return previewBox;
  }
  async function preview(p) {
    if(busy) return;
    const box=previewDialog();
    const title=box.querySelector("[data-pub-title]");
    const state=box.querySelector("[data-pub-status]");
    const files=box.querySelector("[data-pub-files]");
    const pages=box.querySelector("[data-pub-pages]");
    const last=box.querySelector("[data-pub-last]");
    const go=box.querySelector("[data-pub-go]");
    title.textContent=p.title;
    state.textContent="正在读取发布条件…";
    state.className="pub-status";
    files.replaceChildren();
    pages.replaceChildren();
    last.textContent="";
    go.disabled=true;
  // 预览窗口本身就是确认层：点「继续发布」直接执行，不再叠第二个确认框。
  go.onclick=()=>{
    if(go.disabled) return;
    box.close();
    const payload={action:"publish",head:data.head,revision:data.pending,sync:true,target:target(),
      items:[{id:key(p),version:p.version}]};
    apply(payload);
  };
    if(!box.open) box.showModal();
    try {
      const impact=await request("impact",{slug:p.slug});
      if(!box.open) return;
      title.textContent=impact.title||p.title;
      const changing=impact.files.filter(f=>f.new||f.changed).length;
      state.textContent=impact.ok
        ?("前置条件已满足：将提交 "+changing+" 个文件并推送到 main。")
        :("暂不能发布："+impact.reason);
      state.className="pub-status "+(impact.ok?"ok":"bad");
      for(const file of impact.files) files.append(elem("li","",file.path+(file.new?"  ·  新增":"  ·  修改")));
      if(!impact.files.length) files.append(elem("li","","没有需要提交的文件"));
      for(const page of impact.pages) pages.append(elem("li","",page.label+"　"+page.path));
      if(!impact.pages.length) pages.append(elem("li","","未推导到受影响页面"));
      last.textContent=impact.last
        ?"上次发布："+String(impact.last.time||"").replace("T"," ").slice(0,19)+" · "+
          (impact.last.title||impact.last.slug||"")+" · "+String(impact.last.revision||"").slice(0,7)
        :"上次发布：暂无记录";
      go.disabled=!impact.ok;
    } catch(error) {
      if(!box.open) return;
      state.textContent="读取发布预览失败："+formatError(error)+"　·　可直接继续发布，服务端会再次校验。";
      state.className="pub-status bad";
      go.disabled=false;
    }
  }
  function revertReady() {
    return Boolean(!busy&&data&&!data.pending&&data.last&&data.head&&
      data.last.revision===data.head&&data.last.kind!=="revert");
  }
  function updateRevert() {
    if(!revertBtn||!data) return;
    revertBtn.hidden=!data.last;
    revertBtn.disabled=!revertReady();
    revertBtn.title=revertReady()
      ?"为提交 "+String(data.last.revision||"").slice(0,8)+" 生成撤销提交（仅本机，不会自动上线）"
      :(data.pending?"请先处理待推送提交":"没有可撤销的发布");
  }
  function revert() {
    if(busy||!revertReady()) return;
    const last=data.last;
    message.textContent="";
    $("[data-impact]").textContent="MAIN　·　仅在本机生成撤销提交";
    $("#action-heading").textContent="撤销上次发布";
    $("[data-lib-summary]").textContent="将为提交 "+String(last.revision||"").slice(0,8)+
      "（"+(last.title||last.slug||"上次发布")+"）生成一个反向提交。只在本机提交，不会自动推送；"+
      "生成后可用「重试推送」自行决定是否上线。";
    const titles=$("[data-lib-titles]");
    titles.replaceChildren(
      elem("li","","上次发布："+String(last.time||"").replace("T"," ").slice(0,19)),
      elem("li","","提交："+(last.revision||"")),
      elem("li","","标题："+(last.title||last.slug||"")));
    const accept=$("[data-lib-accept]");
    accept.textContent="确认生成撤销提交";
    accept.className="danger";
    accept.onclick=()=>{confirmBox.close();applyRevert();};
    confirmBox.showModal();
    $("[data-lib-cancel]").focus();
  }
  async function applyRevert() {
    if(busy) return;
    setBusy(true);
    clearTimeout(timer);
    clearTimeout(deployTimer);
    notice("正在生成撤销提交，请勿关闭窗口…");
    try {
      const result=await request("revert",{confirm:true,head:data.head,target:target()});
      published=null;
      await onChange(result.slugs||[],false);
      await load();
      notice("已生成撤销提交 "+result.short+"，请确认无误后用「重试推送」上线。");
    } catch(error) {
      try {await load();} catch(_) {}
      notice(formatError(error),"error");
    } finally {setBusy(false);}
  }
  async function verify(id,task,attempt=0) {
    const revision=task?.revision;
    if(id!==sequence||!panel.open) return;
    try {
      const result=await request("online");
      if(id!==sequence||!panel.open) return;
      published=result;
      render();
      if(revision && result.revision===revision) {
        for(let i=0;i<task.slugs.length;i+=4) {
          if(id!==sequence||!panel.open) return;
          const slugs=task.slugs.slice(i,i+4);
          if(!slugs.every(s=>result.slugs.includes(s)!==task.removed) ||
             !(await request("verify",{revision,slugs,removed:task.removed})).verified) throw new Error();
        }
        if(id!==sequence||!panel.open) return;
      }
      if(!revision || result.revision===revision) {
        notice(data.pending?"本地已有待推送提交，请先重试。":
          result.revision===data.head?"已核对官网 · "+result.revision.slice(0,8)+"　·　"+result.slugs.length+" 篇公开":
          "官网版本和本地不同，请稍后刷新或检查 Git 版本。");
        return;
      }
    } catch(error) {
      if(id!==sequence) return;
      if(!revision) {notice(formatError(error),"error");return;}
    }
    if(attempt>=15) {notice("已推送，官网部署尚未确认，请稍后核对。");return;}
    notice("已推送 "+revision.slice(0,8)+" · 正在核对官网…");
    timer=setTimeout(()=>verify(id,task,attempt+1),5000);
  }
  async function load() {
    data=await request("list");
    render();
  }
  async function apply(payload) {
    setBusy(true);
    clearTimeout(timer);
    const id=++sequence;
    notice("正在处理，请勿关闭窗口…");
    try {
      const result=await request("apply",payload);
      selected.clear();
      const affected=payload.items.map(i=>i.id);
      await onChange(affected,payload.action==="delete");
      if(payload.action==="restore"||payload.action==="copy") resetFilters("posts");
      if(result.revision) published=null;
      await load();
      notice(verbs[payload.action]+"完成 · "+result.count+" 篇"+(result.revision?" · 等待官网更新":" · 仅本地"));
      if(result.revision) watchDeploy(id,result);
    } catch(error) {
      selected.clear();
      try {
        await load();
        await onChange(payload.items.map(i=>i.id),false);
      } catch (_) {}
      notice(formatError(error),"error");
    } finally { setBusy(false); }
  }
  function resetFilters(next) {
    tab=next;
    selected.clear();
    query.value=filter.value=section.value="";
    order.value="new";
  }
  async function open(slug,removing) {
    if(panel.open||busy) return;
    const id=++sequence;
    published=null;
    section.replaceChildren(new Option("全部栏目",""));
    Object.entries(columns()).forEach(([k,v])=>section.add(new Option(v,k)));
    section.add(new Option("未分类","none"));
    rows.replaceChildren();
    resetFilters("posts");
    panel.showModal();
    setBusy(true);
    notice("正在读取本地文章…");
    try {
      await load();
      notice("正在核对官网…");
      const p=data.posts.find(p=>p.slug===slug);
      if(slug&&!p) throw new Error("该文章已变更，请刷新列表。");
      setBusy(false);
      if(p) removing?ask("delete",[p]):options(p);
      else if (panel.open && window.matchMedia && window.matchMedia("(pointer: fine)").matches) {
        query.focus({preventScroll:true});
      }
      verify(id);
    } catch(e) {notice(formatError(e),"error");}
    finally {setBusy(false);}
  }
  tabs.forEach(b=>b.onclick=()=>{resetFilters(b.dataset.tab);render();});
  for(const input of [query,filter,section,order]) input.oninput=()=>{selected.clear();render();};
  all.onchange=()=>{
    selected.clear();
    if(all.checked) view.forEach(p=>selected.add(key(p)));
    render();
  };
  retry.onclick=()=>ask("retry",[]);
  revertBtn=button("撤销上次发布",revert,"lib-revert");
  revertBtn.hidden=true;
  revertBtn.disabled=true;
  retry.after(revertBtn);
  refresh.onclick=async()=>{
    const id=++sequence;
    setBusy(true);
    selected.clear();
    notice("正在刷新…");
    try {await load();verify(id);} catch(e){notice(formatError(e),"error");}
    finally{setBusy(false);}
  };
  panel.oncancel=e=>{if (busy) e.preventDefault();};
  panel.onclose=()=>{++sequence;clearTimeout(timer);clearTimeout(deployTimer);};
  $("[data-lib-close]").onclick=()=>panel.close();

  $("[data-options-close]").onclick=()=>menu.close();
  $("[data-lib-cancel]").onclick=()=>confirmBox.close();
  return {open};
}
