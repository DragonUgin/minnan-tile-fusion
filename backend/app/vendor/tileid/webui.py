# -*- coding: utf-8 -*-
"""内置页面：测试用 demo 页 + 投稿审批页（纯静态 HTML/JS，无构建步骤）。

为什么不用前端框架：这两页是给"对接人验接口"和"管理员审投稿"用的，
要求是**拿到包就能点开**。所以只有一个字符串，服务端直接吐出来。
正式对外页面由同事的 SPA 负责，这里只保证接口能被验证。
"""

DEMO_HTML = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>闽南花砖识别 · 测试台</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--ink:#20242b;--mut:#6b7280;--line:#e5e7eb;--bg:#f7f7f5;--acc:#b45309;--ok:#0f766e;--warn:#b45309;--bad:#b91c1c}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 "Microsoft YaHei",system-ui,sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:26px 20px 60px}
h1{font-size:22px;margin:0 0 2px}
.sub{color:var(--mut);font-size:13px;margin-bottom:18px}
.panel{background:#fff;border:1px solid var(--line);border-radius:12px;padding:16px;margin-bottom:16px}
#drop{border:2px dashed var(--line);border-radius:12px;padding:34px;text-align:center;cursor:pointer;transition:.15s;background:#fff}
#drop.hot{border-color:var(--acc);background:#fffbf5}
#prev{display:none;max-height:240px;border-radius:8px;margin:12px auto 0}
.row{display:flex;gap:14px;flex-wrap:wrap;align-items:flex-start}
.badge{display:inline-block;padding:3px 10px;border-radius:999px;font-size:13px;font-weight:700;color:#fff}
.b-match{background:var(--ok)}.b-cand{background:var(--warn)}.b-novel{background:var(--bad)}
.k{color:var(--mut);font-size:12px}
.card{display:flex;gap:12px;align-items:center;border:1px solid var(--line);border-radius:10px;padding:10px;background:#fff;width:calc(50% - 7px);min-width:300px}
.card img{width:76px;height:76px;border-radius:8px;object-fit:cover;background:#eee}
.big{width:132px;height:132px;border-radius:12px;object-fit:cover;border:1px solid var(--line)}
.sw{display:inline-block;width:16px;height:16px;border-radius:4px;border:1px solid #0002;vertical-align:-3px;margin-right:4px}
.bar{height:6px;background:#eef0f3;border-radius:99px;overflow:hidden;margin-top:6px}
.bar>i{display:block;height:100%;background:var(--acc)}
textarea,input[type=text]{width:100%;padding:9px 11px;border:1px solid var(--line);border-radius:8px;font:inherit}
button{padding:8px 16px;border-radius:8px;border:1px solid var(--line);background:#fff;cursor:pointer;font:inherit}
button.primary{background:var(--ink);color:#fff;border-color:var(--ink)}
button.mini{padding:4px 10px;font-size:13px}
pre{background:#0f172a;color:#dbeafe;padding:12px;border-radius:10px;overflow:auto;font-size:12px;max-height:320px}
.tabs{display:flex;gap:8px;margin-bottom:12px}
.tabs button.on{background:var(--ink);color:#fff;border-color:var(--ink)}
.hide{display:none}
.tag{display:inline-block;background:#f1f5f9;border-radius:6px;padding:1px 7px;font-size:12px;color:#334155;margin:2px 4px 2px 0}
</style></head><body><div class="wrap">
<h1>闽南花砖识别 · 测试台</h1>
<div class="sub">拖一张单砖图进来即可验证接口；也可以直接用文字找砖。
接口文档 <a href="/openapi.json">/openapi.json</a> · 投稿审批 <a href="/admin">/admin</a> · <b><a href="/label" style="color:#b45309">题材标注 /label</a></b> · 健康检查 <a href="/health">/health</a></div>

<div class="panel">
  <div id="drop">拖入图片，或点击选择<br><span class="k">支持 png / jpg，建议单砖、无外框、长边 ≥768；也可直接 Ctrl+V 粘贴</span>
    <input type="file" id="file" accept="image/*" class="hide">
  </div>
  <img id="prev">
</div>

<div class="panel hide" id="res">
  <div class="row" style="justify-content:space-between;align-items:center">
    <div><span id="badge" class="badge b-cand">-</span> <b id="reason" style="font-weight:600"></b></div>
    <div><button class="mini" onclick="toggleJson()">看 JSON</button></div>
  </div>
  <div class="row" style="margin-top:14px" id="main"></div>
  <div class="k" style="margin:14px 0 6px">候选（库里最像的几款）</div>
  <div class="row" id="cands"></div>
  <pre id="json" class="hide"></pre>
</div>

<div class="panel hide" id="contrib">
  <b>这张是库里没有的新款？</b> <span class="k">填一句描述提交给管理员审批，通过后自动入库并立即生效。</span>
  <div style="margin-top:10px"><input type="text" id="ctext" placeholder="例：红玫瑰 + 八角深蓝框，娘家祠堂墙面"></div>
  <div style="margin-top:8px"><button class="primary" onclick="contribute()">提交投稿</button> <span id="cmsg" class="k"></span></div>
</div>

<div class="panel">
  <b>找砖（文字 / 图片 / 图文一起）</b> <span class="k">文字：颜色、构图、题材都能用；也可附一张图做"图为主、字为辅"的融合检索</span>
  <div class="row" style="margin-top:10px">
    <input type="text" id="q" style="flex:1;min-width:260px" placeholder="例：蓝白的、有边框的、红玫瑰、带团花的">
    <input type="file" id="sf" accept="image/*" style="max-width:180px" onchange="sfPrev()">
    <img id="sfp" style="display:none;width:56px;height:56px;border-radius:6px;object-fit:cover">
    <button class="primary" onclick="searchText()">搜索</button>
    <button onclick="clearSf()">清空图</button>
  </div>
  <div id="sres" class="row" style="margin-top:12px"></div>
  <div id="snote" class="k" style="margin-top:8px"></div>
</div>
</div>
<script>
const $=s=>document.querySelector(s);
let lastImageB64=null, lastResult=null;

$('#drop').onclick=()=>$('#file').click();
$('#file').onchange=e=>{ if(e.target.files[0]) send(e.target.files[0]); };
['dragenter','dragover'].forEach(t=>$('#drop').addEventListener(t,e=>{e.preventDefault();$('#drop').classList.add('hot')}));
['dragleave','drop'].forEach(t=>$('#drop').addEventListener(t,e=>{e.preventDefault();$('#drop').classList.remove('hot')}));
$('#drop').addEventListener('drop',e=>{ if(e.dataTransfer.files[0]) send(e.dataTransfer.files[0]); });
document.addEventListener('paste',e=>{ for(const it of (e.clipboardData||{}).items||[]) if(it.type.startsWith('image/')) send(it.getAsFile()); });

function send(f){
  const fr=new FileReader();
  fr.onload=async ()=>{
    $('#prev').src=fr.result; $('#prev').style.display='block';
    lastImageB64=fr.result.split(',')[1];
    const r=await fetch('/v1/identify?top_k=5',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({image_base64:fr.result})});
    const d=await r.json(); render(d);
  };
  fr.readAsDataURL(f);
}

function badgeCls(d){return d==='match'?'b-match':d==='candidate'?'b-cand':'b-novel'}
function label(d){return d==='match'?'认出来了':d==='candidate'?'需要确认':'库里没有'}

function render(d){
  lastResult=d; $('#res').classList.remove('hide');
  $('#badge').className='badge '+badgeCls(d.decision);
  $('#badge').textContent=label(d.decision);
  $('#reason').textContent=d.reason||'';
  const v=d.display||{};
  $('#main').innerHTML=(v.thumb_url?`<img class="big" src="${v.thumb_url}"><div style="flex:1;min-width:240px">
      <div style="font-size:18px;font-weight:700">${v.title||''}</div>
      <div class="k">${v.subtitle||''}</div>
      <div style="margin-top:8px">${(v.swatch||[]).map(c=>`<span class="sw" style="background:${c}"></span>`).join('')}
        <span class="k">${(v.color_names||[]).join(' / ')}</span></div>
      <div class="k" style="margin-top:6px">结构 ${(d.pattern?.structure??0).toFixed(3)} · 领先 ${(d.pattern?.margin??0).toFixed(3)}
        · 配色 ${d.color?.status||'-'} · 片段 ${d.search_stage||'-'} · ${d.elapsed_ms??'-'} ms</div></div>`:'');
  $('#cands').innerHTML=(d.candidates||[]).map(c=>`<div class="card">
      <img src="${c.thumb_url||''}">
      <div style="flex:1"><div><b>${c.pattern_id}</b> 号款 <span class="k">${c.color_status||''}</span></div>
      <div class="bar"><i style="width:${Math.round((c.structure||0)*100)}%"></i></div>
      <div class="k">结构 ${(c.structure||0).toFixed(3)}</div></div></div>`).join('');
  $('#json').textContent=JSON.stringify(d,null,2);
  $('#contrib').classList.toggle('hide', d.decision!=='novel' && d.decision!=='candidate');
  $('#cmsg').textContent='';
}

function toggleJson(){ $('#json').classList.toggle('hide'); }

async function contribute(){
  if(!lastImageB64) return;
  const r=await fetch('/v1/contribute',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({image_base64:lastImageB64,text:$('#ctext').value})});
  const d=await r.json();
  $('#cmsg').textContent=d.ok?('已提交，编号 '+d.id+'（'+d.suggest+'）'):('失败：'+d.error);
}

function sfPrev(){
  const f=$('#sf').files[0];
  if(!f){ $('#sfp').style.display='none'; return; }
  const fr=new FileReader(); fr.onload=()=>{ $('#sfp').src=fr.result; $('#sfp').style.display='block'; };
  fr.readAsDataURL(f);
}
function clearSf(){ $('#sf').value=''; $('#sfp').style.display='none'; }
function fileB64(f){ return new Promise(res=>{ const r=new FileReader(); r.onload=()=>res(r.result); r.readAsDataURL(f); }); }

async function searchText(){
  const q=$('#q').value.trim();
  const f=$('#sf').files[0];
  if(!q && !f){ $('#snote').textContent='文字或图片至少给一个'; return; }
  const body={query:q,top_k:6};
  if(f){ body.image_base64=await fileB64(f); }
  const r=await fetch('/v1/search',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)});
  const d=await r.json();
  $('#sres').innerHTML=(d.results||[]).map(x=>`<div class="card">
     <img src="${x.thumb_url||''}"><div style="flex:1"><b>${x.pattern_id}</b> ${x.name?('· '+x.name):''}
     <div class="k">${x.score!==undefined?`融合 ${x.score}${x.structure!==undefined?` · 图 ${x.structure} · 字 ${x.text_score}`:''}`:''}</div>
     <div class="k">${(x.reason||'')}</div><div class="k">${(x.tags||[]).map(t=>`<span class="tag">${t}</span>`).join('')}</div></div></div>`).join('')
     || '<span class="k">没有匹配</span>';
  const notes=[];
  if(d.mode) notes.push('模式 '+d.mode+(d.weights?('（图'+d.weights.image+'/字'+d.weights.text+'）'):''));
  if(d.note) notes.push(d.note);
  if((d.unanswerable_terms||[]).length) notes.push('答不了：'+d.unanswerable_terms.join('、'));
  if(d.n_matched) notes.push('共 '+d.n_matched+' 款符合');
  $('#snote').textContent=notes.join(' · ');
}
</script></body></html>"""


ADMIN_HTML = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>花砖投稿 · 审批入库</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--ink:#20242b;--mut:#6b7280;--line:#e5e7eb;--bg:#f7f7f5;--acc:#b45309;--ok:#0f766e;--bad:#b91c1c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 "Microsoft YaHei",system-ui,sans-serif}
.wrap{max-width:1100px;margin:0 auto;padding:24px 18px 60px}
h1{font-size:21px;margin:0 0 4px}.sub{color:var(--mut);font-size:13px;margin-bottom:16px}
.panel{background:#fff;border:1px solid var(--line);border-radius:12px;padding:14px;margin-bottom:14px}
.item{display:flex;gap:14px;border:1px solid var(--line);border-radius:10px;padding:12px;margin-bottom:10px;background:#fff}
.item img{width:140px;height:140px;object-fit:cover;border-radius:8px;background:#eee}
.k{color:var(--mut);font-size:12px}
input,textarea{padding:7px 10px;border:1px solid var(--line);border-radius:7px;font:inherit}
button{padding:7px 14px;border-radius:7px;border:1px solid var(--line);background:#fff;cursor:pointer;font:inherit}
button.primary{background:var(--ink);color:#fff;border-color:var(--ink)}
button.bad{color:#fff;background:var(--bad);border-color:var(--bad)}
.tag{display:inline-block;background:#f1f5f9;border-radius:6px;padding:1px 7px;font-size:12px;margin:2px 4px 2px 0}
</style></head><body><div class="wrap">
<h1>花砖投稿 · 审批入库</h1>
<div class="sub">通过后会自动分配款号（901 起）、写入外挂库并<b>立即生效</b>。<a href="/">← 回测试台</a></div>
<div class="panel">
  <div class="row" style="display:flex;gap:8px;align-items:center">
    <span class="k">管理密钥</span><input id="tok" placeholder="TILEID_TOKEN（未设置可留空）" style="flex:1">
    <button onclick="load()">刷新列表</button>
  </div>
  <div id="stat" class="k" style="margin-top:8px"></div>
</div>
<div id="list"></div>
</div>
<script>
const $=s=>document.querySelector(s);
$('#tok').value=localStorage.getItem('tileid_token')||'';
$('#tok').onchange=()=>localStorage.setItem('tileid_token',$('#tok').value);
function H(){const t=$('#tok').value.trim();return t?{'Authorization':'Bearer '+t}:{}}

async function load(){
  const r=await fetch('/v1/pending',{headers:H()});
  const d=await r.json();
  if(!d.ok){ $('#list').innerHTML='<div class="panel k">读不到待审列表：'+(d.error||'')+'</div>'; return; }
  const s=await (await fetch('/v1/curation_stats',{headers:H()})).json();
  $('#stat').textContent=`待审 ${s.pending} · 已入库 ${s.approved} · 已拒绝 ${s.rejected} · 外挂模板 ${s.extra_templates}`;
  $('#list').innerHTML=(d.items||[]).map(it=>`
   <div class="item">
     <img src="/${it.image}" onerror="this.src='/v1/thumb/${(it.nearest&&it.nearest[0]||{}).pattern_id||''}.jpg'">
     <div style="flex:1">
       <div><b>${it.id}</b> <span class="k">${it.created} · ${it.source}</span></div>
       <div style="margin:6px 0"><b>用户描述：</b>${it.text||'（没写）'}</div>
       <div class="k">${it.suggest||''}</div>
       <div class="k">自动属性：对称 ${it.auto_attrs?.sym||'-'} · 熵 ${it.auto_attrs?.entropy??'-'} · 边框 ${it.auto_attrs?.border} · 繁复 ${it.auto_attrs?.complexity??'-'}</div>
       <div style="margin-top:6px">最像：${(it.nearest||[]).map(x=>`<span class="tag">${x.pattern_id} ${(x.structure||0).toFixed(2)}</span>`).join('')||'—'}</div>
       <div style="margin-top:8px;display:flex;gap:8px;flex-wrap:wrap">
         <input id="k_${it.id}" placeholder="款号(留空自动 901+)" style="width:170px">
         <input id="t_${it.id}" placeholder="题材标签，逗号分隔，如 玫瑰,花卉" style="flex:1;min-width:200px">
         <input id="n_${it.id}" placeholder="雅名(可选)" style="width:170px">
         <button class="primary" onclick="approve('${it.id}')">通过入库</button>
         <button class="bad" onclick="reject('${it.id}')">拒绝</button>
       </div>
     </div>
   </div>`).join('') || '<div class="panel k">没有待审记录。</div>';
}

async function approve(id){
  const kuan=$('#k_'+id).value.trim(), tags=$('#t_'+id).value.split(/[,，\s]+/).filter(Boolean), name=$('#n_'+id).value.trim();
  const r=await fetch('/v1/approve',{method:'POST',headers:{'Content-Type':'application/json',...H()},
     body:JSON.stringify({id,kuan,tags,name})});
  const d=await r.json();
  alert(d.ok?('已入库，款号 '+d.kuan):('失败：'+d.error));
  load();
}
async function reject(id){
  const reason=prompt('拒绝原因（可留空）')||'';
  const r=await fetch('/v1/reject',{method:'POST',headers:{'Content-Type':'application/json',...H()},
     body:JSON.stringify({id,reason})});
  const d=await r.json(); if(!d.ok) alert('失败：'+d.error); load();
}
load();
</script></body></html>"""
