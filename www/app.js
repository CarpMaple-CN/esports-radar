'use strict';
const APP_VERSION = 0;
// 保留空占位符供 Actions 注入。未打包时使用当前公开仓库。
const GITHUB_RAW_JSON_URL = '';
const raw = GITHUB_RAW_JSON_URL || 'https://raw.githubusercontent.com/CarpMaple-CN/esports-radar/main/www/data';
const cdn = raw.replace(/^https:\/\/raw\.githubusercontent\.com\/([^/]+\/[^/]+)\/(?:refs\/heads\/)?/, 'https://cdn.jsdelivr.net/gh/$1@');
// 镜像填 HTTPS 数据目录，留空的线路会跳过。手机设置优先于这里的默认值。
const DATA_SOURCES = [
  ['Cloudflare Pages', ''],
  ['Gitee', ''],
  ['Fastly jsDelivr', cdn.replace('cdn.jsdelivr.net','fastly.jsdelivr.net')],
  ['jsDelivr', cdn],
  ['GitHub Raw', raw]
];
const regions = {GLOBAL:'全球',CN:'中国',RU:'俄罗斯',BR:'巴西',FR:'法国',US:'美国',
  SE:'瑞典',KR:'韩国',JP:'日本',DE:'德国',DK:'丹麦',FI:'芬兰',PL:'波兰',UA:'乌克兰',
  TR:'土耳其',CA:'加拿大',GB:'英国',AU:'澳大利亚',ES:'西班牙',ID:'印度尼西亚',
  PH:'菲律宾',TH:'泰国',MN:'蒙古国',KZ:'哈萨克斯坦'};
const $ = s => document.querySelector(s);
const games = [...document.querySelectorAll('.switch button')];
const tabs = [...document.querySelectorAll('nav button')];
const a = $('#a'), b = $('#b'), search = $('#search'), pk = $('#pk');
const power = 'Power Score';
const axes = {
  cs2: [
    ['Rating','综合',.8,1.3],['HS%','爆头率',25,80],['ADR','伤害',50,100],
    ['KPR','火力',.4,.9],['DPR','生存',.82,.42],['KAST','团队贡献',58,84]
  ],
  valorant: [
    ['Rating','综合',.6,1.6],['ACS','火力',120,340],['ADR','伤害',80,220],
    ['K/D','击杀比',.5,1.9],['HS%','爆头率',5,50],['KAST','团队贡献',50,90]
  ]
};
axes.cs2_pro=axes.cs2;
const isCS=g=>g==='cs2'||g==='cs2_pro';
let game = 'cs2', players = [], chart, source = '';
const esc = text => String(text??'--').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const value = (p,k) => !Number.isFinite(p[k]) ? '--' : p[k].toFixed(['ACS','ADR','KAST','HS%'].includes(k)?1:2) +
  (['KAST','HS%'].includes(k)?'%':'');
