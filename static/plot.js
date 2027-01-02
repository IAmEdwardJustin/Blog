/* Local expression parser. Only numbers, named unary functions and arithmetic. */
(function(){
  "use strict";
  const functions=new Map(["sin","cos","tan","asin","acos","atan","abs","sqrt","exp","floor","ceil","round","sign","log10","log","sinh","cosh","tanh"].map(k=>[k,Math[k]]));
  functions.set("ln",Math.log);
  const operators={"+":(p,q)=>p+q,"-":(p,q)=>p-q,"*":(p,q)=>p*q,"/":(p,q)=>p/q,"^":(p,q)=>p**q};
  const priority=new Map([["+",1],["-",1],["*",2],["/",2],["^",4]]);
  function compile(source){
    const s=source.toLowerCase().replace(/^\s*y\s*=/,"").replaceAll("π","pi").replaceAll("×","*").replaceAll("−","-");
    if(!s.trim()||s.length>180)throw Error("1");
    const tokens=s.match(/\d+\.?\d*(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?|[a-z]+\d*|[^\s]/g);
    let pos=0;
    function fail(){throw Error(String(pos+1));}
    function parse(min){
      const t=tokens[pos++];
      let left;
      if(t==="("){
        left=parse(0);if(tokens[pos++]!==")")fail();
      }else if(t==="-"||t==="+"){
        const operand=parse(3);left=t==="-"?(x,a)=>-operand(x,a):operand;
      }else if(functions.has(t)){
        if(tokens[pos++]!=="(")fail();
        const f=functions.get(t),arg=parse(0);
        if(tokens[pos++]!==")")fail();
        left=(x,a)=>f(arg(x,a));
      }else if(t==="x")left=x=>x;
      else if(t==="a")left=(x,a)=>a;
      else{
        const n=t==="pi"?Math.PI:t==="e"?Math.E:Number(t);
        if(!Number.isFinite(n))fail();
        left=()=>n;
      }
      while(pos<tokens.length){
        const next=tokens[pos],implicit=next==="("||functions.has(next)||["x","a","pi","e"].includes(next);
        const op=implicit?"*":next,p=priority.get(op);
        if(!p||p<min)break;
        if(!implicit)pos++;
        const l=left,r=parse(op==="^"?p:p+1),calc=operators[op];
        left=(x,a)=>calc(l(x,a),r(x,a));
      }
      return left;
    }
    const out=parse(0);if(pos!==tokens.length)fail();return out;
  }
  function read(text){
    const rows=text.trim().split(/\r?\n/).map(t=>t.trim()).filter(Boolean);
    const config={range:[-6,6,-4,4],a:1,lines:[]};
    for(const row of rows){
      if(row.startsWith("range:")){
        const ns=row.slice(6).trim().split(/[,\s]+/).map(Number);
        if(ns.length!==4||ns.some(n=>!Number.isFinite(n)||Math.abs(n)>1e5)||ns[1]-ns[0]<.001||ns[3]-ns[2]<.001)throw Error("range");
        config.range=ns;
      }else if(row.startsWith("a:")){
        if(!row.slice(2).trim())throw Error("a");
        config.a=Number(row.slice(2));
        if(!Number.isFinite(config.a)||Math.abs(config.a)>10)throw Error("a");
      }else{
        if(config.lines.length===4)throw Error("4");
        config.lines.push({row,f:compile(row)});
      }
    }
    if(!config.lines.length)throw Error("y");
    return config;
  }
  function mount(container,text,editable=false){
    const en=document.documentElement.lang==="en";
    const tr=(zh,eng)=>en?eng:zh;
    const cfg=read(text);
    let [xmin,xmax,ymin,ymax]=cfg.range,a=cfg.a,trace=null;
    const fig=document.createElement("div");fig.className="function-plot";
    const add=(tag,parent=fig,value="")=>{
      const el=document.createElement(tag);el.textContent=value;parent.append(el);return el;
    };
    function button(parent,label,action){
      const el=add("button",parent,label);el.type="button";el.onclick=action;return el;
    }
    const top=add("div");top.className="plot-controls";
    add("strong",top,tr("函数图像","Function plot"));
    const canvas=add("canvas");canvas.width=1440;canvas.height=840;canvas.tabIndex=0;
    canvas.setAttribute("aria-label",tr("拖动平移，方向键移动光标，加减键缩放","Drag to pan. Arrow keys trace, plus and minus zoom."));
    const ctx=canvas.getContext("2d"),w=720,h=420;
    ctx.scale(2,2);
    const legend=add("div");legend.className="plot-key";
    const colors=["#b14129","#166458","#4353ad","#8c437c"];
    cfg.lines.forEach(({row},i)=>{const el=add("span",legend,row);el.style.color=colors[i];});
    const slider=add("label",fig,"a = ");
    const amount=add("output",slider,String(a)),range=add("input",slider);
    range.type="range";range.min="-10";range.max="10";range.step=".05";range.value=a;
    range.setAttribute("aria-label",tr("参数 a","Parameter a"));
    slider.hidden=!cfg.lines.some(l=>/(^|[^a-z])a(?![a-z])/i.test(l.row));
    const value=add("output");value.className="plot-value";
    const hint=tr("拖动平移 · 单击取值 · 角度用弧度","Drag to pan · Tap to trace · Radians");
    const fmt=n=>Number.isFinite(n)?String(+n.toPrecision(6)):"—";
    const X=x=>(x-xmin)*w/(xmax-xmin),Y=y=>(ymax-y)*h/(ymax-ymin);
    const clamp=(n,lo,hi)=>Math.max(lo,Math.min(hi,n));
    function line(x1,y1,x2,y2,color,width){
      ctx.strokeStyle=color;ctx.lineWidth=width;ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();
    }
    function ticks(lo,hi,draw){
      const raw=(hi-lo)/9,scale=10**Math.floor(Math.log10(raw)),step=[1,2,5,10].find(n=>n*scale>=raw)*scale;
      for(let k=Math.ceil(lo/step),i=0;i<16&&k*step<=hi;i++,k++)draw(k*step);
    }
    function draw(){
      ctx.fillStyle="#fcfaf4";ctx.fillRect(0,0,w,h);ctx.font=window.innerWidth<550?"24px monospace":"16px monospace";
      ctx.fillStyle="#596257";ctx.textAlign="center";
      ticks(xmin,xmax,x=>{
        const u=X(x);line(u,0,u,h,"#dedfd6",1);
        if(u>20&&u<w-20)ctx.fillText(fmt(x),u,clamp(Y(0)+26,26,h-8));
      });
      ctx.textAlign="left";
      ticks(ymin,ymax,y=>{
        const v=Y(y);line(0,v,w,v,"#dedfd6",1);
        if(y&&v>12&&v<h-5)ctx.fillText(fmt(y),clamp(X(0)+6,5,w-75),v-3);
      });
      line(X(0),0,X(0),h,"#647468",1.25);line(0,Y(0),w,Y(0),"#647468",1.25);
      const values=[];
      cfg.lines.forEach(({f},i)=>{
        ctx.beginPath();ctx.lineWidth=2.3;ctx.strokeStyle=colors[i];
        let prev=NaN;
        for(let u=0;u<=w*2;u++){
          const x=xmin+u*(xmax-xmin)/(2*w),v=Y(f(x,a));
          if(Number.isFinite(v)&&Math.abs(v)<h*4){
            if(Number.isFinite(prev)&&Math.abs(v-prev)<h*.7)ctx.lineTo(u/2,v);
            else ctx.moveTo(u/2,v);
            prev=v;
          }else prev=NaN;
        }
        ctx.stroke();
        if(trace!==null){
          const y=f(trace,a);values.push("y"+(i+1)+" = "+fmt(y));
          if(Number.isFinite(y)&&y>=ymin&&y<=ymax){
            ctx.fillStyle=colors[i];ctx.beginPath();ctx.arc(X(trace),Y(y),5,0,2*Math.PI);ctx.fill();
          }
        }
      });
      if(trace!==null)line(X(trace),0,X(trace),h,"#29332966",1);
      value.textContent=trace===null?hint:"x = "+fmt(trace)+"   "+values.join("   ");
      amount.textContent=fmt(a);
    }
    function zoom(k){
      const x=(xmax+xmin)/2,y=(ymin+ymax)/2,dx=(xmax-xmin)*k/2,dy=(ymax-ymin)*k/2;
      if(Math.min(dx,dy)<.0005||Math.max(Math.abs(x)+dx,Math.abs(y)+dy)>1e5)return;
      xmin=x-dx;xmax=x+dx;ymin=y-dy;ymax=y+dy;trace=null;draw();
    }
    button(top,"−",()=>zoom(1.4));button(top,"+",()=>zoom(1/1.4));
    button(top,tr("复位","Reset"),()=>{[xmin,xmax,ymin,ymax]=cfg.range;a=cfg.a;range.value=a;trace=null;draw();});
    button(top,"PNG",()=>{
      const link=document.createElement("a");link.download="function.png";link.href=canvas.toDataURL();link.click();
    });
    range.oninput=()=>{a=Number(range.value);draw();};
    let drag=null;
    canvas.onpointerdown=e=>{drag=[e.clientX,e.clientY,xmin,xmax,ymin,ymax];canvas.setPointerCapture(e.pointerId);};
    canvas.onpointermove=e=>{
      if(!drag)return;
      const [x,y,l,r,b,t]=drag,dx=(e.clientX-x)*(r-l)/canvas.clientWidth,dy=(e.clientY-y)*(t-b)/canvas.clientHeight;
      if(Math.max(Math.abs(l-dx),Math.abs(r-dx),Math.abs(b+dy),Math.abs(t+dy))>1e5)return;
      xmin=l-dx;xmax=r-dx;ymin=b+dy;ymax=t+dy;trace=null;draw();
    };
    canvas.onpointerup=e=>{
      if(drag&&Math.hypot(e.clientX-drag[0],e.clientY-drag[1])<5){
        trace=xmin+(e.clientX-canvas.getBoundingClientRect().left)*(xmax-xmin)/canvas.clientWidth;draw();
      }
      drag=null;
    };
    canvas.onpointercancel=()=>drag=null;
    canvas.onkeydown=e=>{
      if(["+","=","-"].includes(e.key))zoom(e.key==="-"?1.4:1/1.4);
      else if(["ArrowLeft","ArrowRight"].includes(e.key)){
        trace=clamp((trace??(xmax+xmin)/2)+(e.key==="ArrowRight"?1:-1)*(xmax-xmin)/100,xmin,xmax);draw();
      }else return;
      e.preventDefault();
    };
    if(editable){
      const form=add("div");form.className="plot-edit";
      const input=add("textarea",form);input.value=text;input.rows=4;input.maxLength=900;
      input.setAttribute("aria-label",tr("每行一条函数","One function per line"));
      add("small",fig,tr("每行一条，最多四条。range 依次为左、右、下、上。","Up to four functions, one per line. Range order: left, right, bottom, top."));
      const error=add("output",form);
      button(form,tr("重新绘制","Plot"),()=>{
        try{mount(container,input.value,true);}catch{error.textContent=tr("检查表达式与坐标范围","Check expressions and range");}
      });
    }
    draw();container.replaceChildren(fig);
    return {canvas,serialize:()=>["range: "+[xmin,xmax,ymin,ymax].map(String).join(" "),"a: "+fmt(a),...cfg.lines.map(l=>l.row)].join("\n")};
  }
  window.JournalPlot={compile,read,mount};
  for(const code of document.querySelectorAll("pre > code.language-plot")){
    const pre=code.parentElement,host=document.createElement("div");
    try{mount(host,code.textContent,pre.closest(".exhibit")!==null);pre.replaceWith(host);}
    catch{pre.title="Check plot syntax";}
  }
})();
