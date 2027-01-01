// Run with Playwright installed and its Chromium and WebKit browsers available.
// node --test Tests/demo.browser.js
// All requests are intercepted locally. Only the public sample assets can load.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {chromium,webkit} = require('playwright');
const path = require('node:path');
const root = path.resolve(__dirname,'..');
const base = 'https://demo.test/Hush/demo/';
const languages = ['en','es','pt-br','de','fr','it'];
const selector = action => '[data-do="'+action+'"]';

async function open(browser,width,height,lang,mode='light') {
  const page=await browser.newPage({viewport:{width,height},colorScheme:mode,
    hasTouch:width<830,reducedMotion:'reduce'});
  page.setDefaultTimeout(3500);
  const errors=[];
  page.on('pageerror',err=>errors.push(err.message));
  page.on('console',m=>{if(m.type()==='error')errors.push(m.text());});
  await page.route('**/*',async r=>{
    const url=new URL(r.request().url());
    const rel=url.pathname.slice(1)+(url.pathname.endsWith('/')?'index.html':'');
    const file=path.resolve(root,rel);
    const guideNavigation=r.request().isNavigationRequest() &&
      [base+'?view=feed',base+'?view=other'].includes(url.href);
    if(url.origin!=='https://demo.test'||!file.startsWith(root+path.sep)||
       !/^(Hush\/(demo|brand|img\/icons)|social\/video\/assets)\//.test(rel)||
       r.request().method()!=='GET'||(url.search && !guideNavigation && url.href!==base+'?lang='+lang)){
      errors.push('Unexpected request '+url.pathname);return r.abort();
    }
    await r.fulfill({path:file});
  });
  await page.goto(base+'?lang='+lang);
  const click=key=>page.locator('#device '+selector(key)).first().click();
  async function check() {
    const overflow=await page.evaluate(()=>{
      const docs=[document.documentElement,...document.querySelectorAll('.phone, .mast, .scroll, #screen, #tabs, .controls, #icons, #choices, #viewer, .intro, button')];
      return docs.filter(e=>e.scrollWidth>e.clientWidth+2&&e.clientWidth>0)
        .map(e=>[e.id||e.className||e.tagName,e.scrollWidth,e.clientWidth]);
    });
    assert.deepEqual(overflow,[],'Horizontal overflow '+JSON.stringify(overflow));
    assert.deepEqual(errors,[]);
  }
  return {page,check,click};
}

