"use strict";
function initBooks({api,formatError,collectPayload,loadPosts,openPost,state,toast}){
  const request=(op,data={})=>api("/api/manage/books",{method:"POST",body:{...data,op}});
  const box=document.querySelector("#manuscripts");
  const $=s=>box.querySelector(s);
  const title=$("[data-book-title]"),content=$("textarea"),status=$("output"),select=$("select");
  let draft={},lang="",dirty=false,timer,busy=false,revision=0;
  const report=e=>status.textContent=formatError(e);
  const capture=()=>{draft["title"+lang]=title.value;draft["content"+lang]=content.value;};
  function display(){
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
    const result=await request("list");
    select.replaceChildren(new Option("＋ 新建私稿",""));
    for(const item of result.items)select.add(new Option(item.title||"English · "+item.id.slice(0,6),item.id));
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
    reset();box.close();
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
    if(!box.open){reset();box.showModal();await refresh();}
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