const pct = (v,min,max) => Math.min(100,Math.max(0,100*(v-min)/(max-min)));
const tierStyles = new Map([['S+','gold'],['S','fire'],['A','aqua'],['B','steel'],['C','ash']]);
function tierBadge(p){
  const style=tierStyles.get(p.tier);
  if(!style || !Number.isFinite(p[power]))return '';
  return `<span class="powerTier ${style}" aria-label="战力等级 ${p.tier}">${p.tier}</span>`;
}
function rankList(){
  const q = search.value.trim().toLowerCase();
  const rows=q?roster().filter(p=>match(p,q)):players;
  const list=$('#list');
  const expanded=new Set([...list.querySelectorAll('details[open]')].map(el=>el.dataset.id));
  $('#scope').textContent=q?scope()+' · 匹配 '+rows.length+' 人':'';
  list.innerHTML = rows.map((p,i)=>{
    const metrics = axes[game];
    return `<details><summary>
      <div class="flex items-center gap-2">
        <span class="rank">${String(i+1).padStart(2,'0')}</span>
        <div class="flex-1 min-w-0"><div class="name truncate">${esc(p.Name)}</div><small class="block truncate">${esc(p.Team)} · ${esc(regionName(p))}</small></div>
        <div class="text-right"><div class="score">${tierBadge(p)}${value(p,power)}</div><small>POWER</small></div>
      </div>
      <div class="track"><i style="width:${p[power]}%"></i></div>
      <div class="stats">${metrics.slice(0,3).map(([k])=>`<span><small>${k}</small>${value(p,k)}</span>`).join('')}
      <svg viewBox="0 0 24 24"><path d="m5 9 7 7 7-7"/></svg></div>
    </summary><div class="extra grid grid-cols-3 gap-3 text-center">
      ${metrics.map(([k,title])=>`<div><small>${k} · ${title}</small><div>${value(p,k)}</div></div>`).join('')}
    </div><div class="join"><button>加入左侧 PK</button><button>加入右侧 PK</button></div></details>`;
  }).join('');
  [...list.children].forEach((el,i)=>{
    const p=rows[i], id=String(p.id);
    el.dataset.id=id;
    el.open=expanded.has(id);
    el.ontoggle=()=>{if(el.open&&el.isConnected)hydrate(p)};
    el.querySelectorAll('button').forEach((button,j)=>button.onclick=()=>{
      const ids=selected[game];
      if(ids[1-j]===id)ids[1-j]=ids[j];
      ids[j]=id;
      tabs[1].click();
    });
  });
  emptyState();
}
function draw(){
  if(pk.hidden || pool.length<2) return;
  const pair = selected[game].map(id=>pool.find(p=>String(p.id)===id));
  const dims = axes[game];
  const shared = dims.filter(([k])=>pair.every(p=>Number.isFinite(p[k])));
  $('#compare').innerHTML = [[power],...dims].map(([k])=>{
    const [x,y] = pair.map(p=>p[k]);
    const side = j=>{
      const v = pair[j][k], comparable = Number.isFinite(x) && Number.isFinite(y);
      const best = !comparable ? NaN : k==='DPR'?Math.min(x,y):Math.max(x,y);
      return `<div class="${j?'right':'left'}"><b class="${v===best&&x!==y?(j?'orange':'cyan'):''}">${value(pair[j],k)}</b>
        <div class="bar"><i style="width:${comparable?100*v/(Math.max(x,y)||1):0}%"></i></div></div>`;
    };
    return `<div class="row">${side(0)}<small>${k===power?'战力值':k==='DPR'?'DPR ↓':k}</small>${side(1)}</div>`;
  }).join('')+'<small>条长按同项较大值折算，彩色数字表示占优。'+(isCS(game)?'DPR 越低越好。':'')+'</small>';
  $('#hint').textContent = '各维度按评分区间折算，越靠外越强。团队贡献参考 KAST。'+
    (isCS(game)?'生存按 DPR 反向计算。':'');
  if(shared.length<dims.length)$('#hint').textContent='雷达图仅比较双方都有的指标，-- 表示缺失。';
  if(shared.length<3 || !window.echarts){
    chart?.dispose();chart=null;
    $('#chart').textContent=shared.length<3?'共同指标不足三项，请查看下方数值':'图表加载失败，请查看下方指标';
    return;
  }
  if(!chart)$('#chart').textContent='';
  chart ??= echarts.init($('#chart'),null,{renderer:'svg'});
  chart.resize();
  chart.setOption({
    animation:false,color:['#49f5df','#ff994f'],
    radar:{indicator:shared.map(([,name])=>({name,max:100})),radius:'63%',splitNumber:4,
      axisName:{color:'#d7dee7',fontSize:12},axisNameGap:9,
      axisLine:{lineStyle:{color:'#414a54'}},splitLine:{lineStyle:{color:'#39414c'}},
      splitArea:{areaStyle:{color:['#202630','#181e26']}}},
    series:[{type:'radar',symbolSize:5,areaStyle:{opacity:.18},
      data:pair.map(p=>({name:p.Name,value:shared.map(([k,,lo,hi])=>pct(p[k],lo,hi))}))}]
  },true);
}
const memory = new Map();
const prefix = 'radar:2:'+raw+':';
const chosen = {cs2:'GLOBAL',valorant:'GLOBAL'};
const selected = {cs2:[],cs2_pro:[],valorant:[]};
let pool=[], side=0, request, current=null;
const regionName = p => p.Country==='UNKNOWN'?'--':regions[p.Country] || p.Country || '--';
const stamp = data => Date.parse(data.last_updated);
function stored(key){
  try{return localStorage.getItem(prefix+key)}catch{return null}
}
function persist(key,text){
  try{localStorage.setItem(prefix+key,text);return true}catch{return false}
}
function normalize(input){
  const url = new URL(input);
  if(url.protocol!=='https:' || url.username || url.password || url.search || url.hash)
    throw Error('请填写不含账号、查询参数和锚点的 HTTPS 地址');
  const path=url.pathname.replace(/\/+$/,'');
  if(path && !path.endsWith('/data')) throw Error('请填写主页或以 /data/ 结尾的目录');
  return url.origin+(path||'/data');
}
let mirror=stored('mirror')||'';
function sources(){
  const all = [['自选镜像',mirror],...DATA_SOURCES], seen=new Set(), list=[];
  for(const [name,input] of all){
    if(!input)continue;
    try{
      const base=normalize(input);
      if(!seen.has(base))list.push([name,base]);
      seen.add(base);
    }catch(e){console.warn(name,e.message)}
  }
  return list;
}
$('#routes').onclick=()=>{
  $('#mirror').value=mirror;
  $('#mirrorState').textContent=sources().map(x=>x[0]).join(' → ');
  $('#mirrors').showModal();
};
$('#cancelMirror').onclick=()=>$('#mirrors').close();
$('#mirrorForm').onsubmit=e=>{
  e.preventDefault();
  try{
    const input=$('#mirror').value.trim();
    const next=input?normalize(input):'';
    if(!persist('mirror',next))throw Error('无法保存，请检查本机存储空间');
    mirror=next;
    $('#mirrors').close();
    load();
  }catch(err){$('#mirrorState').textContent=err.message}
};

