// Offline, real Chromium. Run with playwright-core available to Node.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
const {chromium}=createRequire(import.meta.url)('playwright-core');
const browser=await chromium.launch({executablePath:process.env.CHROME_BIN,args:['--no-sandbox','--disable-gpu']});
try {
  const page=await browser.newPage();
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{window.WebSocket=class {};});
  const stamp='2026-02-10T00:00:00Z';
  const domains=[{slug:'code',name:'Code'},{slug:'empty',name:'Empty'}];
  const model=(id,v)=>({id,name:id,company:'Test',version:'1',color:'#124785',dash:'2 2',
    independent:v==null?null:{value:v,unit:'%'},vendor:v==null?{value:25,unit:'%'}:null,
    evidence:{records:1,sources:1,label:'very low'},gap_points:null,
    timeline:v==null?[]:[{quarter:'2025Q1',value:30},{quarter:'2025Q2',value:v}]});
  const payload={domains,generated_at:stamp,tiles:{families:2,records:2,independent_sources:1,last_checked:stamp,last_changed:stamp},
    sources:{Alpha:[],Beta:[]},trending:[],insights:{gap:'',ranking:'',timeline:''},
    domain:{slug:'code',benchmark:{name:'Test',metric:'Pass',unit:'percent',higher_is_better:true}},
    families:[model('Alpha',60),model('Beta',null)]};
  let offline=false;
  await page.route('**/*',async route=>{
    const {pathname,search}=new URL(route.request().url());
    if(pathname==='/api/dashboard'){
      if(offline)return route.fulfill({status:503});
      const json=!search?{domains,default_domain:'code'}:search.includes('empty')?
        {...payload,domain:{...payload.domain,slug:'empty'},families:[]}:payload;
      return route.fulfill({json});
    }
    const file={'/':'index.html','/assets/cards.js':'cards.js','/assets/styles.css':'styles.css'}[pathname];
    if(!file)return route.abort();
    return route.fulfill({body:await readFile(new URL('../web/'+file,import.meta.url)),
      contentType:file.endsWith('js')?'application/javascript':file.endsWith('css')?'text/css':'text/html'});
  });
  for(const width of [1280,390]){
    await page.setViewportSize({width,height:960});
    await page.goto('http://dashboard.test/');
    await page.waitForSelector('.row');
    assert.equal(await page.locator('.track i').first().evaluate(el=>el.style.width),'60%');
    assert.equal(await page.locator('.empty').count(),3);
    assert.match(await page.locator('#feeds').innerText(),/none/);
    assert.equal(await page.getByText('n/a',{exact:true}).count(),2);
    assert.equal(await page.locator('svg[role=img]').count(),1);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    await page.locator('[data-id="Beta"]').first().click();
    assert.match(await page.locator('#sources').innerText(),/Beta/);
    await page.evaluate(()=>refresh());
    assert.match(await page.locator('#sources').innerText(),/Beta/);
    offline=true;
    await page.evaluate(()=>refresh());
    assert.match(await page.locator('#error').innerText(),/last available/);
    assert.match(await page.locator('#sources').innerText(),/Beta/);
    offline=false;
    await page.getByRole('button',{name:'Empty'}).click();
    await page.getByText('No results yet for this field').waitFor();
  }
  assert.deepEqual(errors,[]);
  console.log('Dashboard browser fixtures passed at 1280 and 390 px');
} finally { await browser.close(); }
