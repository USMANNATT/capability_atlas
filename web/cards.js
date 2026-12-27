'use strict';
const $ = selector => document.querySelector(selector);
const esc = v => String(v ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = new Intl.NumberFormat('en-US',{maximumFractionDigits:2,roundingMode:'trunc',useGrouping:false});
const num = n => fmt.format(n);
const pill = (s,c='') => `<span class="pill ${c}">${esc(s)}</span>`;
const age = t => {
  const mins=Math.max(0, Math.floor((Date.now()-Date.parse(t))/60000));
  return mins<1?'just now':mins<60?mins+' min ago':mins<1440?Math.floor(mins/60)+' h ago':Math.floor(mins/1440)+' d ago';
};
const score = p => p ? num(p.value)+(p.unit==='%'?'%':' '+esc(p.unit)) : 'none';
const card = (title,caption,body,note='') => `<section class="card"><h2>${esc(title)}</h2>
  <p>${caption}</p>${body}${note?'<p class="note">'+esc(note)+'</p>':''}</section>`;
function link(url,title='Open source ↗'){
  return /^https?:\/\//i.test(url)?`<a target="_blank" rel="noopener" href="${esc(url)}">${esc(title)}</a>`:'No source link';
}

function timeline(families){
  const lines=families.filter(f=>f.timeline.length>=2);
  if(!lines.length)return '<p>Not enough evidence yet. Two dated quarters are needed.</p>';
  const points=lines.flatMap(f=>f.timeline);
  const quarters=[...new Set(points.map(p=>p.quarter))].sort();
  const values=points.map(p=>p.value);
  const low=Math.floor(Math.min(...values)/10)*10, high=Math.max(low+10,Math.ceil(Math.max(...values)/10)*10);
  const w=innerWidth<560?320:530, right=w-91;
  const x=q=>45+(right-45)*quarters.indexOf(q)/(quarters.length-1);
  const y=v=>18+180*(high-v)/(high-low);
  const labels=lines.map(f=>({f,end:f.timeline.at(-1)})).sort((a,b)=>b.end.value-a.end.value);
  let last=-10;
  let svg='';
  const step=Math.ceil((high-low)/50)*10;
  for(let v=low;v<=high;v+=step){
    svg+=`<path d="M45 ${y(v)}H${right}" stroke="#d5dce6"/><text x="39" y="${y(v)+4}" text-anchor="end">${v}</text>`;
  }
  const stride=Math.ceil((quarters.length-1)/(w===320?2:5));
  quarters.forEach((q,i)=>{
    if(i===quarters.length-1 || (i%stride===0 && quarters.length-1-i>=stride))
      svg+=`<text x="${x(q)}" y="223" text-anchor="middle">${esc(q)}</text>`;
  });
  labels.forEach(({f,end},i)=>{
    last=Math.min(197-19*(labels.length-1-i),Math.max(last+19,y(end.value)));
    const color=esc(f.color);
    svg+=`<polyline fill="none" stroke="${color}" stroke-width="3" stroke-dasharray="${esc(f.dash)}"
      points="${f.timeline.map(p=>x(p.quarter)+','+y(p.value)).join(' ')}"/>
      <path stroke="${color}" fill="none" d="M${x(end.quarter)} ${y(end.value)}L${right+9} ${last}"/>
      <text x="${right+12}" y="${last+4}" fill="${color}" font-weight="600">${esc(f.name)}</text>`;
  });
  const description=lines.map(f=>f.name+': '+f.timeline.map(p=>p.quarter+' '+p.value).join(', ')).join('; ');
  return `<svg viewBox="0 0 ${w} 235" role="img" aria-label="${esc(description)}">${svg}</svg>`;
}

let data, selected, wanted, active=false;
function scoreDetail(f,benchmark,records){
  const result=f.independent;
  const ref=records.find(r=>!r.historical && r.tier==='independent' &&
    result?.record_ids.includes(r.record_id) && r.value===result.value && r.date===result.date);
  const field=(label,value)=>`<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`;
  return `<h2>Behind this score</h2><p>Select a model to see where its result came from.</p>
    <div class="spotlight"><div><strong>${esc(f.name+' '+f.version)}</strong><small>${esc(f.company)}</small></div>
    <b>${score(result)}</b></div>
    <dl>${field('Benchmark',benchmark.name)}${field('Metric',benchmark.metric.replaceAll('_',' '))}
    ${ref?field('Source',ref.source)+field('Review status',ref.review_status):''}
    ${result?.date?field('Evaluated',result.date.slice(0,10)):''}</dl>
    ${ref?link(ref.url,'Open original source ↗'):'<p>Not enough evidence yet for this test.</p>'}
    <a class="all-sources" href="#sources">All evidence ↓</a>`;
}

function sourceList(){
  const f=data.families.find(f=>f.id===selected);
  if(!f)return;
  if($("#detail"))$("#detail").innerHTML=scoreDetail(f,data.domain.benchmark,data.sources[f.id]);
  const sources=data.sources[f.id].map(s=>`<div class="src">
    ${pill(s.tier,s.tier==='vendor'?'gold':'blue')}
    <span>${esc(s.title)} · ${esc(s.source)} ${s.historical?'(timeline history)':''}
    <small>${esc(s.benchmark || 'Benchmark unknown')} · ${esc(s.scorer || 'Scorer unknown')}:
    ${esc(s.raw_value ?? 'none')} ${s.other_scorer?esc(s.other_scorer.name)+': '+esc(s.other_scorer.value??'none'):''}
    · Split: ${esc(s.split||'unknown')} · Record ${esc(s.record_id)}</small></span>
    ${esc(s.date?.slice(0,10)||'Date unknown')} ${pill(s.review_status)} ${link(s.url)}</div>`).join('');
  $('#sources').innerHTML=card('Sources behind the '+f.name+' result',
    esc(f.company+' · '+f.name+' '+f.version)+' · Original scorer values before unit conversion.',sources);
  document.querySelectorAll('[data-id]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.id===selected)));
}

function render(d){
  data=d;
  const {families,tiles,domain,insights,summary}=d, b=domain.benchmark;
  if(!families.some(f=>f.id===selected))selected=families[0]?.id;
  const focusedDomain=document.activeElement?.dataset.domain;
  $('nav').innerHTML=d.domains.map(x=>`<button data-domain="${esc(x.slug)}" aria-pressed="${x.slug===domain.slug}">${esc(x.name)}</button>`).join('');
  if(focusedDomain)[...document.querySelectorAll('nav button')].find(b=>b.dataset.domain===focusedDomain)?.focus({preventScroll:true});
  $('#live').className='pill '+(d.includes_demo_data?'gold':'green');
  $('#live').textContent=(d.includes_demo_data?'Includes demo data':'Live data')+' · Updated '+new Date(d.generated_at).toLocaleString();
  const tile=(v,t,s)=>`<section class="card"><strong>${v}</strong><b>${t}</b><p>${s}</p></section>`;
  const clock=t=>`<time datetime="${esc(t)}">${age(t)}</time>`;
  let html='<div class="grid tiles">'+tile(tiles.families,'Model families compared','One featured model per family')+
    tile(tiles.records,'Evaluation records','Featured models, all scorers')+
    tile(tiles.independent_sources,'Independent sources','Distinct source feeds')+
    tile(clock(tiles.last_checked),'Last checked','Results last changed '+clock(tiles.last_changed))+'</div>';
  const max=['percent','proportion'].includes(b.unit)?100:Math.max(0,...families.flatMap(f=>[f.vendor?.value??0,f.independent?.value??0]));
  const bar=(p,c='')=>p?`<span class="track"><i class="${c}" style="width:${max?p.value/max*100:0}%"></i></span>`:'<span class="track empty"></span>';
  const rows=(cls,body)=>families.map(f=>`<button class="row ${cls}" data-id="${esc(f.id)}"><span>${esc(f.name)}<small>${esc(f.version)}</small></span>${body(f)}</button>`).join('');
  const charts=families.some(f=>f.vendor||f.independent);
  if(!charts)html+='<section class="card"><h2>No results yet for this field</h2><p>Not enough evidence yet.</p></section>';
  else{
    const rank=rows('',f=>bar(f.independent)+'<span class="val">'+score(f.independent)+'</span>');
    const pair=rows('pair',f=>`<span class="stack">${bar(f.vendor,'vendor')}${bar(f.independent)}</span>
      <span class="stack val"><span>${score(f.vendor)}</span><span>${score(f.independent)}</span></span>
      ${pill(f.gap_points==null?'n/a':(f.gap_points>0?'+':'')+num(f.gap_points)+' pp')}`);
    const most=Math.max(...families.map(f=>f.evidence.records),1);
    const evidence=rows('evidence',f=>`<span class="track"><i style="background:#0a897a;width:${100*f.evidence.records/most}%"></i></span>
      <span>${pill(f.evidence.records+' · '+f.evidence.label,f.evidence.label==='good'?'green':'gold')}
      <small>${f.evidence.sources} ${f.evidence.sources===1?'source':'sources'}</small></span>`);
    html+='<div class="grid">'+card('Which models scored best?',esc(b.name+' · '+b.metric+'. '+b.description+' '+(b.higher_is_better?'Higher':'Lower')+' is better.'),rank,insights.ranking)+
      (families.some(f=>f.vendor)?card('What the makers say, and what tests show',pill('Company report','gold')+' '+pill('Independent test','blue')+' Gap in percentage points.',pair,insights.gap):'<section class="card" aria-live="polite" id="detail"></section>')+
      card('How have scores changed over time?',esc('Running independent best across family versions · '+b.name+' ('+(['proportion','percent'].includes(b.unit)?'%':b.unit)+')'),timeline(families),insights.timeline)+
      card('How much evidence is behind each result?','Featured model records, including other scorers.',evidence,'Record counts describe coverage, not reliability.')+'</div>';
  }
  if(summary && (summary.source==='ai'||summary.text!==insights.ranking))html+='<aside class="card">'+(summary.source==='ai'?pill('AI-written','blue')+' ':'')+esc(summary.text)+'</aside>';
  const topics=d.trending.map(t=>`<details><summary>${esc(t.topic)} · ${t.current} vs ${t.previous}
    ${pill(t.is_new?'new':(t.change_pct>0?'+':'')+num(t.change_pct)+'%','blue')}</summary>
    ${t.records.map(r=>'<div class="src">'+esc(r.date.slice(0,10))+' '+link(r.url,r.title)+'</div>').join('')}</details>`).join('');
  html+='<div class="grid">'+card('What people are talking about',pill('Community signal')+' Attention, not capability. All fields.',
    topics||'<p>Not enough evidence yet.</p>','Mentions this calendar week vs last week (UTC).')+
    card('How to read this page','Four rules that keep the numbers honest.',
    '<ol><li>Compare one scorer on one test at a time.</li><li>Company reports stay separate from independent tests.</li><li>A dashed bar means no score. An unknown split means no gap.</li><li>Select a model to check the original evidence. Values are truncated to two decimals.</li></ol>')+'</div><div id="sources"></div>';
  const focus=document.activeElement, rowIndex=[...document.querySelectorAll('.row')].indexOf(focus);
  $('#feeds').innerHTML=html;
  sourceList();
  if(rowIndex>=0)document.querySelectorAll('.row')[rowIndex]?.focus({preventScroll:true});
}
document.addEventListener('click',e=>{
  const b=e.target.closest('button');
  if(b?.dataset.domain){wanted=b.dataset.domain;refresh();}
  if(b?.dataset.id){selected=b.dataset.id;sourceList();($('#detail')||$('#sources')).scrollIntoView({block:'nearest'});}
});
async function get(query=''){
  const r=await fetch('/api/dashboard'+query,{signal:AbortSignal.timeout(12000)});
  if(!r.ok)throw Error();
  return r.json();
}
async function refresh(){
  if(active)return;
  active=true;
  let slug;
  try{
    if(!wanted){const overview=await get();wanted??=overview.default_domain;}
    slug=wanted;
    const next=await get('?domain='+encodeURIComponent(slug));
    if(wanted!==slug)return;
    if(data?.domain.slug!==slug)selected=null;
    render(next);
    $('#error').hidden=true;
  }catch{
    $('#error').hidden=false;
    $('#error').textContent='Unable to refresh. '+(data?'Showing the last available results. ':'')+'Retrying in 30 seconds.';
    if(!data)$('#feeds').replaceChildren();
  }finally{
    active=false;
    if(slug && slug!==wanted)refresh();
  }
}
const health=new URL('/',location.href);
if(health.hostname.endsWith('.app.github.dev'))health.hostname=health.hostname.replace(/-18080\./,'-13000.').replace(/-8080\./,'-3000.');
else health.port=location.port==='18080'?'13000':'3000';
$('#health').href=health.href;
refresh();
setInterval(refresh,30000);
setInterval(()=>document.querySelectorAll('time').forEach(t=>t.textContent=age(t.dateTime)),60000);
const socket=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws');
socket.onmessage=refresh;
