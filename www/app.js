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
    ['Rating','综合',.6,1.55],['Impact','影响力',.5,1.8],['ADR','伤害',45,110],
    ['KPR','火力',.35,1],['DPR','生存',.9,.4],['KAST','团队贡献',50,90]
  ],
  valorant: [
    ['Rating','综合',.6,1.6],['ACS','火力',120,340],['ADR','伤害',80,220],
    ['K/D','击杀比',.5,1.9],['HS%','爆头率',5,50],['KAST','团队贡献',50,90]
  ]
};
let game = 'cs2', players = [], chart, serial = 0, source = '';
const esc = text => String(text).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const value = (p,k) => !Number.isFinite(p[k]) ? '--' : p[k].toFixed(['ACS','ADR','KAST','HS%'].includes(k)?1:2) +
  (['KAST','HS%'].includes(k)?'%':'');
const pct = (v,min,max) => Math.min(100,Math.max(0,100*(v-min)/(max-min)));
function rankList(){
  const q = search.value.trim().toLowerCase();
  $('#list').innerHTML = players.map((p,i)=>{
    if(![p.Name,p.Team].some(x=>x.toLowerCase().includes(q))) return '';
    const metrics = axes[game];
    return `<details><summary>
      <div class="flex items-center gap-2">
        <span class="rank">${String(i+1).padStart(2,'0')}</span>
        <div class="flex-1 min-w-0"><div class="name truncate">${esc(p.Name)}</div><small class="block truncate">${esc(p.Team)} · ${esc(regionName(p))}</small></div>
        <div class="text-right"><div class="score">${value(p,power)}</div><small>POWER</small></div>
      </div>
      <div class="track"><i style="width:${p[power]}%"></i></div>
      <div class="stats">${metrics.slice(0,3).map(([k])=>`<span><small>${k}</small>${value(p,k)}</span>`).join('')}
      <svg viewBox="0 0 24 24"><path d="m5 9 7 7 7-7"/></svg></div>
    </summary><div class="extra grid grid-cols-3 gap-3 text-center">
      ${metrics.map(([k,title])=>`<div><small>${k} · ${title}</small><div>${value(p,k)}</div></div>`).join('')}
    </div></details>`;
  }).join('') || (players.length?'<p class="text-center py-8">没有匹配的选手或战队</p>':'');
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
  }).join('')+'<small>条长按同项较大值折算，彩色数字表示占优。'+(game==='cs2'?'DPR 越低越好。':'')+'</small>';
  $('#hint').textContent = '各维度按评分区间折算，越靠外越强。团队贡献参考 KAST。'+
    (game==='cs2'?'生存按 DPR 反向计算。':'');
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
const selected = {cs2:[],valorant:[]};
let pool=[], side=0, request, current=null;
const regionName = p => regions[p.Country] || p.Country || '未标注';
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

