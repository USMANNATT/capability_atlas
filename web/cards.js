const byId = id => document.getElementById(id);
const el = (tag, text, cls) => {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (cls) item.className = cls;
  return item;
};
function button(label, click, cls) {
  const b = el('button', label, cls);
  b.onclick = click;
  return b;
}
const words = s => s.replaceAll('_', ' ');
const when = s => s ? s.slice(0,10) : 'unknown';
const number = n => n == null ? 'unknown' : String(Number(n.toPrecision(12)));
let data, selected;

function sourceRow(e) {
  const row = el('div',null,'source');
  const link = el('a',e.title || e.source || 'Source');
  if (/^https?:\/\//i.test(e.source_url)) {
    link.href = e.source_url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
  }
  row.append(link,el('p', e.source_url || 'unknown','muted'),
    el('small',[e.version,e.role,e.benchmark,words(e.evidence_status),e.domain_method && 'Domain by '+e.domain_method].filter(Boolean).join(' · ')));
  for (const item of e.evaluations || []) {
    const metrics = ['score','pass_rate','resolve_rate'].filter(k=>item[k]!=null)
      .map(k=>words(k)+' '+number(item[k])).join(' · ');
    const detail=el('a',[when(item.date),metrics || 'score unknown',words(item.review),'Model by '+item.method].join(' · '));
    if (/^https?:\/\//i.test(item.url)) {
      detail.href=item.url;
      detail.target='_blank';
      detail.rel='noopener noreferrer';
    }
    const line=el('p');
    line.append(detail);
    row.append(line);
  }
  return row;
}
function drawer(card, ids, label) {
  const area = byId('sources');
  area.replaceChildren(el('h2',card.family+' '+card.model_version),el('p',label || 'Supporting records','muted'));
  const chosen = card.evidence.filter(e => !ids || ids.includes(e.record_id));
  area.append(...chosen.map(sourceRow));
  if (ids) {
    const others = card.evidence.filter(e => !ids.includes(e.record_id));
    if (others.length) area.append(el('h3','Other supporting records'),...others.map(sourceRow));
  }
  if (card.alternatives.length) {
    const other = el('details');
    other.append(el('summary','Other versions in this domain'),...card.alternatives.map(sourceRow));
    area.append(other);
  }
  byId('drawer').showModal();
  byId('drawer').scrollTop = 0;
}
function makeCard(company, c) {
  const card = el('article');
  card.append(el('div',company,'eyebrow'));
  const facts = c.facts;
  const open = (text,ids) => button(text,()=>drawer(c,ids,text),'link');
  const title = el('h2');
  title.append(open(facts.model));
  card.append(title,open(c.claim_text));
  if (c.text_source==='ai') card.append(el('span','AI-written','badge'));
  for (const b of facts.benchmarks) {
    const block = el('div',null,'score');
    block.append(open(words(b.benchmark.replace(/\.csv$/,'')),c.evidence.filter(e=>e.benchmark===b.benchmark).map(e=>e.record_id)),el('p',words(b.metric || 'Score'),'muted'));
    function stat(label,value,ids) {
      const line=el('p',label);
      line.append(value==null ? el('span','unknown','muted') : open(number(value),ids));
      block.append(line);
    }
    for (const tier of ['independent','vendor']) {
      const best=b[tier+'_best'], trend=b[tier+'_trend'];
      if (!best && !trend) continue;
      const name=tier==='vendor'?'Vendor-reported':'Independent';
      stat(name+' best',best?.score,[best?.record_id]);
      if (best?.date) block.append(open(when(best.date),[best.record_id]));
      if (trend) stat(name+' change',trend.change,[trend.first.record_id,trend.last.record_id]);
    }
    if (b.gap!=null) stat('Vendor − independent',b.gap,[b.vendor_best.record_id,b.independent_best.record_id]);
    card.append(block);
  }
  if (!facts.benchmarks.length) card.append(el('p','Comparable scores unknown','muted'));
  const footer=el('footer');
  footer.append(open(facts.evidence_rows+' evidence records'),open(facts.distinct_sources+' sources'),
    open('Last evaluation '+when(facts.last_evaluation)),open('Updated '+when(c.computed_at)));
  card.append(footer);
  return card;
}
const labels = {
  web_development: 'Web development', game_development: 'Game development',
  bug_fixing: 'Bug fixing', agents_general: 'AI agents',
  math_reasoning: 'Math reasoning', other: 'Other fields'
};

function feed(source, title) {
  const column = el('section');
  column.append(el('h3', title));
  const items = data.community[selected].filter(item => item.source === source);
  for (const item of items) {
    const row = el('div', null, 'story');
    const link = el('a', item.title);
    if (/^https?:\/\//i.test(item.source_url)) {
      link.href = item.source_url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
    }
    row.append(link, el('small', item.published_at ? 'Published '+when(item.published_at)
      : 'Collected '+when(item.collected_at)));
    column.append(row);
  }
  if (!items.length) column.append(el('p','No matching links collected yet.', 'muted'));
  return column;
}