function validate(d,g,code){
  const rows=d?.players;
  if(!d || !Number.isFinite(stamp(d)) || d.is_demo ||
    (d.game!==g || d.country!==code) ||
    !Array.isArray(rows) || rows.length>(code==='GLOBAL'?50:30) ||
    (d.count!=null && d.count!==rows.length) ||
    !rows.every(p=>p && ['number','string'].includes(typeof p.id) && String(p.id).trim() &&
      typeof p.Name==='string' && p.Name.trim() && (p.Team==null||typeof p.Team==='string') &&
      (code==='GLOBAL'||p.Country===code) &&
      Number.isFinite(p[power]) && p[power]>=0 && p[power]<=100 &&
      Number.isFinite(p.Rating) && p.Rating>0 &&
      axes[g].every(([k])=>p[k]==null || (Number.isFinite(p[k]) && p[k]>=0))) ||
    new Set(rows.map(p=>String(p.id))).size!==rows.length)throw Error('分片格式或地区不符');
  return d;
}
async function getJSON(url,signal,trace){
  const ctrl=new AbortController(), cancel=()=>ctrl.abort();
  signal?.addEventListener('abort',cancel,{once:true});
  const timer=setTimeout(cancel,6000);
  try{
    const res=await fetch(url,{signal:ctrl.signal,cache:'no-store',credentials:'omit',referrerPolicy:'no-referrer'});
    if(trace)trace.status=res.status;
    if(!res.ok)throw Error('HTTP '+res.status);
    return await res.json();
  }catch(err){
    if(ctrl.signal.aborted)throw Error('Timeout (6s)');
    if(err instanceof SyntaxError)throw Error('JSON 解析失败');
    if(err instanceof TypeError)throw Error('Network Error ('+err.message+')');
    throw err;
  }finally{
    clearTimeout(timer);
    signal?.removeEventListener('abort',cancel);
  }
}
function showData(d,label){
  current=d;
  players=d?[...d.players].sort((x,y)=>y[power]-x[power]||y.Rating-x.Rating):[];
  source=(regions[chosen[game]]||fallback[chosen[game]]||chosen[game])+' · '+label+(d?' · '+players.length+' 人':'');
  if($('#cs2Credit'))$('#cs2Credit').hidden=!isCS(game)||!d?.last_match;
  if($('#cs2Credit') && !$('#cs2Credit').hidden){
    $('#matchRange').textContent='比赛覆盖 '+String(d.first_match).slice(0,10)+' 至 '+String(d.last_match).slice(0,10)+' UTC';
  }
  $('#time').textContent='';
  if(d){
    $('#time').append('更新于',document.createElement('br'),
      new Date(d.last_updated).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}));
  }

  render();
}
// IndexedDB 保存完整快照，内存仅保留本次访问过的数据。
const hot=['GLOBAL','CN','KR','JP','US','BR','RU','FR'];
const fallback={...regions};
const codeOK=c=>/^(GLOBAL|[A-Z]{2})$/.test(c);
let csBoard=stored('csMode')==='pro'?'cs2_pro':'cs2';
game=stored('game')==='valorant'?'valorant':csBoard;
for(const g of Object.keys(chosen)){
  const c=stored('country:'+g);
  if(c && codeOK(c))chosen[g]=c;
}
chosen.cs2_pro=chosen.cs2;
function switchMode(next){
  if(!isCS(game)||next===game)return;
  chosen[next]=chosen[game];
  game=csBoard=next;
  persist('csMode',next==='cs2_pro'?'pro':'tier1');
  search.value='';
  window.scrollTo(0,0);
  syncRegions();
  load();
}
for(const btn of document.querySelectorAll('#csMode button')){
  btn.onclick=()=>switchMode(btn.dataset.mode==='pro'?'cs2_pro':'cs2');
}
let meta, indexData, problems={}, cacheWarning='', loading=false;
function report(key,msg){
  problems[key]=msg;
  $('#routeInfo').textContent=[cacheWarning,...Object.values(problems)].filter(Boolean).join(' · ');
}
function unavailable(){
  cacheWarning='本机缓存不可写，重启后可能需要重新联网';
  report('storage','');
}
const database=new Promise(resolve=>{
  try{
    const req=indexedDB.open('esports-radar',1);
    req.onupgradeneeded=()=>req.result.createObjectStore('snapshots');
    req.onsuccess=()=>resolve(req.result);
    req.onerror=req.onblocked=()=>resolve(null);
  }catch{resolve(null)}
});
async function disk(key,data){
  const db=await database;
  if(!db){unavailable();return}
  return new Promise(resolve=>{
    try{
      const tx=db.transaction('snapshots',data?'readwrite':'readonly');
      const store=tx.objectStore('snapshots');
      const req=data?store.put(data,prefix+key):store.get(prefix+key);
      tx.oncomplete=()=>resolve(req.result);
      tx.onabort=()=>{unavailable();resolve()};
    }catch{unavailable();resolve()}
  });
}
function check(key,d){
  if(key==='meta'){
    if(!d?.countries || !d.games || !Number.isFinite(stamp(d)))throw Error('地区清单无效');
    return d;
  }
  const [g,c]=key.split('/');
  if(c!=='search_index')return validate(d,g,c);
  if(d?.game!==g || !Array.isArray(d.players) || d.count!==d.players.length ||
     !d.players.every(p=>p && ['string','number'].includes(typeof p.id) && typeof p.Name==='string' &&
       (p.Team==null||typeof p.Team==='string') && Number.isFinite(p[power])))throw Error('索引格式错误');
  return d;
}
function remember(key,d){
  memory.set(key,d);
  disk(key,d);
  return d;
}
async function local(key){
  if(memory.has(key))return memory.get(key);
  let d=await disk(key);
  try{
    d=check(key,d||JSON.parse(stored(key)));
    if(!memory.has(key))memory.set(key,d);
    return memory.get(key);
  }catch{}
  try{
    d=check(key,await getJSON('data/'+key+'.json'));
    if(!memory.has(key))memory.set(key,d);
    return memory.get(key);
  }catch{return memory.get(key)}
}
function useMeta(d){
  if(!d)return;
  meta=d;
  for(const c of Object.keys(regions))delete regions[c];
  regions.GLOBAL='全球';
  for(const [c,name] of Object.entries(d.countries)){
    if(codeOK(c)&&typeof name==='string'&&name)regions[c]=name;
  }
  syncRegions();
}
// 每次请求独立 URL。CDN 仍可能复用上游缓存，因此还要校验清单和分片版本。
let nonce=0;
async function remote(key,signal,verify){
  const errors=[];
  for(const [name,base] of sources()){
    if(signal.aborted)return;
    const url=new URL(base+'/'+key+'.json');
    url.searchParams.set('t',Date.now());
    if(key==='meta' && url.hostname.endsWith('.jsdelivr.net'))
      url.searchParams.set('cb',(++nonce)+'-'+Math.random().toString(36).slice(2));
    const trace={};
    try{
      const d=check(key,await getJSON(url.href,signal,trace));
      if(signal.aborted)return;
      verify(d);
      return {d,name,errors};
    }catch(e){
      if(signal.aborted)return;
      const http=trace.status==null?'未取得 HTTP 状态码':
        e.message.startsWith('HTTP ')?'':'HTTP '+trace.status;
      errors.push([name,http,e.message,url.href].filter(Boolean).join(' '));
    }
  }
  if(!signal.aborted)throw Error(errors.join(' · '));
}
function shardDiagnostics(errors=[]){
  const box=diagnostics;
  if(!errors.length){box.remove();return}
  $('#routeInfo').after(box);
  box.hidden=!errors.length;
  box.open=false;
  box.querySelector('div').textContent=errors.join('\n');
}
const diagnostics=document.createElement('details');
diagnostics.id='shardDiagnostics';
diagnostics.hidden=true;
diagnostics.innerHTML='<summary>分片已切换线路 · 查看失败地址</summary><div style="white-space:pre-wrap;overflow-wrap:anywhere;padding:12px;font-size:12px"></div>';

