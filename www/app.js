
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
        <span class="rank">${String(i+1).padStart(2,'0')}</span>
        <div class="flex-1 min-w-0"><div class="name truncate">${esc(p.Name)}</div><small class="block truncate">${esc(p.Team)}</small></div>
        <div class="flex-1 min-w-0"><div class="name truncate">${esc(p.Name)}</div><small class="block truncate">${esc(p.Team)} · ${esc(regionName(p))}</small></div>
        <div class="text-right"><div class="score">${value(p,power)}</div><small>POWER</small></div>
function draw(){
  if(pk.hidden || !players.length) return;
  const pair = [a,b].map(el=>players[el.selectedIndex]);
  for(const el of [a,b]) for(const opt of el.options)
    opt.disabled = opt.value === (el===a?b:a).value;
  if(pk.hidden || pool.length<2) return;
  const pair = selected[game].map(id=>pool.find(p=>String(p.id)===id));
  const dims = axes[game];