for(const engine of [webkit,chromium]) {
  test(engine.name()+' visitor journeys',async t=>{
    const browser=await engine.launch();
    t.after(()=>browser.close());
    await t.test('feed guide opens Following and reset returns to a clean chat',async()=>{
      const {page,check}=await open(browser,390,844,'en');
      try{
        await page.goto(base+'?view=feed');
        assert.ok(await page.locator('#posts').isVisible());
        await check();
        await page.locator('#reset').click();
        assert.ok(await page.locator('#draft').isVisible());
        await page.goto(base+'?view=other');
        assert.ok(await page.locator('#draft').isVisible());
      }finally{await page.close();}
    });
    await t.test('tour opens a reply and the phone tab opens the inbox',async()=>{
      const {page}=await open(browser,1280,800,'en');
      try{
        const reply=page.locator('#tour button').first();
        await reply.click();
        assert.ok(await page.locator('#draft').isVisible());
        assert.equal(await page.evaluate(()=>document.activeElement.id),'draft');
        await page.locator('#draft').fill('Still here');
        await page.locator('#tabs button').first().click();
        assert.ok(await page.locator('.row').first().isVisible());
        await reply.press('Enter');
        assert.equal(await page.locator('#draft').inputValue(),'Still here');
      }finally{await page.close();}
    });
    await t.test('compact demo identifies itself and explains preview before choices',async()=>{
      const {page}=await open(browser,320,568,'en');
      try{
        assert.match(await page.title(),/Instagram/);
        assert.ok(await page.locator('#tabs').evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight));
        await page.locator('#tabs '+selector('Supporter')).click();
        assert.ok(await page.locator('.hint').evaluate(el=>el.getBoundingClientRect().bottom<=document.querySelector('#icons').getBoundingClientRect().top));
        assert.match(await page.locator('.perks').innerText(),/four-week view of your time in Hush/);
      }finally{await page.close();}
    });
    for(const [w,h,language] of [[320,568,'de'],[375,667,'fr'],[390,844,'en'],[430,932,'pt-br'],[820,1180,'es'],[1280,800,'it']]){
      await t.test(w+' '+language,async()=>{
        const {page,check,click}=await open(browser,w,h,language,w%3?'light':'dark');
        try {
          assert.equal(await page.locator('html').getAttribute('lang'),language);
          assert.equal(await page.evaluate(()=>Object.values(phrases).every(s=>s.split('|').length===6)),true);
          await check();
          await click('say-biscuit');
          assert.equal(await page.locator('#log .bubble').count(),6);
          const input=page.locator('#draft');
          await input.fill('    ');
          assert.ok(await page.locator(selector('add')).isDisabled());
          const text='<b>demo</b> & '+('A'.repeat(210));
          await input.fill(text);await input.press('Enter');
          assert.equal(await page.locator('#log .bubble').last().textContent(),text);
          assert.equal(await page.locator('#log b').count(),0);
          await check();
          await click('inbox');
          const search=page.getByRole('searchbox');
          await search.fill('xxyyzz');assert.ok(await page.locator('#empty').isVisible());
          await search.fill('ThEo');
          assert.equal(await page.locator('#rows button:visible').count(),1);
          await click('chat-1');
          await click('say-tide');
          assert.equal(await page.locator('#log .bubble').last().textContent(),await page.evaluate(()=>t('later')));
          await click('photo-1');await page.keyboard.press('Escape');
          assert.equal(await page.locator('#viewer').count(),0);
          await page.locator('#tabs '+selector('feed')).click();
          await check();
          await click('story-1');
          for(const next of [0,2])await page.locator('#viewer '+selector('story-'+next)).click();
          await check();
          assert.ok(await page.locator('#viewer').evaluate(e=>e.scrollHeight<=e.clientHeight+1));
          await click('close');
          await click('like-1');await click('save-1');
          await click('chat-1');await input.fill('local draft');
          await page.locator('#tabs '+selector('feed')).click();
          for(const k of ['like-1','save-1'])assert.equal(await page.locator(selector(k)).getAttribute('aria-pressed'),'true');
          await click('chat-1');assert.equal(await input.inputValue(),'local draft');
          await click('inbox');await click('chat-2');await click('say-paws');
          assert.equal(await page.locator('#log .bubble').last().textContent(),await page.evaluate(()=>t('wet')));
          await page.locator('#tabs '+selector('Supporter')).click();
          for(const [n,style] of ['classic','indigo','night'].entries()){
            await click('icon-'+n);
            assert.equal(await page.locator('#iconPreview').getAttribute('src'),'../img/icons/'+style+'.png');
          }
          await check();
          assert.equal(await page.locator('#device a').count(),0);
          await page.locator('#reset').click();
          assert.equal(await page.locator('#log .bubble').count(),4);
          assert.equal(await input.inputValue(),'');
          await page.locator('#tabs '+selector('feed')).click();
          for(const k of ['like-1','save-1'])assert.equal(await page.locator(selector(k)).getAttribute('aria-pressed'),'false');
          await page.locator('#tabs '+selector('Supporter')).click();
          assert.equal(await page.locator('#iconPreview').getAttribute('src'),'../img/icons/classic.png');
          await page.reload();await check();
          assert.equal(await page.locator('#log .bubble').count(),4);
          assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0);
          assert.deepEqual(await page.context().cookies(),[]);
          await page.locator('#lang').selectOption('en');
          await page.locator('#theme').click();
          await check();
          assert.match(await page.locator('.store').getAttribute('href'),/^https:\/\/apps\.apple\.com\/app\/apple-store\/id6849283144\?/);
        } finally {await page.close();}
      });
    }
    await t.test('keyboard, zoom and sharing',async()=>{
      const {page,check}=await open(browser,1000,725,'en');
      try{
        const feed=page.locator('#tour '+selector('feed'));
        await feed.focus();await page.keyboard.press('Enter');
        assert.equal(await page.evaluate(()=>document.activeElement.tagName),'H2');
        await page.keyboard.press('Tab');await page.keyboard.press('Enter');
        assert.ok(await page.locator('#viewer').isVisible());
        await page.keyboard.press('Escape');
        assert.equal(await page.evaluate(()=>document.activeElement.dataset.do),'story-1');
        await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async url=>window.copied=url}}));
        await page.locator('#share').click();
        assert.equal(await page.evaluate(()=>window.copied),'https://tony-tankoy-bonki.github.io/Hush/demo/?lang=en');
        await page.setViewportSize({width:360,height:740});
        await page.evaluate(()=>document.documentElement.style.fontSize='21px');
        for(const lang of languages){
          await page.locator('#lang').selectOption(lang);
          await page.locator('#reset').click();await check();
          await page.locator('#tabs '+selector('Supporter')).click();await check();
        }
      }finally{await page.close();}
    });
  });
}