// 索引本身没有时间戳，用本游戏的所有分片版本标记索引。
function revision(g,m){
  return JSON.stringify(Object.entries(m?.games?.[g]||{}).sort(([a],[b])=>a.localeCompare(b))
    .map(([c,e])=>[c,e.last_updated,e.count]));
}
async function refreshIndex(g,signal,manifest){
  const key=g+'/search_index', rev=revision(g,manifest);
  if(manifest && indexData?.revision===rev)return;
  try{
    const result=await remote(key,signal,d=>{
      if(g==='cs2_pro' && manifest){
        const ref=manifest.games?.[g]?.GLOBAL;
        if(ref && (!Number.isFinite(stamp(d)) || stamp(d)<Date.parse(ref.last_updated) ||
            (ref.eligible_count!=null && d.count!==ref.eligible_count)))throw Error('职业榜索引版本不符');
      }
      if(!d.count && Object.values(manifest?.games?.[g]||{}).some(e=>e.count>0))throw Error('索引为空');
    });
    if(signal.aborted)return;
    indexData=remember(key,{...result.d,revision:manifest?rev:null});
    if(search.value.trim()||!pk.hidden)render();
  }catch(e){
    if(!signal.aborted)report('index','搜索索引 · '+e.message+(indexData?' · 使用缓存':' · 仅搜已加载选手'));
  }
}
const pending=new Map();
async function shard(g,c,signal,manifest){
  const key=g+'/'+c, entry=manifest?.games?.[g]?.[c];
  const old=await local(key);
  if(signal.aborted)return;
  if(!isCS(g) && entry?.status==='missing')return {d:old,name:old?'暂无该地区数据，显示历史缓存':'暂无该地区数据'};
  if(old && (!isCS(g)||old.players.length>0) && stamp(old)>=Date.parse(entry?.last_updated))return {d:old,name:'本地缓存'};
  if(navigator.onLine===false)return {d:old,name:'离线'};
  if(!pending.has(key)){
    const job=remote(key,signal,d=>{
      if(isCS(g)&&!d.players.length&&(c==='GLOBAL'||entry?.count>0))throw Error('分片意外为空');
      if(stamp(d)<Date.parse(entry?.last_updated)||old&&stamp(d)<stamp(old))throw Error('线路数据版本过旧');
    }).then(result=>{
      if(!signal.aborted)remember(key,result.d);
      return result;
    }).finally(()=>{if(pending.get(key)===job)pending.delete(key)});
    pending.set(key,job);
  }
  return pending.get(key);
}
async function load(){
  request?.abort();
  request=new AbortController();
  pending.clear();
  attempted.clear();
  const signal=request.signal, g=game, c=chosen[g], key=g+'/'+c;
  problems={};
  shardDiagnostics();
  report('reset','');
  loading=true;
  $('#reload').disabled=true;
  indexData=memory.get(g+'/search_index');
  const first=memory.get(key);
  showData(first,first?'本地缓存':'读取中');
  const localMeta=local('meta').then(d=>{if(!signal.aborted)useMeta(d)});
  const localIndex=local(g+'/search_index').then(d=>{
    if(signal.aborted)return;
    indexData=d;
    if(search.value.trim()||!pk.hidden)render();
  });
  const initial=local(key).then(d=>{
    if(!signal.aborted&&d&&d!==first)showData(d,'本地数据');
  });
  try{
    await Promise.all([localMeta,initial]);
    if(signal.aborted)return;
    if(navigator.onLine===false){report('network','当前离线，仅显示本机数据');return}
    let manifest,route='';
    try{
      const result=await remote('meta',signal,d=>{
        const entry=d.games?.[g]?.[c];
        const known=meta?.games?.[g]?.[c];
        const floor=Math.max(Date.parse(known?.last_updated)||0,current?stamp(current):0);
        if(!d.games?.[g] || (meta && stamp(d)<stamp(meta)) ||
           (Date.parse(entry?.last_updated)||0)<floor)throw Error('清单版本过旧');
        if(isCS(g) && (!entry || entry.status==='missing' ||
            !Number.isFinite(Date.parse(entry.last_updated)) || (c==='GLOBAL' && !entry.count)))
          throw Error('清单缺少 '+key);
      });
      if(signal.aborted)return;
      manifest=remember('meta',result.d);
      route=result.name;
      useMeta(manifest);
    }catch(e){
      if(signal.aborted)return;
      report('meta','地区清单 · '+e.message);
    }
    if(signal.aborted)return;
    localIndex.then(()=>{if(!signal.aborted)refreshIndex(g,signal,manifest)});
    if(!manifest&&current&&!isCS(g))return;
    const result=await shard(g,c,signal,manifest);
    if(signal.aborted)return;
    if(isCS(g)){
      shardDiagnostics(result.errors);
      if(!manifest)report('meta','已直接读取分片，清单暂不可用');
    }
    showData(result.d,result.name==='本地缓存'?route+' · 缓存已同步':result.name);
  }catch(e){
    if(!signal.aborted)report('shard',key+'.json · '+e.message+(current?' · 保留上次数据':''));
  }finally{
    if(!signal.aborted){
      loading=false;
      $('#reload').disabled=false;
      if(!current)showData(null,isCS(g)&&problems.shard?'分片获取失败':'暂无该地区数据');
      else if(pk.hidden)emptyState();
    }
  }
}
function emptyState(){
  const empty=$('#empty'), q=search.value.trim();
  empty.hidden=!!$('#list').childElementCount;
  if(!q && game==='cs2' && chosen.cs2!=='GLOBAL' && !players.length &&
     (current?.count===0 || (!loading && meta?.games?.cs2?.[chosen.cs2]?.count===0 &&
       meta.games.cs2[chosen.cs2].status!=='missing'))){
    empty.textContent='当前顶级赛事暂无该地区选手，';
    const btn=document.createElement('button');
    btn.id='toPro';
    btn.textContent='点此切换至全部职业榜查看';
    btn.onclick=()=>switchMode('cs2_pro');
    empty.append(btn);
    return;
  }
  empty.textContent=q?'没有匹配的选手或战队':loading&&!current?'正在读取榜单…':isCS(game)&&problems.shard?'分片获取失败，请查看上方地址及状态码':'暂无该地区数据';
}
function roster(){
  const map=new Map();
  for(const p of indexData?.players||[])map.set(String(p.id),p);
  if(game==='cs2_pro' && indexData?.count && (!current||stamp(indexData)>=stamp(current)))
    return [...map.values()];
  const sets=[...memory.entries()].filter(([key])=>key.startsWith(game+'/')&&!key.endsWith('/search_index'))
    .map(([,d])=>d).sort((x,y)=>stamp(x)-stamp(y));
  for(const d of sets)for(const p of d.players){
    const id=String(p.id);
    const cachedVersion=Date.parse(meta?.games?.[game]?.[d.country]?.last_updated);
    if(indexData?.count && map.has(id) && stamp(d)<cachedVersion && navigator.onLine!==false){
      // 有旧详情时仍可离线对比，同时用索引里的最新核心字段。
      map.set(id,{...p,...map.get(id),needsRefresh:true});
      continue;
    }
    if(!indexData?.count || map.has(id)||d===current)map.set(id,p);
  }
  return [...map.values()].sort((x,y)=>y[power]-x[power]);
}
function match(p,q){
  return [p.Name,p.Team].some(x=>String(x??'').toLowerCase().includes(q));
}
function scope(){
  return indexData?.count?'全局索引 · '+indexData.count+' 人':'仅已加载选手';
}
// 轻量索引不含全部指标。只在展开详情或进入 PK 时补齐，全球榜独有选手也能找到。
const attempted=new Set();
async function hydrate(p){
  const g=game,signal=request.signal, id=String(p.id);
  if(attempted.has(id)||!p.needsRefresh&&axes[g].every(([k])=>Object.hasOwn(p,k)))return;
  attempted.add(id);
  const errors=[];
  for(const c of new Set([p.Country,'GLOBAL'])){
    if(!c||!codeOK(c))continue;
    const key=g+'/'+c;
    let d=await local(key);
    if(signal.aborted)return;
    const has=()=>d?.players.some(row=>String(row.id)===id);
    if(!has() || stamp(d)<Date.parse(meta?.games?.[g]?.[c]?.last_updated)){
      try{d=(await shard(g,c,signal,meta))?.d||d}catch(e){errors.push(e.message)}
    }
    if(signal.aborted)return;
    if(has()){
      if(stamp(d)<Date.parse(meta?.games?.[g]?.[c]?.last_updated))
        report('detail','详情更新失败，部分指标暂缺');
      render();return;
    }
  }
  report('detail','部分详情暂不可用 · '+(errors[0]||'未找到对应分片'));
}

