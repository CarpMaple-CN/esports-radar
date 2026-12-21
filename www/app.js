'use strict';
const APP_VERSION = 0;
// 保留空占位符供 Actions 注入。未打包时使用当前公开仓库。
const GITHUB_RAW_JSON_URL = '';
const raw = GITHUB_RAW_JSON_URL || 'https://raw.githubusercontent.com/CarpMaple-CN/esports-radar/main/www/data';
const cdn = raw.replace(/^https:\/\/raw\.githubusercontent\.com\/([^/]+\/[^/]+)\/(?:refs\/heads\/)?/, 'https://cdn.jsdelivr.net/gh/$1@');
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
const value = (p,k) => p[k].toFixed(['ACS','ADR','KAST','HS%'].includes(k)?1:2) +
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
        <div class="flex-1 min-w-0"><div class="name truncate">${esc(p.Name)}</div><small class="block truncate">${esc(p.Team)}</small></div>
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
  if(pk.hidden || !players.length) return;
  const pair = [a,b].map(el=>players[el.selectedIndex]);
  for(const el of [a,b]) for(const opt of el.options)
    opt.disabled = opt.value === (el===a?b:a).value;
  const dims = axes[game];
  $('#compare').innerHTML = [[power],...dims].map(([k])=>{
    const [x,y] = pair.map(p=>p[k]);
    const side = j=>{
      const v = pair[j][k], best = k==='DPR'?Math.min(x,y):Math.max(x,y);
      return `<div class="${j?'right':'left'}"><b class="${v===best&&x!==y?(j?'orange':'cyan'):''}">${value(pair[j],k)}</b>
        <div class="bar"><i style="width:${100*v/(Math.max(x,y)||1)}%"></i></div></div>`;
    };
    return `<div class="row">${side(0)}<small>${k===power?'战力值':k==='DPR'?'DPR ↓':k}</small>${side(1)}</div>`;
  }).join('')+'<small>条长按同项较大值折算，彩色数字表示占优。'+(game==='cs2'?'DPR 越低越好。':'')+'</small>';
  $('#hint').textContent = '各维度按评分区间折算，越靠外越强。团队贡献参考 KAST。'+
    (game==='cs2'?'生存按 DPR 反向计算。':'');
  if(!window.echarts){ $('#chart').textContent='图表加载失败，请查看下方指标'; return; }
  chart ??= echarts.init($('#chart'),null,{renderer:'svg'});
  chart.resize();
  chart.setOption({
    animation:false,color:['#49f5df','#ff994f'],
    radar:{indicator:dims.map(([,name])=>({name,max:100})),radius:'63%',splitNumber:4,
      axisName:{color:'#d7dee7',fontSize:12},axisNameGap:9,
      axisLine:{lineStyle:{color:'#414a54'}},splitLine:{lineStyle:{color:'#39414c'}},
      splitArea:{areaStyle:{color:['#202630','#181e26']}}},
    series:[{type:'radar',symbolSize:5,areaStyle:{opacity:.18},
      data:pair.map(p=>({name:p.Name,value:dims.map(([k,,lo,hi])=>pct(p[k],lo,hi))}))}]
  },true);
}
function render(){
  $('#board').hidden = !pk.hidden;
  pk.style.display = players.length && !pk.hidden?'block':'none';
  $('#status').textContent = source;
  rankList();
  draw();
}
function options(){
  const previous = [a.value,b.value];
  for(const [i,el] of [a,b].entries()){
    el.replaceChildren(...players.map(p=>new Option(p.Name+' · '+p.Team,p.id)));
    el.value = previous[i];
    if(el.selectedIndex<0 || (i && a.value===b.value)) el.selectedIndex = i && a.selectedIndex===0?1:0;
  }
}
async function read(url,g,online){
  const controller = new AbortController();
  const timer = setTimeout(()=>controller.abort(),8000);
  try{
    const res = await fetch(online ? url+'?t='+Date.now() : url,
      {signal:controller.signal,cache:'no-store'});
    if(!res.ok) throw Error('HTTP '+res.status);
    const d = await res.json(), rows = d.players;
    if(!Number.isFinite(Date.parse(d.last_updated)) || (online && d.is_demo) ||
      !Array.isArray(rows) || rows.length < 2 ||
      !rows.every(p=>p.id!=null && typeof p.Name==='string' && typeof p.Team==='string' &&
        Number.isFinite(p[power]) && p[power]>=0 && p[power]<=100 &&
        axes[g].every(([k])=>Number.isFinite(p[k]) && p[k]>=0)) ||
      new Set(rows.map(p=>String(p.id))).size!==rows.length) throw Error('数据格式不完整');
    return d;
  }catch(e){
    if(controller.signal.aborted) throw Error('Timeout (8s)');
    if(e instanceof SyntaxError) throw Error('JSON 解析失败');
    if(e instanceof TypeError) throw Error('Network Error ('+e.message+')');
    throw e;
  }finally{clearTimeout(timer)}
}
async function load(){
  const id = ++serial, g = game, file = g+'_players.json';
  const errors = [];
  const paths = [[cdn+'/'+file,'jsDelivr',true],[raw+'/'+file,'Raw',true],
    ['data/'+file,'内置',false]];
  if(g==='cs2') paths.push(['data/cs2_demo.json','演示']);
  $('#reload').disabled = true;
  source = '正在刷新…';
  render();
  let loaded = false;
  for(const [url,kind,online] of paths){
    let d;
    $('#status').textContent = [...errors,'正在读取 '+kind+'…'].join(' · ');
    try{ d = await read(url,g,online); }
    catch(e){
      if(id!==serial)return;
      console.warn(url,e);
      errors.push(kind+' '+e.message);
      if(errors.length===2 && errors.every(x=>x.endsWith('HTTP 404')))
        errors.unshift((g==='cs2'?'CS2':'Valorant')+' 正式数据未找到');
      continue;
    }
    if(id!==serial)return;
    players = d.players.sort((x,y)=>y[power]-x[power] || y.Rating-x.Rating);
    const demo = d.is_demo || kind==='演示';
    const label = demo?'模拟数据':kind+'数据';
    loaded = true;
    source = [...errors,label].join(' · ')+' · '+players.length+' 人'+
      (demo?'':(' · 近 '+Number(d.period_days||90)+' 天'));
    $('#status').classList.toggle('orange',!!demo || errors.length>0);
    $('#time').innerHTML = (demo?'样本生成':'更新于')+'<br>'+new Date(d.last_updated).toLocaleString('zh-CN',
      {month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
    options();
    break;
  }
  if(!loaded)source = [...errors,players.length?'刷新失败，保留当前数据':'无法读取数据，请重试'].join(' · ');
  $('#reload').disabled = false;
  render();
}
function press(group,index){
  group.forEach((el,i)=>el.setAttribute('aria-pressed',String(i===index)));
  window.scrollTo(0,0);
}
games.forEach((el,i)=>el.onclick=()=>{
  const next = i?'valorant':'cs2';
  if(game===next)return;
  game=next; players=[]; search.value=''; $('#time').textContent='';
  press(games,i); load();
});
tabs.forEach((el,i)=>el.onclick=()=>{
  press(tabs,i); pk.hidden = !i;
  $('h1').textContent=el.textContent.trim(); render();
});
a.onchange=b.onchange=draw;
search.oninput=rankList;
$('#reload').onclick=load;
window.addEventListener('resize',()=>{if(!pk.hidden)chart?.resize()});
load();

// APK 内的版本号在构建时写死。远端版本清单不能改变当前安装版本。
const updateDialog = $('#updater');
const download = $('#downloadUpdate');
const repo = new URL(raw).pathname.split('/').slice(1,3).join('/');
$('#installed').textContent = APP_VERSION ? '电竞雷达 · v'+APP_VERSION : '电竞雷达 · 预览版';
$('#closeUpdate').onclick = () => updateDialog.close();

async function readVersion(base){
  const controller = new AbortController();
  const timer = setTimeout(()=>controller.abort(),8000);
  try{
    const url = base.replace(/\/data$/, '/version.json')+'?t='+Date.now();
    const res = await fetch(url,{cache:'no-store',signal:controller.signal});
    if(!res.ok) throw Error('HTTP '+res.status);
    const info = await res.json();
    const v = info.version;
    if(!Number.isSafeInteger(v) || v<0 || typeof info.update_log!=='string')
      throw Error('无效版本信息');
    const expected = 'https://github.com/'+repo+'/releases/download/v'+v+'/app-debug.apk';
    if(v && info.download_url!==expected) throw Error('下载地址与仓库不符');
    return info;
  }catch(e){
    if(controller.signal.aborted) throw Error('Timeout (8s)');
    throw e;
  }finally{clearTimeout(timer)}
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
    const attempts = await Promise.allSettled([readVersion(cdn),readVersion(raw)]);
    const valid = attempts.filter(r=>r.status==='fulfilled').map(r=>r.value);
    const errors = attempts.map((r,i)=>r.status==='rejected' ?
      (i?'Raw':'jsDelivr')+' '+r.reason.message:'').filter(Boolean).join(' · ');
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
