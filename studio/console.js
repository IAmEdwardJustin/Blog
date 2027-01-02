"use strict";
function initConsole({api,formatError,state,openPost,closeSidebar}){
  const modal=document.createElement("dialog");
  modal.id="site-console";
  modal.setAttribute("aria-label","站点管理");
  document.body.append(modal);
  function el(tag,parent,text=""){
    const n=document.createElement(tag);n.textContent=text;parent.append(n);return n;
  }
  const head=el("header",modal);
  el("strong",head,"站点管理");
  const nav=el("nav",modal),status=el("output",modal),body=el("section",modal);
  status.setAttribute("aria-live","polite");
  const request=(op,params={})=>api("/api/manage/console",{method:"POST",body:{op,...params}});
  function button(parent,label,fn){
    const b=el("button",parent,label);
    b.type="button";
    b.onclick=async()=>{
      b.disabled=true;status.textContent="";
      try{await fn();}catch(e){status.textContent=formatError(e);}
      finally{b.disabled=false;}
    };
    return b;
  }
  button(head,"关闭 ×",()=>modal.close());
  function csv(text){
    const rows=[];let row=[],cell="",quoted=false;
    for(let i=0;i<=text.length;i++){
      const ch=text[i]??"\n";
      if(ch==='"'){
        if(quoted&&text[i+1]==='"'){cell+='"';i++;}else quoted=!quoted;
      }else if(!quoted&&(ch===","||ch==="\n")){
        row.push(cell.trim());cell="";
        if(ch==="\n"){rows.push(row);row=[];}
      }else cell+=ch;
    }
    if(quoted)throw Error("CSV 引号未闭合");
    return rows;
  }
  function stats(panel,data){
    const numbers=el("div",panel);numbers.className="totals";
    for(const [k,v] of [["本机文章",data.posts],["草稿",data.drafts],["总字数",data.words]]){
      const cell=el("div",numbers);el("small",cell,k);el("strong",cell,v.toLocaleString());
    }
    function chart(parent,values){
      const max=Math.max(1,...values.map(x=>x[1]));
      for(const [k,v] of values){
        const row=el("div",parent);row.className="stat-line";
        el("span",row,k);const bar=el("meter",row);bar.max=max;bar.value=v;el("small",row,v.toLocaleString());
      }
    }
    el("p",panel,"待发布排期 "+data.scheduled+" · 暂停 "+data.paused+" · 缺译 "+data.missing+" 篇"+(data.pending?" · 有待推送提交":""));
    el("h3",panel,"近 28 天 · 普通稿历史快照");
    const calendar=el("div",panel);calendar.className="activity-calendar";
    for(const [day,count] of Object.entries(data.days)){
      const cell=el("span",calendar,day.slice(8));
      cell.title=day+" · "+count+" 份历史快照";
      cell.setAttribute("aria-label",cell.title);
      if(count)cell.dataset.active=count>5?"many":"some";
    }
    el("small",panel,"按保留的历史快照统计，不包含私稿。");
    el("h3",panel,"最近编辑");
    for(const post of data.recent){
      button(panel,post.date+"　"+(post.draft?"草稿 · ":"")+post.title,async()=>{
        modal.close();closeSidebar();await openPost(post.slug);
      }).className="recent-entry";
    }
    el("h3",panel,"按文章日期统计字数 · 不含草稿");
    chart(panel,data.months);
    el("h3",panel,"栏目分布");
    chart(panel,Object.entries(data.sections));
    el("h3",panel,"访问统计 · 本机分析");
    el("p",panel,"导入 UTF-8 CSV，表头用 path,views 或 路径,浏览量。仅在此窗口汇总，不上传。");
    const input=el("input",panel);input.type="file";input.accept=".csv";
    const result=el("div",panel);
    input.onchange=async()=>{
      result.replaceChildren();
      try{
        const file=input.files[0];if(!file)return;
        if(file.size>5242880)throw Error("请选择 5 MB 以内的 CSV");
        const rows=csv(await file.text()),keys=rows.shift().map(s=>s.toLowerCase());
        const a=keys.findIndex(s=>["path","url","page","路径","页面"].includes(s));
        const b=keys.findIndex(s=>["views","pageviews","visits","浏览量","访问量"].includes(s));
        if(a<0||b<0)throw Error("未找到路径或浏览量列");
        const counts=new Map();let total=0;
        for(const row of rows){
          const n=Number(row[b]?.replaceAll(",",""));
          if(!row[a]||!Number.isSafeInteger(n)||n<0)continue;
          const name=row[a].split(/[?#]/)[0];
          counts.set(name,(counts.get(name)||0)+n);total+=n;
        }
        el("p",result,"总计 "+total.toLocaleString()+" 次 · 浏览量前 20 页");
        chart(result,[...counts].sort((x,y)=>y[1]-x[1]).slice(0,20));
      }catch(e){result.textContent=e.message;}
    };
  }
  function comments(panel,data){
    el("p",panel,data.admin?"操作将直接更新官网。首次读取会建立留言管理表。":"请先在 Windows 用户环境变量中设置与 Cloudflare Production 一致的 COMMENTS_ADMIN_TOKEN，再重启后台。请勿将密钥写入源码。");
    if(!data.admin)return;
    const query=el("input",panel);query.placeholder="筛选作者、文章标识或内容";
    const list=el("div",panel);
    const send=(action,args)=>request("moderate",{action,...args});
    query.oninput=()=>{for(const item of list.querySelectorAll("article"))item.hidden=!item.textContent.toLowerCase().includes(query.value.trim().toLowerCase());};
    async function load(before){
      const page=await send("list",{before});
      if(!before)list.replaceChildren();
      list.querySelector(".next")?.remove();
      if(!page.comments.length)el("p",list,"暂无留言");
      for(const m of page.comments){
        const row=el("article",list);
        el("small",row,m.slug+" · "+new Date(m.created_at).toLocaleString());
        el("h3",row,m.author);el("p",row,m.content);
        const controls=el("div",row);
        function render(){
          controls.replaceChildren();
          if(m.reply)el("p",controls,"Edward · "+m.reply);
          for(const key of ["hidden","pinned","reply","delete"]){
            const title={hidden:m.hidden?"恢复公开":"隐藏",pinned:m.pinned?"取消置顶":"置顶",reply:"编辑回复",delete:"删除"}[key];
            button(controls,title,async()=>{
              const value=key==="reply"?prompt("作者回复，留空可撤下回复",m.reply||""):!m[key];
              if(value===null||!confirm("确认在官网执行「"+title+"」？"+(key==="delete"?"删除后无法从后台恢复。":"")))return;
              await send(key,{id:m.id,value});
              if(key==="delete")row.remove();else{m[key]=value;render();}
            });
          }
        }
        render();
      }
      if(page.more)button(list,"加载更多",()=>load(page.comments.at(-1).id)).className="next";
      query.oninput();
    }
    button(panel,"读取官网留言",()=>load());panel.append(list);
  }
  function maintenance(panel,data){
    el("h3",panel,"本机服务");
    const info=el("p",panel,"正在核对本机版本与官网…");
    api("/api/instance").then(async local=>{
      info.textContent="本机服务 "+local.version.slice(0,8)+" · 排期 "+local.scheduled+" · 待推送 "+(local.pending?"有":"无");
      button(panel,"停止本机后台",async()=>{
        if(state.dirty||state.saving||state.building)throw Error("请先保存修改并等待操作完成");
        if(!confirm("请确认其他窗口也已保存。停止后可双击启动器重新启动。"))return;
        await api("/api/manage/stop",{method:"POST",body:{identity:local.identity}});
        status.textContent="后台已停止。重启后请刷新本页。";
      });
      const online=await api("/api/manage/online",{method:"POST",body:{}});
      info.textContent+=" · 官网 "+online.revision.slice(0,8);
    }).catch(()=>info.textContent+=" · 未核实完整状态");
    el("h3",panel,"本机备份");
    el("p",panel,"最近备份 "+(data.last||"暂无")+" · 共 "+(data.size/1048576).toFixed(1)+" MB");
    el("p",panel,data.folder);
    el("p",panel,data.status);
    el("p",panel,"运行期间每日自动备份文章、图片、附件、排期、历史与回收站。"+(data.admin?"同时尝试备份官网留言与作者回复，不含删除凭证。":"未配置管理员密钥，备份不含官网留言。"));
    button(panel,"立即备份",async()=>{
      status.textContent="正在打包校验…";
      const r=await request("backup");status.textContent="已校验 "+r.archive+"\n"+r.status;
    });
    el("h3",panel,"网站健康");
    button(panel,"检查版本、备份和链接",async()=>{
      status.textContent="正在核对官网和构建结果…";
      const [git,online]=await Promise.allSettled([
        api("/api/manage/list",{method:"POST",body:{}}),
        api("/api/manage/online",{method:"POST",body:{}})]);
      const [audit]=await Promise.allSettled([request("audit")]);
      const [backup]=await Promise.allSettled([request("verify-backup")]);
      const head=git.value?.head,live=online.value?.revision;
      status.textContent=["本机 "+(head?.slice(0,8)||"未知")+" · 官网 "+(live?.slice(0,8)||"未知"),
        head&&live?(head===live?"版本一致":"版本不同，请核对发布记录"):"无法确认版本",
        backup.value?"普通备份校验通过 · "+backup.value.count+" 篇 · "+backup.value.name:"普通备份缺失或未通过校验",
        audit.value?audit.value.pages+" 页 · 路径异常 "+audit.value.errors.length:"站内检查失败"].join("\n");
    });
    el("h3",panel,"站内链接检查");
    el("p",panel,"本机构建公开页面并检查站内链接与静态文件，不推送，不请求外部网址。");
    button(panel,"构建并检查",async()=>{
      status.textContent="正在检查…";
      const r=await request("audit");
      status.textContent=r.pages+" 页 · "+r.errors.length+" 处路径异常\n"+r.errors.join("\n");
    });
    el("h3",panel,"最近发布");
    const logBox=el("div",panel);
    logBox.className="pub-log";
    el("p",logBox,"正在读取本地发布日志…");
    api("/api/manage/publish-log",{method:"POST",body:{}}).then(result=>{
      const rows=(result&&result.entries)||[];
      logBox.replaceChildren();
      if(!rows.length){el("p",logBox,"暂无发布记录");return;}
      const labels={pushed:"成功",committed:"仅提交未推送",failed:"失败"};
      for(const row of rows.slice().reverse()){
        const line=el("p",logBox);
        line.className="pub-log-row";
        if(row.status)line.dataset.status=row.status;
        if(row.kind==="revert")line.dataset.kind="revert";
        el("small",line,String(row.time||"").replace("T"," ").slice(0,19));
        el("span",line,row.title||row.slug||"未命名");
        el("code",line,String(row.revision||"").slice(0,7)||"—");
        el("em",line,labels[row.status]||row.status||"未知");
      }
    }).catch(()=>{logBox.replaceChildren();el("p",logBox,"暂时无法读取发布日志");});
  }
  const actions=[stats,comments,maintenance];
  let sequence=0;
  async function open(i){
    const id=++sequence;
    if(!modal.open)modal.showModal();
    tabs.forEach((t,n)=>t.setAttribute("aria-pressed",String(i===n)));
    body.replaceChildren();status.textContent="正在读取…";
    const data=await request("stats");
    if(id!==sequence)return;
    status.textContent="";actions[i](el("div",body),data);
  }
  const tabs=["写作仪表盘","评论管理","备份与检查"].map((name,i)=>button(nav,name,()=>open(i)));
  document.querySelector("[data-console]").onclick=()=>open(0).catch(e=>status.textContent=formatError(e));
  modal.onclose=()=>{sequence++;body.replaceChildren();};
}
