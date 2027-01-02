"use strict";
function setupPaper({api,formatError,collectPayload,insertBlock,els,state,toast}){
  const create=(tag,parent,text)=>{
    const el=document.createElement(tag);
    if(text!==undefined)el.textContent=text;
    parent.append(el);return el;
  };
  function modal(name){
    const d=create("dialog",document.body);d.className="math-kit";d.setAttribute("aria-label",name);
    const h=create("header",d);
    create("strong",h,name);btn(h,"关闭 ×",()=>d.close());
    return d;
  }
  function btn(parent,title,fn){
    const b=create("button",parent,title);b.type="button";b.onclick=fn;return b;
  }
  const graph=modal("函数绘图"),examples=create("nav",graph);
  const source=create("textarea",graph);
  source.setAttribute("aria-label","函数表达式与坐标范围");source.maxLength=900;source.rows=5;
  const hint=create("p",graph,"每行一条，最多四条。支持 x、a、pi、e、^、sin、cos、tan、ln、log10、exp、sqrt、abs 等。range: 左 右 下 上。");
  const stage=create("section",graph),bar=create("footer",graph);
  let plot;
  const insert=btn(bar,"插入正文",()=>{
    if(!plot)return;
    const text=plot.serialize();
    graph.close();insertBlock("\n~~~plot\n"+text+"\n~~~\n");
  });
  function draw(){
    try{
      plot=JournalPlot.mount(stage,source.value);
      insert.disabled=false;hint.removeAttribute("data-error");
    }catch(e){
      plot=null;insert.disabled=true;
      stage.textContent="无法绘制，请检查函数、括号和坐标范围。错误位置或参数："+e.message;
    }
  }
  const samples=[
    ["三角函数","range: -6 6 -3.5 3.5\na: 1\na*sin(x)\ncos(x)"],
    ["二次函数","range: -5 5 -4 8\nx^2-a\n2*x+1"],
    ["反比例","range: -5 5 -5 5\na/x"],
    ["指数与对数","range: -4 7 -4 7\nexp(x)\nln(x)\nx"],
    ["圆","range: -5 5 -3 3\na: 2\nsqrt(a^2-x^2)\n-sqrt(a^2-x^2)"]
  ];
  for(const [label,code] of samples)btn(examples,label,()=>{source.value=code;draw();});
  source.oninput=draw;source.value=samples[0][1];
  document.querySelector("[data-graph]").onclick=()=>{
    if(!state.current)return;
    const selected=els.editor.value.slice(els.editor.selectionStart,els.editor.selectionEnd).trim();
    if(/^~~~plot\s[\s\S]*~~~$/.test(selected)||/^(```)plot\s[\s\S]*\1$/.test(selected))source.value=selected.replace(/^(?:~~~|```)plot\s*/,"").replace(/(?:~~~|```)$/,"");
    else els.editor.selectionStart=els.editor.selectionEnd;
    graph.showModal();draw();
  };
  const d=modal("数学试卷"),tools=create("nav",d);
  const exercise=btn(tools,"插入题目与解答",()=>{
    els.editor.selectionStart=els.editor.selectionEnd;
    d.close();
    const en=collectPayload().language==="en";
    const number=1+(els.editor.value.slice(0,els.editor.selectionStart).match(/^## (?:Problem \d+|第\s*\d+\s*题)/gm)||[]).length;
    insertBlock(en?"\n## Problem "+number+"\n\nQuestion\n\n[solution]\n\n**Proof**\n\n[/solution]\n":
      "\n## 第 "+number+" 题（10 分）\n\n题目\n\n[solution]\n\n**证明**　\n\n[/solution]\n");
  });
  btn(tools,"将选区标为解答",()=>{
    const text=els.editor.value.slice(els.editor.selectionStart,els.editor.selectionEnd);
    if(!text.trim()){message.textContent="请先在编辑器选中解答文字。";return;}
    d.close();insertBlock("\n[solution]\n\n"+text+"\n\n[/solution]\n");
  });
  const mode=create("select",tools);mode.setAttribute("aria-label","试卷类型");
  mode.add(new Option("试题卷 · 去除解答","questions"));mode.add(new Option("解析卷 · 展开解答","solutions"));
  const space=create("select",tools);space.setAttribute("aria-label","答题空间");
  for(const n of [0,3,6,10])space.add(new Option(n?"留白 "+n+" cm":"不留白",n));
  const form=create("nav",d);
  function field(label){
    const input=create("input",form);input.placeholder=label;input.setAttribute("aria-label",label);input.maxLength=140;return input;
  }
  const title=field("试卷标题"),time=field("考试时间"),score=field("满分");
  const message=create("output",d);message.setAttribute("aria-live","polite");
  const panel=create("div",d);panel.className="paper-preview";
  const footer=create("footer",d);
  const print=btn(footer,"打印 / 保存为 PDF",()=>{
    const frame=create("iframe",document.body);frame.className="paper-frame";
    frame.onload=async()=>{
      const doc=frame.contentDocument;
      await Promise.all([...doc.images].map(img=>img.decode().catch(()=>{})));
      await doc.fonts.ready;
      frame.contentWindow.onafterprint=()=>setTimeout(()=>frame.remove(),500);
      frame.contentWindow.focus();frame.contentWindow.print();
    };
    frame.srcdoc=output;
  });
  const download=btn(footer,"下载离线试卷",()=>{
    const link=document.createElement("a");
    link.href=URL.createObjectURL(new Blob([output],{type:"text/html;charset=utf-8"}));
    link.download=filename+".html";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
  });
  const style='@page{size:A4;margin:18mm}body{margin:0 auto;max-width:174mm;font:12pt/1.8 Georgia,"Songti SC",SimSun,serif;color:#191919;padding:10mm}h1,header{text-align:center}h1{font-size:20pt;margin:0}header{border-bottom:2px solid;padding-bottom:12px;margin-bottom:20px}h2,h3,h4{break-after:avoid;font-size:14pt;margin-top:1.6em}img,svg{max-width:100%;height:auto}img{max-height:190mm;object-fit:contain}figure,.formula-block{display:block;text-align:center;break-inside:avoid;margin:10px auto}figure img{width:125mm}table{border-collapse:collapse}td,th{border:1px solid;padding:4px 10px}pre{white-space:pre-wrap}section{border-left:2px solid #888;padding-left:14px}p{orphans:3;widows:3}div.answer-space{border-bottom:1px dotted #bbb;break-inside:avoid}@media print{body{padding:0}}';
  let sequence=0,output="",filename="",timer;
  function invalidate(){
    output="";print.disabled=download.disabled=true;sequence++;clearTimeout(timer);
  }
  async function render(){
    invalidate();
    const id=sequence,p=collectPayload(),en=p.language==="en",solutions=mode.value==="solutions";
    space.disabled=solutions;
    const text=en?p.content_en:p.content;
    const label=solutions?(en?"Solutions":"解析卷"):(en?"Questions":"试题卷");
    panel.replaceChildren();message.textContent="正在生成…";
    try{
      const result=await api("/api/manage/exam",{method:"POST",body:{text,solutions,language:p.language}});
      if(id!==sequence)return;
      const paper=document.createElement("article");paper.className="printed";
      const head=create("header",paper);
      create("h1",head,title.value||"Mathematics");
      create("div",head,[label,time.value,score.value].filter(Boolean).join("　·　"));
      if(!solutions)create("p",head,en?"Name __________　Class __________　Score ______":"姓名 __________　班级 __________　得分 ______");
      const raw=document.createElement("template");raw.innerHTML=result.html;
      const safe=new Set("p h1 h2 h3 h4 h5 h6 ol ul li table tr th td tbody thead em strong i b span div br sub sup blockquote hr pre code".split(" "));
      async function copy(node,parent){
        if(node.nodeType===3){parent.append(document.createTextNode(node.data));return;}
        if(node.nodeType!==1)return;
        const tag=node.localName;
        if(node.matches("script,style,iframe,object,embed,svg,math,summary,form,button,video,audio"))return;
        if(node.matches(".formula")){
          const math=await window.renderJournalFormula(node.textContent,node.classList.contains("formula-block"));
          const svg=math.querySelector("svg");
          if(!svg)throw Error("公式排版失败");
          for(const child of svg.querySelectorAll("script,foreignObject"))child.remove();
          for(const el of [svg,...svg.querySelectorAll("*")]){
            for(const attr of [...el.attributes])if(/^on/i.test(attr.name)||(attr.localName==="href"&&!attr.value.startsWith("#")))el.removeAttributeNode(attr);
          }
          const box=create("span",parent);box.className=node.classList.contains("formula-block")?"formula-block":"formula";box.append(svg);
          return;
        }
        if(node.matches("pre")&&node.querySelector("code.language-plot")){
          const rawPlot=node.querySelector("code").textContent;
          const chart=JournalPlot.mount(document.createElement("div"),rawPlot);
          const fig=create("figure",parent);
          create("img",fig).src=chart.canvas.toDataURL();
          create("figcaption",fig,JournalPlot.read(rawPlot).lines.map(l=>l.row).join("　")+"　a = "+JournalPlot.read(rawPlot).a);
          return;
        }
        if(tag==="img"){
          const url=new URL(node.getAttribute("src")||"",location.href);
          if(url.origin!==location.origin||!url.pathname.startsWith("/static/images/"))throw Error("试卷只嵌入本机图片，请先导入外链图片");
          const r=await fetch(url,{redirect:"error"});
          if(!r.ok)throw Error("缺少试卷图片");
          const blob=await r.blob();
          if(!/^image\/(png|jpeg|gif|webp|avif)$/.test(blob.type))throw Error("不支持的图片类型");
          create("img",parent).src=await new Promise((ok,fail)=>{const reader=new FileReader();reader.onload=()=>ok(reader.result);reader.onerror=fail;reader.readAsDataURL(blob);});
          return;
        }
        if(node.matches(".answer-space")){
          if(!solutions&&+space.value)create("div",parent).className="answer-space";return;
        }
        let dest=parent;
        if(node.matches("details.solution")){
          if(!solutions)return;
          dest=create("section",parent);create("strong",dest,en?"Solution":"解答");
        }else if(safe.has(tag))dest=create(tag,parent);
        for(const child of node.childNodes)await copy(child,dest);
      }
      for(const child of raw.content.childNodes)await copy(child,paper);
      if(id!==sequence||!d.open)return;
      const css=style+"div.answer-space{height:"+Number(space.value)+"cm}";
      const page=document.implementation.createHTMLDocument((title.value||"Math")+" · "+label);
      page.documentElement.lang=en?"en":"zh-CN";
      page.head.insertAdjacentHTML("afterbegin",'<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'">');
      create("style",page.head,css);
      page.body.append(paper.cloneNode(true));
      output="<!doctype html>"+page.documentElement.outerHTML;
      filename=(title.value||"Math").replace(/[\\/:*?"<>|]/g,"-")+"-"+label;
      const preview=create("iframe",panel);preview.title="试卷排版预览";preview.setAttribute("sandbox","");preview.srcdoc=output;
      message.textContent=label+" · "+result.count+" 组解答 · 仅识别成对独立行 [solution] 和 [/solution]，请检查未标记答案。";
      print.disabled=download.disabled=false;
    }catch(e){if(id===sequence)message.textContent=formatError(e);}
  }
  for(const input of [mode,space,title,time,score])input.oninput=()=>{invalidate();timer=setTimeout(render,250);};
  d.onclose=invalidate;
  document.querySelector("[data-paper]").onclick=()=>{
    if(!state.current)return;
    const p=collectPayload();
    mode.value="questions";title.value=p.language==="en"?p.title_en:p.title;
    time.value=score.value="";d.showModal();render();
  };
}
