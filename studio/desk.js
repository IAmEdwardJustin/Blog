"use strict";
function initDesk({api,els,state,collectPayload,savePost,formatError,insertBlock,notifyEditorChanged,uploadImage,target,restore}) {
  const box=document.querySelector("#desk"), body=box.querySelector("section"), note=box.querySelector("output");
  const call=(op,args={})=>api("/api/manage/desk",{method:"POST",body:{op,slug:state.originalSlug,...args}});
  const auto=()=>{try{return localStorage.getItem("studio-auto")!=="off";}catch{return false;}};
  let epoch=0;
  function add(tag,text="",parent=body){
    const el=document.createElement(tag);
    el.textContent=text;parent.append(el);return el;
  }
  function btn(text,fn,parent){
    const el=add("button",text,parent);
    el.type="button";
    el.onclick=async()=>{
      el.disabled=true;
      try{await fn();}catch(e){note.textContent=formatError(e);}finally{el.disabled=false;}
    };
    return el;
  }
  function compare(left,right){
    const pair=add("div");pair.className="versions";
    const a=left.split("\n"),b=right.split("\n");
    for(const [label,lines,other] of [["当前",a,b],["预览",b,a]]){
      const col=add("div","",pair);add("strong",label,col);
      const pre=add("pre","",col);
      lines.forEach((line,i)=>add(line===other[i]?"span":"mark",line+"\n",pre));
    }
    const [x,y]=pair.querySelectorAll("pre");
    x.onscroll=()=>y.scrollTop=x.scrollTop;
    y.onscroll=()=>x.scrollTop=y.scrollTop;
  }
  async function history(){
    const el=btn(auto()?"自动保存 · 开":"自动保存 · 关",()=>{
      localStorage.setItem("studio-auto",auto()?"off":"on");el.textContent=auto()?"自动保存 · 开":"自动保存 · 关";
    });
    add("p","停笔 3 秒自动保存到本机。请手动保存改名或日期变更。每个网址标识保留最近 40 份编辑前的版本。");
    if(!state.originalSlug)return;
    const list=add("div"),preview=add("div");
    const {versions}=await call("history");
    if(!versions.length)return add("p","保存修改后会在这里显示历史。",list);
    const select=add("select","",list);
    for(const v of versions)select.add(new Option(new Date(Number(v.id)/1e6).toLocaleString()+" · "+Math.ceil(v.size/1024)+" KB",v.id));
    btn("对比版本",async()=>{
      const p=await call("read",{id:select.value});
      preview.replaceChildren();body.replaceChildren(...[el,body.children[1],list,preview]);
      const text=p=>[p.title,p.summary,p.content,p.title_en,p.summary_en,p.content_en,p.section,p.tags.join(", "),p.cover,p.pinned?"置顶":""].join("\n");
      compare(text(collectPayload()),text(p));
      btn("恢复为本地草稿",()=>{
        if(confirm("用该版本替换当前编辑内容？保留当前日期与网址，官网不变。")){restore(p);box.close();}
      });
    },list);
  }
  async function schedule(){
    const due=add("input");due.type="datetime-local";due.setAttribute("aria-label","北京时间");
    add("p","北京时间 · 仅限已保存草稿。后台运行时每 15 秒检查，错过后启动补发。更改稿件或新增图片后须重新排期。");
    btn("安排当前草稿",async()=>{
      if(!due.value || !state.current || state.dirty || !state.originalSlug || !collectPayload().draft)throw Error("请先保存为本机草稿，并选择发布时间。");
      const p=collectPayload();
      if(!await check(p) || !confirm("将于北京时间 "+due.value.replace("T"," ")+" 自动推送《"+(p.title||p.title_en)+"》至 main，公开双语正文和引用的新增图片？"))return;
      await call("schedule",{due:due.value,version:state.current.version,target:target()});open(1);
    });
    const list=add("div");
    const {queue}=await call("queue");
    for(const [slug,t] of Object.entries(queue).sort((a,b)=>a[1].due-b[1].due)){
      const row=add("article","",list);
      add("strong",t.title,row);
      add("p",new Date(t.due*1000).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"})+" · "+t.status,row);
      btn(t.status==="等待发布"?"取消排期":"清除记录",async()=>{
        if(confirm("移除这条排期记录？不会撤下已经发布的文章。")){await call("cancel",{slug,id:t.id});open(1);}
      },row);
    }
    if(!list.children.length)add("p","暂无排期",list);
  }
  async function gallery(){
    const q=add("input");q.placeholder="搜索文件名";
    const label=add("label"," 只看未引用");const unused=add("input","",label);unused.type="checkbox";
    add("p","按本机 Markdown 文件中的文件名统计，未计入主题插画、回收站和历史记录。裁剪会生成新图。");
    const tray=add("div");tray.className="tray";
    const chosen=[];
    function arrange(){
      tray.replaceChildren();
      if(!chosen.length)return;
      let source;
      chosen.forEach((name,i)=>{
        const b=btn("",()=>{chosen.splice(i,1);arrange();},tray);
        const thumb=add("img","",b);
        thumb.src="/static/images/"+encodeURIComponent(name);
        thumb.alt=name;thumb.draggable=false;
        b.title="拖动排序，点击移除";b.draggable=true;
        b.ondragstart=()=>source=i;
        b.ondragover=e=>e.preventDefault();
        b.ondrop=e=>{
          e.preventDefault();
          if(source===undefined)return;
          chosen.splice(i,0,chosen.splice(source,1)[0]);arrange();
        };
      });
      btn("按顺序插入 "+chosen.length+" 张",()=>{
        box.close();insertBlock(chosen.map(n=>"![](images/"+n+")").join("\n\n"));
      },tray);
      add("p","拖动缩略图排序，点击可移除。",tray);
    }
    const list=add("div");list.className="gallery";
    const {images}=await call("images");
    function render(){
      list.replaceChildren();
      for(const i of images.filter(i=>(!unused.checked||!i.uses)&&i.name.toLowerCase().includes(q.value.toLowerCase()))){
        const card=add("article","",list),img=add("img","",card);
        img.loading="lazy";img.src="/static/images/"+encodeURIComponent(i.name);img.alt=i.name;
        add("p",i.name+" · "+i.uses+" 篇 · "+Math.ceil(i.size/1024)+" KB",card);
        const path="images/"+i.name;
        btn("＋",()=>{if(!chosen.includes(i.name))chosen.push(i.name);arrange();},card).title="加入批量插图";
        const cover=path=>{els.coverInput.value=path;els.coverInput.dispatchEvent(new Event("input",{bubbles:true}));box.close();};
        btn("插图",()=>{box.close();insertBlock("![]("+path+")");},card);
        btn("封面",()=>cover(path),card);
        btn("裁剪",async()=>{
          img.loading="eager";await img.decode();
          body.replaceChildren();
          const canvas=add("canvas"),ctx=canvas.getContext("2d");
          const ratio=add("select");for(const [k,v] of [["16:9",16/9],["3:2",1.5],["1:1",1]])ratio.add(new Option(k,v));
          function slider(text,min,max,value){
            const l=add("label",text),r=add("input","",l);Object.assign(r,{type:"range",min,max,value,oninput:draw});return r;
          }
          const zoom=slider("缩放",100,300,100),x=slider("水平",0,100,50),y=slider("垂直",0,100,50);
          function draw(){
            const w=img.naturalWidth,h=img.naturalHeight,a=Number(ratio.value),sw=Math.min(w,h*a)*100/zoom.value,sh=sw/a;
            canvas.width=Math.min(1800,sw);canvas.height=canvas.width/a;
            ctx.drawImage(img,(w-sw)*x.value/100,(h-sh)*y.value/100,sw,sh,0,0,canvas.width,canvas.height);
          }
          ratio.onchange=draw;draw();
          btn("另存并用作封面",async()=>{
            const blob=await new Promise(r=>canvas.toBlob(r,"image/webp",.92));
            const result=await uploadImage(new File([blob],"cover.webp",{type:blob.type}));
            if(result)cover(result.path);else note.textContent="上传失败，请检查图片大小。";
          });
        },card);
      }
    }
    q.oninput=unused.onchange=render;render();
  }
  function format(){
    add("p","预览当前语言的中英文间距与标点。跳过代码、公式、链接、表格及含 Markdown 标记的行。");
    const before=els.editor.value;
    let fence="",math=false;
    const after=before.split("\n").map(line=>{
      const token=line.trimStart().match(/^(\x60{3,}|~{3,})/)?.[1];
      if(token){if(!fence)fence=token;else if(token.startsWith(fence))fence="";return line;}
      if(fence)return line;
      if((line.match(/\$\$|\\\[|\\\]/g)||[]).length%2){math=!math;return line;}
      if(math||/[$\\|\x60<>\[\]*_#]|^ {4}|https?:/.test(line))return line;
      return line.replace(/([\p{Script=Han}])([A-Za-z0-9])/gu,"$1 $2").replace(/([A-Za-z0-9])([\p{Script=Han}])/gu,"$1 $2")
        .replace(/([\p{Script=Han}])[,;:](?=[\p{Script=Han}])/gu,m=>m[0]+({",":"，",";":"；",":":"："})[m[1]]);
    }).join("\n");
    if(before===after)return add("p","没有发现需要调整的地方。");
    compare(before,after);
    btn("应用排版",()=>{box.close();els.editor.value=after;notifyEditorChanged();});
  }
  async function inspect(p){
    const warnings=[];
    if(!p.title&&!p.title_en)warnings.push("缺少标题");
    if(!p.cover)warnings.push("未设置自选封面");
    for(const [label,text,summary,lang] of [["中文",p.content,p.summary,"zh"],["英文",p.content_en,p.summary_en,"en"]]){
      if(!text.trim())continue;
      if(!summary)warnings.push(label+"将自动生成摘要");
      const {html}=await api("/api/preview",{method:"POST",body:{...p,language:lang}});
      const doc=new DOMParser().parseFromString(html,"text/html");
      for(const f of doc.querySelectorAll(".prose .formula")){
        try{await window.renderJournalFormula(f.textContent,f.classList.contains("formula-block"));}
        catch{warnings.push(label+"公式错误 "+f.textContent.slice(0,55));}
      }
      for(const a of doc.querySelectorAll(".prose a[href]")){
        const url=a.getAttribute("href");
        if(!url||url==="#"||url.startsWith("#")&&!doc.getElementById(decodeURIComponent(url.slice(1))))warnings.push("无效锚点 "+url);
        const slug=url.match(/(?:^|\/)posts\/([^/?#]+)/)?.[1]?.replace(/\.html$/,"");
        if(!a.host || a.host===location.host)if(slug&&!state.posts.some(x=>x.slug===slug&&!x.draft))warnings.push("请核对文章链接 "+url);
      }
      for(const img of doc.querySelectorAll(".prose img")){
        const url=img.getAttribute("src");
        if(url?.startsWith("/static/")&&!(await fetch(url,{method:"GET"})).ok)warnings.push("缺少插图 "+url);
      }
    }
    if(!p.content.trim()&&!p.content_en.trim())warnings.push("正文为空");
    if(p.cover?.startsWith("images/")&&!(await fetch("/static/"+p.cover)).ok)warnings.push("缺少封面文件");
    return [...new Set(warnings)];
  }
  async function check(p){
    try{
      const issues=await inspect(p);
      return !issues.length||confirm(issues.join("\n")+"\n仍要继续吗？");
    }catch(e){alert("检查未完成 "+formatError(e));return false;}
  }
  function works(){
    add("p","选择相应栏目后插入作品。附件在发布时随文章提交。单个文件最多 10 MB，请仅上传可公开的作品。");
    function insert(text){box.close();els.editor.setSelectionRange(els.editor.selectionEnd,els.editor.selectionEnd);insertBlock("\n"+text+"\n");}
    const picker=add("input");picker.type="file";picker.accept=".mp3,.pdf,.mid,.musicxml";
    btn("插入音乐或乐谱",async()=>{
      const file=picker.files[0];
      if(!file||file.size>10485760)throw Error("请选择 10 MB 以内的附件");
      const data=await new Promise((resolve,reject)=>{
        const r=new FileReader();r.onerror=reject;r.onload=()=>resolve(r.result.split(",")[1]);r.readAsDataURL(file);
      });
      const {name}=await api("/api/manage/console",{method:"POST",body:{op:"upload",filename:file.name,data}});
      insert("[work:"+name+"]");
    });
    add("p","摄影相册可从图片库批量插入。下方导入会重编码为 JPEG 去除原始 EXIF 信息，最多保留长边 3200 像素。");
    const photos=add("input");photos.type="file";photos.accept="image/jpeg,image/png,image/webp";photos.multiple=true;
    btn("插入脱敏相册",async()=>{
      const lines=[];
      for(const file of photos.files){
        const img=await createImageBitmap(file),canvas=document.createElement("canvas");
        const scale=Math.min(1,3200/Math.max(img.width,img.height));
        canvas.width=img.width*scale;canvas.height=img.height*scale;
        const ctx=canvas.getContext("2d");ctx.fillStyle="white";ctx.fillRect(0,0,canvas.width,canvas.height);
        ctx.drawImage(img,0,0,canvas.width,canvas.height);img.close();
        const blob=await new Promise(r=>canvas.toBlob(r,"image/jpeg",.93));
        const result=await uploadImage(new File([blob],"photo.jpg",{type:"image/jpeg"}));
        if(!result)throw Error("图片上传失败，请检查大小");
        lines.push("![]("+result.path+")");
      }
      if(lines.length)insert(lines.join("\n\n"));
    });
    add("p","数学工具 · 定义、定理、证明和折叠题解");
    for(const t of ["定义","定理","引理","推论","证明"])btn(t,()=>insert("**"+t+"**　"));
    btn("折叠解答",()=>insert("[solution]\n\n**证明**　\n\n[/solution]"));
  }
  const tabs=["历史版本","定时发布","图片库","智能排版","发布检查","作品"];
  const views=[history,schedule,gallery,format,async()=>{
    const result=add("article","正在检查…");
    const warnings=await inspect(collectPayload());
    result.textContent=warnings.join("\n")||"未发现问题";
    add("p","核对两种语言的本地图片、文章链接、锚点及可识别的公式。外部链接请手动确认。");
  },works];
  const buttons=tabs.map((t,i)=>btn(t,()=>open(i),box.querySelector("nav")));
  async function open(i){
    const id=++epoch;
    buttons.forEach((b,j)=>b.setAttribute("aria-pressed",String(i===j)));
    body.replaceChildren();note.textContent="";
    if(!box.open)box.showModal();
    try{await views[i]();}catch(e){if(epoch===id)note.textContent=formatError(e);}
  }
  box.querySelector("header button").onclick=()=>box.close();
  document.querySelector("[data-desk]").onclick=()=>open(0);
  document.querySelector("[data-plan]").onclick=()=>open(1);
  return {check,auto};
}
