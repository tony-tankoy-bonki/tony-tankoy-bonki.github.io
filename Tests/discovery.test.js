const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const read = file => fs.readFileSync(path.resolve(__dirname, '..', file), 'utf8');
const pages = read('Hush/sitemap.txt').trim().split(/\s+/);
const demo = new URL('demo/', pages[0]);

test('both sitemaps include the demo and every listed page identifies itself', () => {
  const xml = [...read('sitemap.xml').matchAll(/<loc>(.*?)<\/loc>/g)].map(m=>m[1]);
  assert.ok(pages.includes(demo.href));
  assert.equal(new Set(pages).size, pages.length);
  const portfolio = new URL('/portfolio/', demo).href;
  assert.deepEqual(xml.sort(), [...pages, portfolio].sort());
  const titles = new Set(), descriptions = new Set();
  for (const url of xml) {
    const source = read(new URL(url).pathname.slice(1)+'index.html');
    assert.ok(source.includes('<link rel="canonical" href="'+url+'">'),url);
    assert.ok(source.includes('property="og:url" content="'+url+'"'),url);
    assert.ok(source.includes('property="og:image"'),url);
    assert.ok(source.includes('name="twitter:card"'),url);
    assert.doesNotMatch(source,/noindex/i);
    assert.equal(source.match(/<h1\b/g)?.length,1,url);
    const title = source.match(/<title>(.+?)<\/title>/)?.[1];
    const description = source.match(/name="description" content="([^"]+)"/)?.[1];
    assert.ok(title && !titles.has(title),url);
    assert.ok(description && !descriptions.has(description),url);
    titles.add(title);
    descriptions.add(description);
    for(const block of source.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)) JSON.parse(block[1]);
  }
});

test('each homepage, guide, links and press page links to the demo and App Store', () => {
  for (const url of pages) {
    const pathname = new URL(url).pathname;
    if (/\/(demo|privacy|support)\/$/.test(pathname)) continue;
    const source = read(pathname.slice(1)+'index.html');
    const entry = source.match(/<a [^>]*href="([^"]*demo\/[^"]*)"/)?.[1];
    assert.ok(entry,url);
    const target = new URL(entry, url);
    assert.equal(target.origin+target.pathname,demo.href,url);
    assert.ok(source.includes('apps.apple.com/app/apple-store/id6849283144'),url);
    if(source.includes('home.css')){
      const lang = source.match(/<html lang="([^"]+)"/)[1].toLowerCase();
      assert.equal(target.searchParams.get('lang'),lang,url);
      assert.ok(source.indexOf(entry)<source.indexOf('data-launch='),url);
    }
  }
});