function validate(d,g,code,legacy=false,demo=false){
  const rows=d?.players;
  if(!d || !Number.isFinite(stamp(d)) || !!d.is_demo!==demo ||
    (!legacy && (d.game!==g || d.country!==code)) ||
    !Array.isArray(rows) || (!rows.length && (code==='GLOBAL'||d.count!==0)) || rows.length>(code==='GLOBAL'?50:30) ||
    (d.count!=null && d.count!==rows.length) ||
    !rows.every(p=>p && ['number','string'].includes(typeof p.id) && String(p.id).trim() &&
      typeof p.Name==='string' && p.Name.trim() && typeof p.Team==='string' &&
      (code==='GLOBAL'||p.Country===code) &&
      Number.isFinite(p[power]) && p[power]>=0 && p[power]<=100 &&
      Number.isFinite(p.Rating) && p.Rating>0 &&
      axes[g].every(([k])=>p[k]===null || (Number.isFinite(p[k]) && p[k]>=0))) ||
    new Set(rows.map(p=>String(p.id))).size!==rows.length)throw Error('分片格式或地区不符');
  return d;
}
function cached(g,c){
  const key=g+'/'+c;
  if(memory.has(key))return memory.get(key);
  const text=stored(key);
  if(!text)return null;
  try{
    const d=validate(JSON.parse(text),g,c);
    memory.set(key,d);
    return d;
  }catch{return null}
}
async function getJSON(url,signal){
  const ctrl=new AbortController(), cancel=()=>ctrl.abort();
  signal?.addEventListener('abort',cancel,{once:true});
  const timer=setTimeout(cancel,6000);
  try{
    const res=await fetch(url,{signal:ctrl.signal,cache:'no-store',credentials:'omit',referrerPolicy:'no-referrer'});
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
  $('#empty').hidden=!d || d.players.length>0;
  if(!$('#empty').hidden)$('#empty').textContent='本期没有符合条件的选手。';
  players=d?[...d.players].sort((x,y)=>y[power]-x[power]||y.Rating-x.Rating):[];
  source=regions[chosen[game]]+' · '+label+(d?' · '+players.length+' 人':'');
  $('#time').textContent='';
  if(d){
    $('#time').append(d.is_demo?'样本生成':'更新于',document.createElement('br'),
      new Date(d.last_updated).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}));
  }
  $('#status').classList.toggle('orange',!!d?.is_demo);
  render();
}
async function load(){
  request?.abort();
  request=new AbortController();
  const signal=request.signal, id=++serial, g=game, code=chosen[g];
  const key=g+'/'+code, previous=cached(g,code), errors=[];
  const note=msg=>$('#routeInfo').textContent=[...errors,msg].filter(Boolean).join(' · ');
  $('#reload').disabled=true;
  $('#empty').hidden=true;
  note('');
  showData(previous,previous?'缓存 · 正在刷新':'正在加载');
  try{
    if(navigator.onLine!==false){
      for(const [name,base] of sources()){
        note('正在连接 '+name);
        let d;
        try{
          const data=await getJSON(base+'/'+key+'.json?t='+Date.now(),signal);
          if(id!==serial)return;
          d=validate(data,g,code);
          if(previous && stamp(d)<stamp(previous))throw Error('版本早于缓存');
        }catch(e){
          if(id!==serial)return;
          errors.push(name+' '+e.message);
          continue;
        }
        memory.set(key,d);
        if(!persist(key,JSON.stringify(d)))errors.push('存储空间不足，仅本次可用');
        showData(d,name);
        note('');
        return;
      }
    }else errors.push('网络离线');
    if(previous){
      showData(previous,'本地缓存');
      note('保留上次成功数据');
      return;
    }
    const local=[['data/'+key+'.json',false,false]];
    if(code==='GLOBAL'){
      local.push(['data/'+g+'_players.json',true,false]);
      if(g==='cs2')local.push(['data/cs2_demo.json',true,true]);
    }
    for(const [path,legacy,demo] of local){
      let d;
      try{
        d=validate(await getJSON(path,signal),g,code,legacy,demo);
      }catch(e){
        if(id!==serial)return;
        if(!e.message.includes('404'))errors.push('内置 '+e.message);
        continue;
      }
      if(id!==serial)return;
      if(!legacy)memory.set(key,d);
      showData(d,demo?'模拟数据':'内置数据');
      note('');
      return;
    }
    showData(null,'暂无数据');
    $('#empty').textContent='当前榜单暂不可用，请切换地区或稍后刷新。';
    $('#empty').hidden=false;
    note('');
  }finally{
    if(id===serial)$('#reload').disabled=false;
  }
}
function updatePool(){
  const unique=new Map();
  const sets=Object.keys(regions).map(c=>cached(game,c)).filter(Boolean);
  if(current && !current.is_demo)sets.push(current);
  for(const d of sets.sort((x,y)=>stamp(x)-stamp(y))){
    for(const p of d.players)unique.set(String(p.id),p);
  }
  pool=[...unique.values()].sort((x,y)=>y[power]-x[power]);
  const demo=!pool.length && current?.is_demo;
  if(demo)pool=players;
  $('#pkScope').textContent=(demo?'模拟选手':'已加载 '+pool.length+' 名选手')+' · 点击任意一侧搜索选手或战队';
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
}
function matches(){
  const q=$('#filter').value.trim().toLowerCase(), out=$('#results');
  out.replaceChildren();
  for(const p of pool){
    if(![p.Name,p.Team].some(v=>v.toLowerCase().includes(q)))continue;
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
  if(!out.childElementCount)out.textContent='未找到匹配选手，可先去战力榜加载其他地区。';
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
  $('#status').textContent=source;
  if(pk.hidden)rankList();else updatePool();
}
function syncRegions(){
  for(const button of $('#regions').children){
    const active=button.dataset.code===chosen[game];
    button.setAttribute('aria-pressed',String(active));
    if(active && pk.hidden)button.scrollIntoView({block:'nearest',inline:'nearest'});
  }
}
for(const [code,name] of Object.entries(regions)){
  const btn=document.createElement('button');
  btn.textContent=name;
  btn.dataset.code=code;
  btn.onclick=()=>{
    if(chosen[game]===code)return;
    chosen[game]=code;
    search.value='';
    syncRegions();
    window.scrollTo(0,0);
    load();
  };
  $('#regions').append(btn);
}
function press(group,index){
  group.forEach((el,i)=>el.setAttribute('aria-pressed',String(i===index)));
  window.scrollTo(0,0);
}
games.forEach((el,i)=>el.onclick=()=>{
  const next=i?'valorant':'cs2';
  if(game===next)return;
  game=next;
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
syncRegions();
load();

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