function updatePool(){
  pool=roster();
  $('#pkScope').textContent=scope()+' · 点击左右两侧更换选手';
  $('#pkEmpty').hidden=pool.length>=2;
  $('#duel').hidden=pool.length<2;
  if(pool.length<2){$('#picker').close();return}
  const ids=selected[game];
  for(const [i,el] of [a,b].entries()){
    const available=p=>String(p.id)!==ids[1-i];
    const p=pool.find(p=>String(p.id)===ids[i]&&available(p))||pool.find(available)||pool[0];
    ids[i]=String(p.id);
    el.innerHTML='<span>'+esc(p.Name)+'</span><small>'+esc(p.Team)+' · '+esc(regionName(p))+' ▾</small>';
    el.setAttribute('aria-label',(i?'右':'左')+'侧选手 '+p.Name+'，点击更换');
  }
  if($('#picker').open)matches();
  draw();
  for(const id of ids)hydrate(pool.find(p=>String(p.id)===id));
}
function matches(){
  const q=$('#filter').value.trim().toLowerCase(), out=$('#results');
  out.replaceChildren();
  for(const p of pool){
    if(!match(p,q))continue;
    const btn=document.createElement('button'), id=String(p.id);
    btn.disabled=id===selected[game][1-side];
    btn.innerHTML='<span>'+esc(p.Name)+'<br><small>'+esc(p.Team)+' · '+esc(regionName(p))+'</small></span><b>'+
      (btn.disabled?'对手':value(p,power))+'</b>';
    btn.onclick=()=>{
      selected[game][side]=id;
      $('#picker').close();
      updatePool();
    };
    out.append(btn);
  }
  if(!out.childElementCount)out.textContent='未找到匹配选手 · '+scope();
  out.scrollTop=0;
}
[a,b].forEach((el,i)=>el.onclick=()=>{
  side=i;
  $('#pickTitle').textContent=i?'选择右侧选手':'选择左侧选手';
  $('#filter').value='';
  matches();
  $('#picker').showModal();
  $('#filter').focus();
});
$('#closePicker').onclick=()=>$('#picker').close();
$('#filter').oninput=matches;
function render(){
  $('#board').hidden=!pk.hidden;
  $('#regions').hidden=!pk.hidden;
  const capsule=$('#csMode');
  if(capsule){
    capsule.hidden=!pk.hidden||!isCS(game);
    for(const btn of capsule.children)
      btn.setAttribute('aria-pressed',String((btn.dataset.mode==='pro')===(game==='cs2_pro')));
  }
  const total=meta?.games?.[game]?.GLOBAL?.eligible_count;
  $('#status').textContent=source+(isCS(game)&&total?' · 全库 '+total+' 人':'');
  if(pk.hidden)rankList();else updatePool();
}
function syncRegions(){
  const bar=$('#regions'), more=$('#regionOptions'), active=chosen[game];
  const pos=bar.scrollLeft;
  bar.replaceChildren();
  more.replaceChildren();
  function add(parent,c){
    const btn=document.createElement('button');
    btn.textContent=regions[c]||fallback[c]||c;
    btn.dataset.code=c;
    btn.setAttribute('aria-pressed',String(c===active));
    btn.onclick=()=>{
      $('#regionDialog').close();
      if(chosen[game]===c)return;
      chosen[game]=c;
      persist('country:'+(isCS(game)?'cs2':game),c);
      if(isCS(game))chosen.cs2=chosen.cs2_pro=c;
      search.value='';
      syncRegions();
      window.scrollTo(0,0);
      load();
    };
    parent.append(btn);
  }
  for(const c of hot)add(bar,c);
  if(!hot.includes(active))add(bar,active);
  for(const c of Object.keys(regions))add(more,c);
  const btn=document.createElement('button');
  btn.textContent='更多 ▼';
  btn.className='more';
  btn.onclick=()=>$('#regionDialog').showModal();
  bar.append(btn);
  bar.scrollLeft=pos;
  const target=bar.querySelector('[aria-pressed=true]');
  if(target && pk.hidden){
    const rect=target.getBoundingClientRect(), box=bar.getBoundingClientRect();
    if(rect.left<box.left||rect.right>box.right-btn.offsetWidth)bar.scrollLeft+=rect.left-box.left;
  }
}
$('#closeRegions').onclick=()=>$('#regionDialog').close();

