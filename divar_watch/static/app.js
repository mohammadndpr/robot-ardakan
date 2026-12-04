(function(){
const $=(s,r=document)=>r.querySelector(s), $$=(s,r=document)=>[...r.querySelectorAll(s)];
const FA="۰۱۲۳۴۵۶۷۸۹",fa=n=>String(n).replace(/\d/g,d=>FA[d]);
/* وضعیت زندهٔ رصد */
const bar=$("#statusbar");
async function poll(){
  try{
    const s=await (await fetch("/api/scan-status",{cache:"no-store"})).json();
    const run=s.state==="running"||s.state==="reporting";
    if(bar){
      bar.classList.toggle("on",run||s.state==="error");
      const scopes={home:"اردکان",compare:"تهران و شهرهای انتخاب‌شده",all:"همهٔ منابع",discovery:"کشف دسته‌ها"};
      $("#sb-text",bar).textContent=(run?`رصد ${scopes[s.scope]||""}: `:"خطا: ")+(s.current||s.phase||"")+(s.phase&&s.current?` — ${s.phase}`:"")+(s.error&&!run?" "+s.error:"");
      const p=$("#sb-progress",bar);p.value=s.total?Math.round(100*s.completed/s.total):0;p.hidden=!run;
      $("#sb-count",bar).textContent=s.total?`${fa(s.completed)} از ${fa(s.total)} منبع | آگهی دریافت‌شده: ${fa(s.items)}`:"";
      $("#sb-dot",bar).hidden=!run;
    }
    if(window.__wasRunning&&!run&&s.state==="finished")location.reload();
    window.__wasRunning=run;
  }catch(e){}
}
poll();setInterval(poll,5000);
/* مرتب‌سازی ستون‌ها */
$$("table.sortable").forEach(t=>{
  $$("th[data-sort]",t).forEach((th,idx)=>th.addEventListener("click",()=>{
    const col=th.cellIndex,dir=th.dataset.dir==="asc"?"desc":"asc";
    $$("th",t).forEach(x=>delete x.dataset.dir);th.dataset.dir=dir;
    const body=t.tBodies[0],rows=$$("tr.row",body);
    rows.sort((a,b)=>{const x=a.cells[col].dataset.v??a.cells[col].textContent,y=b.cells[col].dataset.v??b.cells[col].textContent;
      const nx=parseFloat(x),ny=parseFloat(y);const c=(!isNaN(nx)&&!isNaN(ny))?nx-ny:String(x).localeCompare(y,"fa");return dir==="asc"?c:-c;});
    rows.forEach(r=>{body.appendChild(r);const d=r.nextElementSibling;if(d&&d.classList.contains("detail"))body.appendChild(d);});
  }));
});
/* باز/بسته کردن جزئیات ردیف */
document.addEventListener("click",e=>{const b=e.target.closest("[data-toggle]");if(!b)return;
  const d=document.getElementById(b.dataset.toggle);if(d){d.hidden=!d.hidden;b.textContent=d.hidden?"جزئیات ▾":"بستن ▴";}});
/* فیلتر زندهٔ جدول */
$$("[data-filter-table]").forEach(inp=>{const t=document.getElementById(inp.dataset.filterTable);
  const run=()=>{const q=$("#f-q")?.value.trim().toLowerCase()||"",cat=$("#f-cat")?.value||"",kind=$("#f-kind")?.value||"",conf=$("#f-conf")?.value||"";
    $$("tr.row",t).forEach(r=>{const ok=(!q||r.dataset.text.includes(q))&&(!cat||r.dataset.cat===cat)&&(!kind||r.dataset.kind===kind)&&(!conf||r.dataset.conf===conf);
      r.hidden=!ok;const d=r.nextElementSibling;if(d&&d.classList.contains("detail"))d.hidden=true;});};
  $$("[data-filter-table='"+inp.dataset.filterTable+"']").forEach(x=>x.addEventListener("input",run));});
/* نمودارها */
const NS="http://www.w3.org/2000/svg";
function el(n,a={},t){const e=document.createElementNS(NS,n);for(const k in a)e.setAttribute(k,a[k]);if(t!=null)e.textContent=t;return e;}
window.barChart=function(id,data){
  const svg=document.getElementById(id);if(!svg||!data.length)return;const W=760,H=210,pl=28,pb=26,pt=10;
  const max=Math.max(1,...data.map(d=>Math.max(d.new,d.gone)));const bw=(W-pl)/data.length;
  for(let i=0;i<=4;i++){const y=pt+(H-pb-pt)*i/4;svg.appendChild(el("line",{x1:pl,x2:W,y1:y,y2:y,stroke:"currentColor","stroke-opacity":".1"}));
    svg.appendChild(el("text",{x:pl-4,y:y+3,"text-anchor":"end"},fa(Math.round(max*(1-i/4)))));}
  data.forEach((d,i)=>{const x=W-(i+1)*bw;const h=v=>(H-pb-pt)*v/max;
    const g=el("g");g.appendChild(el("title",{},`${d.label}\nآگهی جدید: ${fa(d.new)}\nناپدیدشده: ${fa(d.gone)}\nفروش محتمل: ${fa(d.sold_likely)}`));
    const w=Math.max(2,bw*.28);
    g.appendChild(el("rect",{x:x+bw*.12,y:H-pb-h(d.new),width:w,height:h(d.new),rx:2,fill:"var(--c1)"}));
    g.appendChild(el("rect",{x:x+bw*.12+w+1,y:H-pb-h(d.gone),width:w,height:h(d.gone),rx:2,fill:"var(--c3)"}));
    g.appendChild(el("rect",{x:x+bw*.12+2*w+2,y:H-pb-h(d.sold_likely),width:w,height:h(d.sold_likely),rx:2,fill:"var(--c2)"}));
    svg.appendChild(g);
    if(data.length<=16||i%Math.ceil(data.length/12)===0)svg.appendChild(el("text",{x:x+bw/2,y:H-8,"text-anchor":"middle"},d.label));});
};
window.donut=function(id,items,colors){const svg=document.getElementById(id);if(!svg)return;const tot=items.reduce((a,b)=>a+b.n,0);
  const r=46,c=2*Math.PI*r;svg.appendChild(el("circle",{cx:60,cy:60,r,fill:"none",stroke:"var(--grey-bg)","stroke-width":16}));
  if(!tot){svg.appendChild(el("text",{x:60,y:64,"text-anchor":"middle"},"—"));return;}
  let off=0;items.forEach((it,i)=>{if(!it.n)return;const len=c*it.n/tot;
    const k=el("circle",{cx:60,cy:60,r,fill:"none",stroke:colors[i],"stroke-width":16,"stroke-dasharray":`${len} ${c-len}`,"stroke-dashoffset":-off,transform:"rotate(-90 60 60)"});
    k.appendChild(el("title",{},`${it.label}: ${fa(it.n)}`));svg.appendChild(k);off+=len;});
  svg.appendChild(el("text",{x:60,y:58,"text-anchor":"middle",style:"font-size:17px;font-weight:700;fill:var(--ink)"},fa(tot)));
  svg.appendChild(el("text",{x:60,y:74,"text-anchor":"middle"},"ناپدیدشده"));};
})();
