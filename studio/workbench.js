"use strict";
function setupWorkbench({api,state,formatError,toast,collectPayload,savePost,apply}){
  const box=document.createElement("dialog");
  box.id="parallel";box.setAttribute("aria-label","双语工作台");
  document.body.append(box);
  box.innerHTML='<header><strong></strong><button>关闭 ×</button></header>'+
    '<nav><select aria-label="查找范围"><option value="zh">中文正文</option><option value="en">英文正文</option><option value="both">两种正文</option></select>'+
    '<input placeholder="查找" data-find><input placeholder="替换为" data-replace>'+
    '<label><input type="checkbox" data-regex> 正则</label><label><input type="checkbox" data-case> 区分大小写</label>'+
    '<button data-next>下一处</button><button data-all>预览替换</button></nav>'+
    '<main></main><pre hidden></pre><output aria-live="polite"></output>'+
    '<footer><label><input type="checkbox" checked data-link> 联动滚动</label><button data-undo>撤销替换</button><button data-apply>应用到编辑器</button></footer>';
  const $=s=>box.querySelector(s),main=$("main"),note=$("output"),preview=$("pre"),fields={};
  let source,undo,dirty=false,sequence=0,last="";
  for(const lang of ["zh","en"]){
    const pane=document.createElement("section");
    pane.innerHTML='<div><b></b><small></small></div><input placeholder="标题 / Title" maxlength="160">'+
      '<input placeholder="摘要 / Summary" maxlength="320"><textarea spellcheck="false"></textarea>';
    pane.querySelector("b").textContent=lang==="zh"?"中文":"English";
    main.append(pane);
    const [title,summary,content]=pane.querySelectorAll("input,textarea");
    content.lang=lang;content.setAttribute("aria-label",lang+" 正文");
    const count=()=>pane.querySelector("small").textContent=(content.value.match(/[\p{Script=Han}]|[a-zA-Z0-9]+/gu)||[]).length+" 字 / words";
    fields[lang]={title,summary,content,count};
    pane.oninput=()=>{dirty=true;count();last="";sequence++;note.textContent="尚未应用，关闭前请保存";};
    content.onscroll=()=>{
      if(!$("[data-link]").checked||document.activeElement!==content)return;
      const peer=fields[lang==="zh"?"en":"zh"].content;
      peer.scrollTop=(peer.scrollHeight-peer.clientHeight)*content.scrollTop/Math.max(1,content.scrollHeight-content.clientHeight);
    };
  }
  const snapshot=()=>Object.fromEntries(["zh","en"].map(k=>{
    const {title,summary,content}=fields[k];
    return [k,{title:title.value,summary:summary.value,content:content.value}];
  }));
  function load(pair){
    for(const k of ["zh","en"]){
      for(const name of ["title","summary","content"])fields[k][name].value=pair[k][name];
      fields[k].count();
    }
  }
  function close(){
    if(dirty&&!confirm("放弃尚未应用的对照编辑？"))return;
    dirty=false;sequence++;box.close();
  }
  box.oncancel=e=>{e.preventDefault();close();};
  $("header button").onclick=close;
  window.addEventListener("beforeunload",e=>{if(dirty){e.preventDefault();e.returnValue="";}});
  function show(diff){
    dirty=false;undo=null;sequence++;last="";
    $("strong").textContent=diff?"发布版本对比":"双语工作台";
    $("nav").hidden=main.hidden=$("footer").hidden=diff;
    preview.hidden=!diff;preview.replaceChildren();note.textContent="";
    box.showModal();
  }
  document.querySelector("[data-parallel]").onclick=()=>{
    if(!state.current||state.saving)return;
    show(false);source=state.current;
    const p=collectPayload();
    load({zh:{title:p.title,summary:p.summary,content:p.content},en:{title:p.title_en,summary:p.summary_en,content:p.content_en}});
    $("select").value=p.language||"zh";
    note.textContent="应用前不写入磁盘。应用后沿用普通编辑器的自动保存设置。";
  };
  function commit(){
    if(state.current!==source||state.saving){note.textContent="编辑器状态已变化，请先复制保留修改。";return false;}
    if(dirty)apply(snapshot());
    dirty=false;close();return true;
  }
  $("[data-apply]").onclick=commit;
  box.onkeydown=e=>{
    if(!main.hidden&&(e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="s"){
      e.preventDefault();if(commit())savePost();
    }
  };
  function search(replace){
    const find=$("[data-find]").value,scope=$("select").value,sub=$("[data-replace]").value;
    if(!find){note.textContent="请输入查找内容";return;}
    const pair=snapshot(),id=++sequence;
    const worker=new Worker("/studio/find.js");
    const timer=setTimeout(()=>{worker.terminate();if(sequence===id)note.textContent="查找超时，请简化表达式";},1800);
    worker.onmessage=({data})=>{
      clearTimeout(timer);worker.terminate();
      if(id!==sequence)return;
      if(data.error||!data.hits.length){note.textContent=data.error||"未找到匹配";return;}
      if(replace){
        if(!confirm("替换 "+data.hits.length+" 处为「"+sub.slice(0,60)+"」？按字面替换，以下预览前 8 处。\n"+data.lines.join("\n")))return;
        undo=pair;load(data.pair);dirty=true;last="";
        note.textContent="已替换 "+data.hits.length+" 处，应用前可撤销。";
      }else{
        const i=(data.hits.findIndex(h=>h.join(":")===last)+1)%data.hits.length;
        const [k,start,n]=data.hits[i],input=fields[k].content;
        last=data.hits[i].join(":");input.focus();input.setSelectionRange(start,start+n);
        const line=input.value.slice(0,start).split("\n").length;
        note.textContent=(i+1)+" / "+data.hits.length+" · 第 "+line+" 行";
      }
    };
    worker.postMessage({pair,keys:scope==="both"?["zh","en"]:[scope],regex:$("[data-regex]").checked,
        flags:$("[data-case]").checked?"gmu":"gimu",find,sub,replace});
  }
  $("[data-next]").onclick=()=>search(false);
  $("[data-all]").onclick=()=>search(true);
  $("nav").oninput=()=>{last="";sequence++;};
  $("[data-undo]").onclick=()=>{if(undo&&confirm("恢复到上一次替换前？后续编辑也会还原。")){load(undo);undo=null;dirty=true;sequence++;note.textContent="已还原";}};
  document.querySelector("[data-diff]").onclick=async()=>{
    if(state.dirty||state.isNew||state.saving){toast("请先保存","对比使用已保存的本机文件。","info");return;}
    show(true);const id=sequence;
    note.textContent="正在核对官网版本…";
    try{
      const data=await api("/api/manage/compare",{method:"POST",body:{slug:state.originalSlug}});
      if(id!==sequence)return;
      note.textContent=(data.live?"已核对官网部署 ":"仅对比本机提交，官网版本未核实 ")+data.revision.slice(0,8)+(data.truncated?" · 仅前 800 行":"");
      if(!data.exists)preview.textContent="基准版本没有同路径文章。\n";
      if(!data.lines.length)preview.textContent="当前稿件与基准一致。";
      for(const line of data.lines){
        const row=document.createElement("span");
        row.textContent=line+"\n";row.className=line.startsWith("+")?"plus":line.startsWith("-")?"minus":"";
        preview.append(row);
      }
    }catch(e){note.textContent=formatError(e);}
  };
}
