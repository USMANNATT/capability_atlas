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
function makeCard(family, company, c) {
  const card = el('article');
  card.append(el('div',company,'eyebrow'));
  if (!c || c.status !== 'ready') {
    card.append(el('h2',family),el('p','Not enough evidence yet','muted'));
    if (c) card.append(button('View available evidence',()=>drawer(c),'link'));
    return card;
  }
  const facts = c.facts;
  const open = (text,ids) => button(text,()=>drawer(c,ids,text),'link');
  const title = el('h2');
  title.append(open(facts.model));
  card.append(title,open(c.claim_text));
  if (c.text_source==='ai') card.append(el('span','AI-written','badge'));
  for (const b of facts.benchmarks) {
    const block = el('div',null,'score');
    block.append(open(b.benchmark,c.evidence.filter(e=>e.benchmark===b.benchmark).map(e=>e.record_id)),el('p',b.metric,'muted'));
    function stat(label,value,ids) {
      const line=el('p',label);
      line.append(value==null ? el('span','unknown','muted') : open(number(value),ids));
      block.append(line);
    }
    for (const tier of ['independent','vendor']) {
      const best=b[tier+'_best'], trend=b[tier+'_trend'];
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
function render() {
  byId('domains').replaceChildren(...Object.keys(data.domains).map(d=>{
    const b=button(words(d),()=>{selected=d;render()});
    b.setAttribute('aria-pressed',String(d===selected));
    return b;
  }));
  byId('cards').replaceChildren(...Object.entries(data.families).map(([family,company])=>
    makeCard(family,company,data.domains[selected].find(c=>c.family===family))));
  byId('topics').replaceChildren(...data.trending.map(t=>button(t.topic+' · '+t.mentions,()=>{
    byId('sources').replaceChildren(el('h2',t.topic),el('p','Community mentions only'),...t.evidence.map(sourceRow));
    byId('drawer').showModal();
  })));
  if (!data.trending.length) byId('topics').append(el('p','No community mentions yet.'));
  const run=data.last_run;
  byId('fresh').textContent=run ? (run.failed?'Last run failed · ':'Last run · ')+new Date(run.finished_at).toLocaleString() : 'Waiting for the first run';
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
subscribe();
