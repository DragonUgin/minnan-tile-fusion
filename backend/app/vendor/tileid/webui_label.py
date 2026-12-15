LABEL_HTML = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>花砖题材标注</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--ink:#20242b;--mut:#6b7280;--line:#e5e7eb;--bg:#f7f7f5;--acc:#0f766e}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 "Microsoft YaHei",system-ui,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:22px 16px 60px}
h1{font-size:21px;margin:0 0 2px}.sub{color:var(--mut);font-size:13px;margin-bottom:14px}
.bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;background:#fff;border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin-bottom:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:8px}
.card img{width:100%;height:150px;object-fit:cover;border-radius:6px;background:#eee}
.k{color:var(--mut);font-size:12px}
input{width:100%;padding:6px 8px;border:1px solid var(--line);border-radius:6px;font:inherit}
.chips{display:flex;flex-wrap:wrap;gap:4px;margin:6px 0}
.chip{font-size:12px;padding:2px 8px;border:1px solid var(--line);border-radius:999px;cursor:pointer;background:#fff}
.chip.on{background:var(--acc);color:#fff;border-color:var(--acc)}
button{padding:6px 12px;border-radius:7px;border:1px solid var(--line);background:#fff;cursor:pointer;font:inherit}
button.primary{background:var(--ink);color:#fff;border-color:var(--ink)}
.tag{display:inline-block;background:#eef7f5;color:#0f5f57;border-radius:5px;padding:0 6px;font-size:12px;margin-left:4px}
.done{outline:2px solid #0f766e33}
</style></head><body><div class="wrap">
<h1>花砖题材标注</h1>
<div class="sub">给每款选几个词（可多选）→ 点“保存”即写入 <code>data/attributes_extra.json</code>，文字检索立即生效。
建议至少标：主纹（玫瑰/牡丹/莲/菊/梅/兰/象/凤/鸟/鱼/蝶）+「花卉」或「几何」。<a href="/">← 回测试台</a> · <a href="/admin">投稿审批</a></div>

<div class="bar">
  <span class="k">进度</span><b id="prog">-</b>
  <label class="k"><input type="checkbox" id="unonly" checked style="width:auto"> 只看未标</label>
  <select id="color" style="padding:6px 8px;border:1px solid var(--line);border-radius:6px"><option value="">全部颜色</option></select>
  <input id="q" placeholder="搜款号/地名" style="max-width:200px">
  <button onclick="load()">刷新</button>
  <button class="primary" onclick="saveAllDirty()">保存全部改动</button>
  <span id="msg" class="k"></span>
</div>
<div id="grid" class="grid"></div>
</div>
<script>
const $=s=>document.querySelector(s);
const CHIPS=["玫瑰","牡丹","莲","菊","梅","兰","花卉","卷草","叶","几何","回纹","菱形","条纹","八角","方格","象","凤","鸟","鱼","蝶","鹿"];
let DATA=[], DIRTY={};

async function load(){
  const r=await fetch('/v1/label/list');
  const d=await r.json();
  if(!d.ok){ $('#msg').textContent='读取失败：'+(d.error||''); return; }
  DATA=d.items; DIRTY={};
  const colors=new Set(); DATA.forEach(x=>(x.colors||[]).forEach(c=>colors.add(c)));
  const sel=$('#color');
  if(sel.options.length<=1){ [...colors].sort().forEach(c=>{const o=document.createElement('option');o.value=c;o.textContent=c;sel.appendChild(o);}); }
  render();
}
function render(){
  const un=$('#unonly').checked, cf=$('#color').value, q=$('#q').value.trim();
  let list=DATA.filter(x=>{
    if(un && (x.tags||[]).length) return false;
    if(cf && !(x.colors||[]).includes(cf)) return false;
    if(q && !((x.kuan||'').includes(q) || (x.places||[]).join('').includes(q))) return false;
    return true;
  });
  const done=DATA.filter(x=>(x.tags||[]).length).length;
  $('#prog').textContent=done+' / '+DATA.length;
  $('#grid').innerHTML=list.map(x=>{
    const tags=new Set((DIRTY[x.kuan]?.tags)||x.tags||[]);
    return `<div class="card ${tags.size?'done':''}" data-k="${x.kuan}">
      <img src="${x.thumb_url}">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-top:6px">
        <b>${x.kuan}</b><span class="k">${x.n_images||''} 张 · ${(x.colors||[]).join('/')}</span></div>
      <div class="k">${(x.places||[]).join('、').slice(0,26)||'—'}</div>
      <div class="chips">${CHIPS.map(t=>`<span class="chip ${tags.has(t)?'on':''}" onclick="toggle('${x.kuan}','${t}',this)">${t}</span>`).join('')}</div>
      <input placeholder="雅名（可选），如 粉牡丹" value="${(DIRTY[x.kuan]?.name)||x.name||''}" oninput="dirtyName('${x.kuan}',this.value)">
      <div style="display:flex;gap:6px;margin-top:6px">
        <button onclick="saveOne('${x.kuan}')">保存</button>
        <span class="k" id="s_${x.kuan}">${(x.tags||[]).map(t=>`<span class="tag">${t}</span>`).join('')}</span>
      </div></div>`;
  }).join('') || '<div class="k">没有符合条件的款。</div>';
}
function ensure(k){ DIRTY[k]=DIRTY[k]||{tags:[],name:''}; if(!DIRTY[k].tags) DIRTY[k].tags=[]; }
function toggle(k,t,el){
  ensure(k);
  const base=new Set((DIRTY[k].tags.length?DIRTY[k].tags:[]));
  const src=DATA.find(x=>x.kuan===k)||{};
  const cur=new Set(DIRTY[k].tags.length?DIRTY[k].tags:(src.tags||[]));
  cur.has(t)?cur.delete(t):cur.add(t);
  DIRTY[k].tags=[...cur]; el.classList.toggle('on'); el.closest('.card').classList.add('done');
}
function dirtyName(k,v){ ensure(k); DIRTY[k].name=v; }
async function saveOne(k){
  const d=DIRTY[k]||{}; const src=DATA.find(x=>x.kuan===k)||{};
  const tags=d.tags!==undefined?d.tags:(src.tags||[]);
  const name=d.name!==undefined?d.name:(src.name||'');
  const r=await fetch('/v1/label/save',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({kuan:k,tags,name})});
  const j=await r.json();
  if(j.ok){ const x=DATA.find(y=>y.kuan===k); if(x){x.tags=j.tags||tags; x.name=name;} delete DIRTY[k];
    $('#msg').textContent='已保存 '+k; render(); }
  else $('#msg').textContent='保存失败：'+(j.error||'');
}
async function saveAllDirty(){
  const ks=Object.keys(DIRTY); if(!ks.length){ $('#msg').textContent='没有改动'; return; }
  for(const k of ks) await saveOne(k);
  $('#msg').textContent='已保存 '+ks.length+' 个款';
}
$('#unonly').onchange=render; $('#color').onchange=render; $('#q').oninput=render;
load();
</script></body></html>"""
