"use strict";
self.onmessage=({data:d})=>{
  try{
    const re=new RegExp(d.regex?d.find:d.find.replace(/[.*+?^$()|[\]\\{}]/g,"\\$&"),d.flags);
    const hits=[],lines=[];
    for(const key of d.keys){
      const text=d.pair[key].content;
      for(const m of text.matchAll(re)){
        if(!m[0].length)throw Error("不支持空匹配");
        if(hits.length>=20000)throw Error("匹配过多，请缩小范围");
        hits.push([key,m.index,m[0].length]);
        if(lines.length<8)lines.push(key+" · "+text.slice(Math.max(0,m.index-15),m.index+m[0].length+15).slice(0,120));
      }
      if(d.replace){
        if(text.length+hits.length*d.sub.length>3000000)throw Error("替换结果过长");
        d.pair[key].content=text.replace(re,()=>d.sub);
      }
    }
    self.postMessage({hits,lines,pair:d.pair});
  }catch(e){self.postMessage({error:e.message});}
};