function press(group,index){
  group.forEach((el,i)=>el.setAttribute('aria-pressed',String(i===index)));
  window.scrollTo(0,0);
}
games.forEach((el,i)=>el.onclick=()=>{
  const next=i?'valorant':csBoard;
  if(game===next)return;
  game=next;
  persist('game',i?'valorant':'cs2');
  search.value='';
  press(games,i);
  syncRegions();
  load();
});
tabs.forEach((el,i)=>el.onclick=()=>{
  press(tabs,i);
  pk.hidden=!i;
  $('h1').textContent=el.textContent.trim();
  render();
  syncRegions();
});
search.oninput=rankList;
$('#reload').onclick=load;
window.addEventListener('resize',()=>{if(!pk.hidden)chart?.resize()});
press(games,game==='valorant'?1:0);
syncRegions();
load();
window.addEventListener('online',load);

// APK 内的版本号在构建时写死。远端版本清单不能改变当前安装版本。
const updateDialog = $('#updater');
const download = $('#downloadUpdate');
const repo = new URL(raw).pathname.split('/').slice(1,3).join('/');
$('#installed').textContent = APP_VERSION ? '电竞雷达 · v'+APP_VERSION : '电竞雷达 · 预览版';
$('#closeUpdate').onclick = () => updateDialog.close();