function renderSources() {
  const timestamp = n => n ? new Date(n*1000).toLocaleString(undefined,
    {month:'short', day:'numeric',hour:'2-digit',minute:'2-digit'}) : '—';
  const names = new Map();
  const rows = data.sources.map(item => {
    names.set(item.source,item.label);
    const row = el('tr');
    const name = el('th',item.label);
    name.scope = 'row';
    name.append(el('small', words(item.tier)+(item.demo && item.interval?' · Demo':'')));
    const status = el('td');
    const label = item.status === 'running' && item.health !== 'delayed' ? 'Checking' :
      ({healthy:'Healthy',waiting:'No run yet',disabled:'Off',failed:'Failed',delayed:'Delayed'})[item.health];
    status.append(el('span',label,'signal '+item.health));
    row.append(name,status,el('td',item.records.toLocaleString()),
      el('td',timestamp(item.checked)),el('td',timestamp(item.changed)),
      el('td',timestamp(item.due)));
    return row;
  });
  byId('source-rows').replaceChildren(...rows);
  const references = data.references.map(item => {
    const block = el('article');
    const d = item.details;
    const link = el('a',item.title);
    if (/^https?:\/\//i.test(item.source_url)) {
      link.href=item.source_url;
      link.target='_blank';
      link.rel='noopener noreferrer';
    }
    const info = item.source==='arxiv' ? d.authors.join(', ') :
      item.source==='huggingface' ? (d.downloads ?? 'Unknown')+' downloads · '+(d.likes ?? 'Unknown')+' likes' :
      d.score+' score · '+d.views+' views';
    block.append(el('p',names.get(item.source),'eyebrow'),link,el('p',info,'muted'));
    return block;
  });
  byId('references').replaceChildren(...references);
  if (!references.length) byId('references').append(el('p','Waiting for the first records.'));
}

function render() {
  renderSources();
  const label = labels[selected] || words(selected);
  byId('domains').replaceChildren(...Object.keys(data.domains).map(d=>{
    const b=button(labels[d] || words(d),()=>{selected=d;render();byId('domains').querySelector('[aria-pressed=true]').focus()});
    b.setAttribute('aria-pressed',String(d===selected));
    if (data.domains[d].some(c=>c.status==='ready')) {
      b.append(el('span','Results','pill'));
    }
    return b;
  }));
  const ready = data.domains[selected].filter(c => c.status === 'ready');
  byId('field').textContent = label + ' · Model results';
  byId('rule').textContent = 'Each family shows its newest version with at least '+
    data.minimum+' supporting evaluation records. Select a result to see the sources.';
  byId('cards').replaceChildren(...ready.map(c=>makeCard(data.families[c.family],c)));
  const waiting = byId('waiting');
  waiting.replaceChildren();
  if (!ready.length) {
    waiting.append(el('strong','No model meets the evidence requirement yet.'),
      el('p','Browse community links below or choose a field marked “Results”.','muted'));
  }
  const missing = Object.keys(data.families).filter(f=>!ready.some(c=>c.family===f));
  if (missing.length) {
    waiting.append(el('span','Awaiting evidence','muted'));
    for (const family of missing) {
      const c = data.domains[selected].find(item=>item.family===family);
      waiting.append(c ? button(family+' · View evidence',()=>drawer(c),'link') : el('span',family));
    }
  }
  byId('activity').textContent = label + ' · Projects and discussions';
  byId('feeds').replaceChildren(feed('github','GitHub repositories'),feed('hn','Hacker News stories'));
  byId('topics').replaceChildren(...data.trending.map(t=>button(t.topic+' · '+t.mentions,()=>{
    byId('sources').replaceChildren(el('h2',t.topic),el('p','Community mentions only'),...t.evidence.map(sourceRow));
    byId('drawer').showModal();
  })));
  if (!data.trending.length) byId('topics').append(el('p','No community mentions yet.'));
  const run=data.last_run;
  byId('fresh').textContent=run ? (run.failed?'Results refresh failed · ':'Results updated · ')+new Date(run.finished_at).toLocaleString() : 'Waiting for the first run';
}
async function refresh() {
  try {
    const res=await fetch('/api/claims');
    data=await res.json();
    selected ??= Object.keys(data.domains).find(d=>data.domains[d].some(c=>c.status==='ready')) || Object.keys(data.domains)[0];
    render();
  } catch {byId('fresh').textContent='Could not refresh data';}
}
function subscribe() {
  const ws=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws');
  ws.onmessage=refresh;
  ws.onclose=()=>setTimeout(subscribe,3000);
}
refresh();
setInterval(refresh,30000);
subscribe();

const health = new URL(location.href);
health.pathname = '/';
health.search = health.hash = '';
if (health.hostname.endsWith('.app.github.dev')) {
  health.hostname = health.hostname.replace(/-18080\./, '-13000.').replace(/-8080\./, '-3000.');
} else {
  health.port = location.port === '18080' ? '13000' : '3000';
}
byId('health').href = health.href;
