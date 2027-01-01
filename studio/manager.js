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
      if(result.revision) verify(id,result);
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
  refresh.onclick=async()=>{
    const id=++sequence;
    setBusy(true);
    selected.clear();
    notice("正在刷新…");
    try {await load();verify(id);} catch(e){notice(formatError(e),"error");}
    finally{setBusy(false);}
  };
  panel.oncancel=e=>{if (busy) e.preventDefault();};
  panel.onclose=()=>{++sequence;clearTimeout(timer);};
  $("[data-lib-close]").onclick=()=>panel.close();

  $("[data-options-close]").onclick=()=>menu.close();
  $("[data-lib-cancel]").onclick=()=>confirmBox.close();
  return {open};
}