async function readVersion(base){
  const info = await getJSON(base.replace(/\/data$/, '/version.json')+'?t='+Date.now());
  const v=info.version;
  if(!Number.isSafeInteger(v)||v<0||typeof info.update_log!=='string')throw Error('无效版本信息');
  const expected='https://github.com/'+repo+'/releases/download/v'+v+'/app-debug.apk';
  if(v && info.download_url!==expected)throw Error('下载地址与仓库不符');
  return info;
}

$('#checkUpdate').onclick = async function(){
  this.disabled = true;
  download.hidden = true;
  download.removeAttribute('href');
  $('#updateVersion').textContent = $('#installed').textContent;
  $('#updateTitle').textContent = '正在检查更新';
  $('#notes').textContent = '正在查询发布版本…';
  updateDialog.showModal();
  try{
    // 同时核对 Raw，避免 CDN 缓存旧版时漏报。
    const routes=sources();
    const attempts = await Promise.allSettled(routes.map(([,base])=>readVersion(base)));
    const valid = attempts.filter(r=>r.status==='fulfilled').map(r=>r.value);
    const errors = attempts.map((r,i)=>r.status==='rejected' ?
      routes[i][0]+' '+r.reason.message:'').filter(Boolean).join(' · ');
    if(!valid.length) throw Error(errors);
    const latest = valid.sort((x,y)=>y.version-x.version)[0];
    if(latest.version>APP_VERSION){
      $('#updateTitle').textContent = '发现新版本 v'+latest.version;
      $('#notes').textContent = (latest.update_log || '常规更新')+'\n\n下载完成后，请打开 APK 确认安装。';
      download.href = latest.download_url;
      download.hidden = false;
    }else{
      $('#updateTitle').textContent = !latest.version?'尚未发布版本':errors?'暂未发现新版':'已是最新版本';
      $('#notes').textContent = errors || '当前无需更新。';
    }
  }catch(e){
    $('#updateTitle').textContent = '检查更新失败';
    $('#notes').textContent = e.message;
  }finally{this.disabled = false}
};
