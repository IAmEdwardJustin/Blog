"use strict";
function initBooks({api,formatError,collectPayload,loadPosts,openPost,state,toast}){
  const request=(op,data={})=>api("/api/manage/books",{method:"POST",body:{...data,op}});
  const box=document.querySelector("#manuscripts");
  const $=s=>box.querySelector(s);
  const title=$("[data-book-title]"),content=$("textarea"),status=$("output"),select=$("select"),nav=$("nav");
  let draft={},lang="",dirty=false,timer,busy=false,revision=0;

  // 加密备份与恢复：容器格式见 books.py 的 ENBX1，这里只做口令输入与结果展示。
  const CRYPTO_TEXT={
    zh:{
      backup:"加密备份",restore:"恢复加密备份",
      note:"加密备份不进入 Git、网站构建或普通备份；口令丢失后无法找回。",
      backupTitle:"加密备份私稿室",restoreTitle:"恢复加密备份",
      backupHint:"把整个私稿室目录打包成一个 .enbx 加密文件，默认保存在本机 EdwardNotes\\Backups。只包含已经保存到本机的私稿；口令不会出现在日志、网址或错误信息里，也无法找回。",
      restoreHint:"从 .enbx 解密并解压到新的 Manuscripts-restored-<时间戳> 目录；原有私稿室不会被改动或覆盖。",
      pass:"口令（至少 12 个字符）",again:"再次输入口令",pick:"选择备份",
      submitBackup:"开始加密备份",submitRestore:"解密并恢复",cancel:"关闭",
      encrypting:"正在本机加密…",loading:"正在读取备份列表…",restoring:"正在解密并校验…",
      short:"口令至少需要 12 个字符",mismatch:"两次输入的口令不一致",needPass:"请先输入口令",
      noBackup:"备份目录里还没有 .enbx 文件",
      backupDone:r=>"已加密备份 "+r.files+" 个文件（"+r.bytes+" 字节）到 "+r.path,
      restoreDone:r=>"已恢复到 "+r.target+" · "+r.files+" 个文件 · 原有私稿室未被改动"
    },
    en:{
      backup:"Encrypted backup",restore:"Restore encrypted backup",
      note:"Encrypted backups stay out of Git, site builds and ordinary backups. A lost passphrase cannot be recovered.",
      backupTitle:"Encrypt a vault backup",restoreTitle:"Restore encrypted backup",
      backupHint:"Pack the whole private vault into one .enbx file encrypted with your passphrase and saved under EdwardNotes\\Backups on this machine. Only drafts already saved locally are included; the passphrase never appears in logs, URLs or error messages, and cannot be recovered.",
      restoreHint:"Decrypt and unpack into a new Manuscripts-restored-<timestamp> folder. Your existing private vault is never modified or overwritten.",
      pass:"Passphrase (12 characters minimum)",again:"Repeat the passphrase",pick:"Choose a backup",
      submitBackup:"Create encrypted backup",submitRestore:"Decrypt and restore",cancel:"Close",
      encrypting:"Encrypting locally…",loading:"Reading the backup list…",restoring:"Decrypting and verifying…",
      short:"The passphrase needs at least 12 characters",mismatch:"The two passphrases do not match",needPass:"Enter the passphrase first",
      noBackup:"No .enbx backup in the Backups folder yet",
      backupDone:r=>"Encrypted "+r.files+" files ("+r.bytes+" bytes) into "+r.path,
      restoreDone:r=>"Restored "+r.files+" files to "+r.target+" · the existing private vault was not modified"
    }
  };
  const cryptoText=()=>(document.documentElement.lang||"zh").toLowerCase().startsWith("zh")?CRYPTO_TEXT.zh:CRYPTO_TEXT.en;
  const cryptoSize=n=>n>=1048576?(n/1048576).toFixed(1)+" MB":n>=1024?Math.round(n/1024)+" KB":n+" B";
  // 入口行：插在私稿历史与状态行之间，复用私稿室面板已有按钮样式。
  const cryptoRow=document.createElement("div");
  cryptoRow.style.cssText="display:flex;flex-wrap:wrap;gap:8px;margin:12px 0";
  const cryptoBackup=document.createElement("button");
  cryptoBackup.type="button";cryptoBackup.dataset.vaultBackup="";
  const cryptoRestore=document.createElement("button");
  cryptoRestore.type="button";cryptoRestore.dataset.vaultRestore="";
  cryptoRow.append(cryptoBackup,cryptoRestore);
  const cryptoNote=document.createElement("small");
  cryptoNote.style.cssText="display:block;font-size:12px;line-height:1.6;margin:-4px 0 12px";
  const applyCryptoLabels=()=>{
    const t=cryptoText();
    cryptoBackup.textContent=t.backup;
    cryptoRestore.textContent=t.restore;
    cryptoNote.textContent=t.note;
  };
  applyCryptoLabels();
  status.before(cryptoRow,cryptoNote);
  // 口令弹层：复用私稿室里已有的按钮/输入样式，用原生 dialog 叠在私稿室之上。
  const cryptoLayer=document.createElement("dialog");
  cryptoLayer.setAttribute("aria-label","加密备份");
  cryptoLayer.style.cssText="margin:auto;width:min(92vw,560px);max-height:88dvh;overflow:auto;border:1px solid var(--line);border-radius:16px;padding:22px;background:var(--surface);color:var(--ink);font-family:var(--sans);font-size:14px;line-height:1.7";
  const cryptoHeading=document.createElement("h2");
  cryptoHeading.style.cssText="font-family:var(--serif);font-size:24px;margin:0 0 10px";
  const cryptoHint=document.createElement("p");
  cryptoHint.style.cssText="margin:0 0 14px;font-size:13px;line-height:1.7;color:var(--ink-soft)";
  const cryptoFields=document.createElement("div");
  cryptoFields.style.cssText="display:grid;gap:10px";
  const cryptoResult=document.createElement("output");
  cryptoResult.style.cssText="display:block;margin:14px 0 0;font:13px var(--mono);color:var(--accent-deep);white-space:pre-wrap;word-break:break-all";
  const cryptoButtons=document.createElement("div");
  cryptoButtons.style.cssText="display:flex;flex-wrap:wrap;gap:8px;margin-top:16px";
  const cryptoSubmit=document.createElement("button");
  cryptoSubmit.type="button";cryptoSubmit.dataset.vaultSubmit="";
  const cryptoClose=document.createElement("button");
  cryptoClose.type="button";cryptoClose.dataset.vaultClose="";
  cryptoButtons.append(cryptoSubmit,cryptoClose);
  cryptoLayer.append(cryptoHeading,cryptoHint,cryptoFields,cryptoResult,cryptoButtons);
  cryptoClose.onclick=()=>cryptoLayer.close();
  cryptoLayer.addEventListener("cancel",event=>{if(busy)event.preventDefault();});
  cryptoLayer.addEventListener("keydown",event=>{
    if(event.key==="Enter"&&event.target&&event.target.tagName==="INPUT"){
      event.preventDefault();cryptoSubmit.click();
    }
  });
  box.addEventListener("close",()=>{if(cryptoLayer.open)cryptoLayer.close();});
  function cryptoField(caption,control){
    const label=document.createElement("label");
    label.style.cssText="display:grid;gap:6px;font-size:13px";
    const text=document.createElement("span");
    text.textContent=caption;
    label.append(text,control);
    cryptoFields.append(label);
    return control;
  }
  function cryptoControl(tag,style,props){
    const node=document.createElement(tag);
    node.style.cssText=style;
    for(const key of Object.keys(props||{}))node[key]=props[key];
    return node;
  }
  const cryptoInputStyle="width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:var(--surface-2);color:inherit;font:14px var(--sans)";
  function cryptoShow(){
    if(!cryptoLayer.isConnected)box.append(cryptoLayer);
    if(!cryptoLayer.open)cryptoLayer.showModal();
    const first=cryptoFields.querySelector("input");
    if(first)first.focus();
  }
  async function cryptoRun(message,work){
    if(busy)return;
    busy=true;
    cryptoSubmit.disabled=cryptoClose.disabled=true;
    cryptoResult.textContent=message;
    try{await work();}
    catch(error){cryptoResult.textContent=formatError(error);}
    finally{busy=false;cryptoSubmit.disabled=cryptoClose.disabled=false;}
  }
  function openCryptoBackup(){
    if(busy)return;
    const t=cryptoText();
    cryptoHeading.textContent=t.backupTitle;
    cryptoHint.textContent=t.backupHint;
    cryptoResult.textContent="";
    cryptoFields.replaceChildren();
    cryptoSubmit.textContent=t.submitBackup;
    cryptoClose.textContent=t.cancel;
    cryptoSubmit.disabled=cryptoClose.disabled=false;
    const pass=cryptoField(t.pass,cryptoControl("input",cryptoInputStyle,{type:"password",autocomplete:"new-password",maxLength:1024}));
    const again=cryptoField(t.again,cryptoControl("input",cryptoInputStyle,{type:"password",autocomplete:"new-password",maxLength:1024}));
    cryptoSubmit.onclick=()=>cryptoRun(t.encrypting,async()=>{
      if(!pass.value)throw Error(t.needPass);
      if(pass.value.length<12)throw Error(t.short);
      if(pass.value!==again.value)throw Error(t.mismatch);
      if(dirty)await save();
      const result=await request("backup-encrypted",{passphrase:pass.value});
      pass.value="";again.value="";
      cryptoResult.textContent=t.backupDone(result);
      status.textContent=t.backupDone(result);
    });
    cryptoShow();
  }
  async function openCryptoRestore(){
    if(busy)return;
    const t=cryptoText();
    cryptoHeading.textContent=t.restoreTitle;
    cryptoHint.textContent=t.restoreHint;
    cryptoResult.textContent="";
    cryptoFields.replaceChildren();
    cryptoSubmit.textContent=t.submitRestore;
    cryptoClose.textContent=t.cancel;
    cryptoSubmit.disabled=cryptoClose.disabled=false;
    const pick=cryptoField(t.pick,cryptoControl("select",cryptoInputStyle));
    const pass=cryptoField(t.pass,cryptoControl("input",cryptoInputStyle,{type:"password",autocomplete:"new-password",maxLength:1024}));
    cryptoSubmit.onclick=()=>cryptoRun(t.restoring,async()=>{
      if(!pass.value)throw Error(t.needPass);
      const result=await request("restore-encrypted",{passphrase:pass.value,path:pick.value});
      pass.value="";
      cryptoResult.textContent=t.restoreDone(result);
      status.textContent=t.restoreDone(result);
    });
    cryptoShow();
    cryptoResult.textContent=t.loading;
    try{
      const result=await request("list-encrypted");
      if(!result.backups.length){
        cryptoResult.textContent=t.noBackup;
        cryptoSubmit.disabled=true;
        return;
      }
      for(const item of result.backups){
        pick.add(new Option(item.name+" · "+cryptoSize(item.size)+" · "+item.modified,item.path));
      }
      cryptoResult.textContent="";
    }catch(error){
      cryptoResult.textContent=formatError(error);
    }
  }
  cryptoBackup.onclick=openCryptoBackup;
  cryptoRestore.onclick=()=>openCryptoRestore().catch(error=>{status.textContent=formatError(error);});
  const report=e=>status.textContent=formatError(e);
  // 私稿搜索：只用 createElement 插在列表（nav 里的 select）上方，不改 studio.html 与样式文件。
  // 只调用只读的 search-manuscripts 与 read，不保存、不创建、不删除任何私稿。
  const SEARCH_TEXT={
    zh:{
      label:"搜索本机私稿",placeholder:"搜索标题、正文或标签…（只在本机，不联网）",
      searching:"正在本机搜索…",none:"没有匹配的私稿",
      found:n=>"找到 "+n+" 篇私稿 · 只在本机搜索，不联网、不写日志",
      updated:v=>"修改于 "+v,failed:m=>"搜索失败："+m,
      dirty:"请先保存当前私稿，再打开搜索结果",untitled:"（无标题私稿）"
    },
    en:{
      label:"Search private manuscripts",placeholder:"Search titles, text or tags… (local only)",
      searching:"Searching on this machine…",none:"No matching manuscripts",
      found:n=>n+" manuscript(s) · searched locally, nothing is sent or logged",
      updated:v=>"Updated "+v,failed:m=>"Search failed: "+m,
      dirty:"Save this manuscript before opening a search result",untitled:"(untitled manuscript)"
    }
  };
  const searchText=()=>(document.documentElement.lang||"zh").toLowerCase().startsWith("zh")?SEARCH_TEXT.zh:SEARCH_TEXT.en;
  const searchBox=document.createElement("div");
  searchBox.style.cssText="margin:12px 0 0";
  const searchInput=document.createElement("input");
  searchInput.type="search";
  searchInput.autocomplete="off";
  searchInput.spellcheck=false;
  searchInput.maxLength=200;
  searchInput.style.cssText="width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:var(--surface-2);color:inherit;font:14px var(--sans)";
  const searchNote=document.createElement("div");
  searchNote.setAttribute("role","status");
  searchNote.setAttribute("aria-live","polite");
  searchNote.style.cssText="font:12px/1.6 var(--mono);color:var(--accent-deep);margin:8px 0 0";
  const searchList=document.createElement("div");
  searchList.style.cssText="display:grid;gap:6px;margin:8px 0 0;max-height:38vh;overflow:auto";
  searchBox.append(searchInput,searchNote,searchList);
  const applySearchLabels=()=>{
    const t=searchText();
    searchInput.setAttribute("aria-label",t.label);
    searchInput.placeholder=t.placeholder;
  };
  applySearchLabels();
  nav.before(searchBox);
  let searchTimer=0,searchSeq=0;
  // 高亮一律用 textContent 构造 <mark>，绝不对后端返回的片段使用 innerHTML。
  function searchHighlight(text,query){
    const frag=document.createDocumentFragment();
    const low=text.toLowerCase(),needle=query.toLowerCase();
    let at=0,marks=0;
    if(needle&&low.length===text.length){
      for(;;){
        const hit=low.indexOf(needle,at);
        if(hit<0||marks>=40)break;
        frag.append(document.createTextNode(text.slice(at,hit)));
        const mark=document.createElement("mark");
        mark.style.cssText="background:#f6e58d;color:#24301f;border-radius:3px;padding:0 1px";
        mark.textContent=text.slice(hit,hit+needle.length);
        frag.append(mark);
        at=hit+needle.length;
        marks++;
      }
    }
    frag.append(document.createTextNode(text.slice(at)));
    return frag;
  }
  function searchRow(item,query,t){
    const row=document.createElement("button");
    row.type="button";
    row.style.cssText="display:block;width:100%;text-align:left;padding:9px 11px;border:1px solid var(--line);border-radius:8px;background:var(--surface-2);color:inherit";
    const head=document.createElement("span");
    head.style.cssText="display:block;font:14px/1.5 var(--sans)";
    head.append(searchHighlight(item.title||item.title_en||t.untitled,query));
    row.append(head);
    if(item.title&&item.title_en&&item.title!==item.title_en){
      const second=document.createElement("span");
      second.style.cssText="display:block;font:13px/1.5 var(--sans);opacity:.85";
      second.append(searchHighlight(item.title_en,query));
      row.append(second);
    }
    const meta=document.createElement("span");
    meta.style.cssText="display:block;font:11px/1.6 var(--mono);color:var(--accent-deep)";
    const when=Date.parse(item.updated);
    meta.textContent=t.updated(Number.isNaN(when)?String(item.updated||""):new Date(when).toLocaleString());
    row.append(meta);
    if(item.snippet){
      const snippet=document.createElement("span");
      snippet.style.cssText="display:block;font:13px/1.7 var(--sans);margin-top:3px;word-break:break-word";
      snippet.append(searchHighlight(item.snippet,query));
      row.append(snippet);
    }
    row.onclick=()=>openResult(item.key).catch(report);
    return row;
  }
  async function openResult(key){
    if(!key)return;
    if(dirty){searchNote.textContent=searchText().dirty;return;}
    const data=await request("read",{id:key});
    await refresh();
    reset(data);
  }
  function clearSearch(){
    clearTimeout(searchTimer);
    searchSeq++;
    searchInput.value="";
    searchNote.textContent="";
    searchList.replaceChildren();
  }
  async function searchRun(){
    const t=searchText();
    const query=searchInput.value.trim();
    const seq=++searchSeq;
    if(!query){searchList.replaceChildren();searchNote.textContent="";await refresh();return;}
    searchNote.textContent=t.searching;
    let result;
    try{
      result=await request("search-manuscripts",{query,limit:20});
    }catch(error){
      if(seq===searchSeq){searchList.replaceChildren();searchNote.textContent=t.failed(formatError(error));}
      return;
    }
    if(seq!==searchSeq)return;
    const items=Array.isArray(result.results)?result.results:[];
    searchList.replaceChildren();
    for(const item of items)searchList.append(searchRow(item,query,t));
    if(!items.length){searchNote.textContent=t.none;return;}
    const total=Number.isFinite(result.total)?result.total:items.length;
    searchNote.textContent=t.found(total);
  }
  searchInput.oninput=()=>{
    clearTimeout(searchTimer);
    const query=searchInput.value.trim();
    if(!query){
      searchSeq++;
      searchNote.textContent="";
      searchList.replaceChildren();
      refresh().catch(error=>{searchNote.textContent=formatError(error);});
      return;
    }
    searchTimer=setTimeout(()=>{searchRun().catch(error=>{searchNote.textContent=formatError(error);});},250);
  };
  searchInput.onkeydown=event=>{
    if(event.key!=="Enter")return;
    event.preventDefault();
    const first=searchList.querySelector("button");
    if(first)first.click();
  };
  const capture=()=>{draft["title"+lang]=title.value;draft["content"+lang]=content.value;};
  const meta=document.createElement("nav");
  meta.innerHTML='<input placeholder="文件夹" maxlength="60"><input placeholder="标签，用逗号分隔" maxlength="200"><label><input type="checkbox"> 星标</label><select aria-label="排序"><option>最近更新</option><option>标题排序</option><option>星标优先</option><option>文件夹</option></select><button type="button">移入回收站</button><button type="button">回收站</button>';
  meta.className="private-meta";
  meta.querySelectorAll("input[placeholder]").forEach(input=>{
    input.setAttribute("aria-label",input.placeholder);
  });
  const organize=document.createElement("button");
  organize.type="button";
  organize.textContent="整理与回收站";
  organize.setAttribute("aria-controls","private-organization");
  const organization=document.createElement("div");
  organization.id="private-organization";
  function showOrganization(open){
    organization.hidden=!open;
    organize.setAttribute("aria-expanded",String(open));
  }
  organize.onclick=()=>showOrganization(organization.hidden);
  nav.append(organize);
  nav.after(organization);
  organization.append(meta);
  showOrganization(false);
  const [folder,labels,star,sort,remove,bin]=meta.querySelectorAll("input,select,button");
  const binList=document.createElement("div");meta.after(binList);
  for(const input of [folder,labels,star])input.oninput=()=>{
    Object.assign(draft,{folder:folder.value,labels:labels.value,star:star.checked});changed();
  };
  sort.onchange=()=>refresh().catch(report);
  remove.onclick=()=>run(async()=>{
    if(!draft.id||dirty)throw Error("请先保存当前私稿");
    if(!confirm("移入本机私稿回收站？普通稿与官网不受影响。"))return;
    await request("trash",{id:draft.id,version:draft.version,confirm:true});
    reset();clearSearch();await refresh();
  });
  bin.onclick=()=>run(async()=>{
    if(binList.childElementCount){binList.replaceChildren();return;}
    const {items}=await request("bin");
    if(!items.length){status.textContent="私稿回收站为空";return;}
    for(const item of items){
      const b=document.createElement("button");b.type="button";b.textContent="恢复 · "+item.title;
      b.onclick=()=>run(async()=>{
        await request("recover",{id:item.id,version:item.version,confirm:true});
        await refresh();b.remove();status.textContent="已恢复至私稿列表";
      });
      binList.append(b);
    }
  });
  function display(){
    folder.value=draft.folder||"";labels.value=draft.labels||"";star.checked=!!draft.star;
    title.value=draft["title"+lang]||"";
    content.value=draft["content"+lang]||"";
    for(const b of box.querySelectorAll("[data-lang]"))b.setAttribute("aria-pressed",String(b.dataset.lang===lang));
    const strip=$(".private-images");
    strip.replaceChildren();
    for(const [name,b64] of Object.entries(draft.assets||{})){
      const img=document.createElement("img");
      img.src="data:image/"+(name.endsWith("jpg")?"jpeg":name.split(".").pop())+";base64,"+b64;
      img.title="点击插入图片";
      img.onclick=()=>{content.setRangeText("\n\n![](images/"+name+")\n\n",content.selectionStart,content.selectionEnd,"end");changed();};
      strip.append(img);
    }
  }
  function reset(data={}){
    $("details").open=false;
    clearTimeout(timer);draft=data;lang=!data.title&&data.title_en?"_en":"";dirty=false;revision++;
    select.value=data.id||"";display();
    status.textContent=data.id?"已读取本机私稿":"仅保存在本机 · 不进入网站仓库";
  }
  async function refresh(){
    applyCryptoLabels();
    const result=await request("list");
    select.replaceChildren(new Option("＋ 新建私稿",""));
    if(sort.selectedIndex===1)result.items.sort((a,b)=>a.title.localeCompare(b.title));
    if(sort.selectedIndex===2)result.items.sort((a,b)=>Number(b.star)-Number(a.star));
    if(sort.selectedIndex===3)result.items.sort((a,b)=>a.folder.localeCompare(b.folder));
    for(const item of result.items)select.add(new Option((item.star?"★ ":"")+(item.folder?"["+item.folder+"] ":"")+item.title+(item.tags?" · "+item.tags:""),item.id));
    select.value=draft.id||"";
    $("details p").textContent="普通草稿 "+result.drafts.length+" 篇，未移动。"+result.drafts.join(" · ");
  }
  async function run(fn){
    if(busy)return;
    busy=true;
    const focused=document.activeElement;
    box.querySelector("fieldset").disabled=true;
    try{await fn();}catch(e){report(e);}
    finally{busy=false;box.querySelector("fieldset").disabled=false;if(box.open&&box.contains(focused))focused.focus({preventScroll:true});}
  }
  async function save(){
    clearTimeout(timer);capture();
    const seq=revision;
    const result=await request("save",draft);
    Object.assign(draft,result);
    dirty=seq!==revision;
    status.textContent=dirty?"尚有修改":"已保存到本机私稿 · "+new Date().toLocaleTimeString();
    await refresh();
  }
  function changed(){
    dirty=true;revision++;status.textContent="未保存";clearTimeout(timer);
    timer=setTimeout(()=>{if(dirty&&title.value.trim())run(save);},3000);
  }
  title.oninput=content.oninput=changed;
  for(const b of box.querySelectorAll("[data-lang]"))b.onclick=()=>{capture();lang=b.dataset.lang;display();};
  function close(){
    if(busy||dirty&&!confirm("尚有未保存的私稿内容，确定放弃？"))return;
    reset();showOrganization(false);binList.replaceChildren();clearSearch();box.close();
  }
  box.oncancel=e=>{e.preventDefault();close();};
  $("[data-private-close]").onclick=close;
  window.addEventListener("beforeunload",e=>{if(dirty){e.preventDefault();e.returnValue="";}});
  select.onchange=()=>run(async()=>{
    const id=select.value;
    select.value=draft.id||"";
    if(dirty)await save();
    reset(id?await request("read",{id}):{});
  });
  $("[data-private-new]").onclick=()=>run(async()=>{if(dirty)await save();reset();title.focus();});
  $("[data-private-save]").onclick=()=>run(save);
  box.onkeydown=e=>{
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="s"){
      e.preventDefault();run(save);
    }
  };
  $("details").ontoggle=async()=>{
    const list=$("[data-versions]");
    list.replaceChildren();
    if(!$("details").open)return;
    const id=draft.id;
    if(!id){list.textContent="保存并修改后会在这里显示历史记录。";return;}
    try{
      const {entries}=await request("versions",{id});
      if(id!==draft.id)return;
      if(!entries.length)list.textContent="暂无旧版本";
      for(const item of entries){
        const b=document.createElement("button");
        b.textContent=new Date(item.at*1000).toLocaleString();
        b.onclick=()=>run(async()=>{
          if(id!==draft.id)return;
          if(dirty)await save();
          const previous=await request("previous",{id,snapshot:item.id});
          reset(previous);dirty=true;status.textContent="旧版已打开，保存后生成独立私稿。";
        });
        list.append(b);
      }
    }catch(e){report(e);}
  };
  $("[data-copy-out]").onclick=()=>run(async()=>{
    if(state.dirty||state.saving)throw Error("先保存普通编辑器中的修改，再转出私稿。");
    if(dirty||!draft.id)await save();
    if(!confirm("将两种语言和引用图片复制到 OneDrive 中的网站仓库？私稿原件保留。普通草稿可被 Git 加入，尚不会推送。"))return;
    const result=await request("transfer",{id:draft.id,version:draft.version,confirm:true});
    reset();box.close();await loadPosts({silent:true});
    await openPost(result.slug,{force:true,skipConfirm:true});
  });
  async function download(p){
    const result=await request("epub",p);
    const file=new Blob([Uint8Array.from(atob(result.data),x=>x.charCodeAt(0))],{type:"application/epub+zip"});
    const a=document.createElement("a");
    a.href=URL.createObjectURL(file);
    a.download=((p.language==="en"?p.title_en:p.title)||"Edward").replace(/[\\/:*?"<>|]/g,"-")+".epub";
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    return "EPUB 已生成 · 公式保留 TeX 源码"+(result.missing?" · "+result.missing+" 张图片未嵌入":"");
  }
  $("[data-private-export]").onclick=()=>run(async()=>{
    capture();
    if(confirm("导出当前语言的 EPUB 到浏览器下载目录？此副本在私稿目录外。"))status.textContent=await download({...draft,language:lang?"en":"zh"});
  });
  document.querySelector("[data-export-book]").onclick=async function(){
    this.disabled=true;
    try{toast("电子书",await download(collectPayload()),"success");}
    catch(e){toast("无法导出",formatError(e),"error");}
    finally{this.disabled=false;}
  };
  async function open(){
    if(!box.open){reset();box.showModal();clearSearch();await refresh();}
  }
  document.querySelector("[data-private]").onclick=()=>open().catch(report);
  async function word(file){
    if(!file)return;
    await open();
    await run(async()=>{
      if(file.size>8388608)throw Error("DOCX 上限为 8 MB");
      if(dirty)await save();
      status.textContent="正在本机读取 Word…";
      const data=await new Promise((resolve,reject)=>{
        const r=new FileReader();r.onload=()=>resolve(r.result.split(",")[1]);r.onerror=reject;r.readAsDataURL(file);
      });
      const preview=await request("docx",{name:file.name,data});
      reset({...preview,title:lang?"":preview.title,title_en:lang?preview.title:"",content:lang?"":preview.content,content_en:lang?preview.content:""});
      dirty=true;
      status.textContent=["导入预览 · 尚未保存，请检查内容后保存私稿",...preview.warnings].join(" · ");
    });
  }
  $("[data-word]").onchange=function(){word(this.files[0]).catch(report);this.value="";};
  return {word};
}
