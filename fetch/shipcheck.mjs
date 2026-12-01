// One-off diagnostics for the SHIPPING tab: screenshots of each sub-tab + PortWatch sanity checks.
import { chromium } from 'playwright';
import fs from 'fs';
const out = 'shots'; fs.mkdirSync(out, { recursive: true });
const log = [];
const B = 'https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/';
async function q(layer, p) {
  const body = new URLSearchParams(Object.assign({ f: 'json', returnGeometry: 'false' }, p));
  const r = await fetch(B + layer + '/FeatureServer/0/query', { method: 'POST', body }); return r.json();
}
// 1) chokepoint ids and names
const ch = await q('Daily_Chokepoints_Data', { where: "date >= DATE '" + new Date(Date.now() - 20 * 864e5).toISOString().slice(0, 10) + "'", outFields: 'portid,portname', returnDistinctValues: 'true', orderByFields: 'portid' });
log.push('CHOKEPOINTS: ' + (ch.features || []).map((f) => f.attributes.portid + '=' + f.attributes.portname).join(' | ') + (ch.error ? ' ERR ' + JSON.stringify(ch.error) : ''));
// 2) last 14 days of Türkiye totals (are the latest days incomplete?)
const d0 = new Date(Date.now() - 21 * 864e5).toISOString().slice(0, 10);
const tr = await q('Daily_Ports_Data', { where: `ISO3='TUR' AND date >= DATE '${d0}'`, groupByFieldsForStatistics: 'date', outStatistics: JSON.stringify(['portcalls', 'import', 'export'].map((f) => ({ statisticType: 'sum', onStatisticField: f, outStatisticFieldName: f }))), orderByFields: 'date' });
log.push('TR DAILY: ' + (tr.features || []).map((f) => new Date(f.attributes.date).toISOString().slice(5, 10) + ':' + f.attributes.portcalls + '/' + Math.round(f.attributes.export / 1e3) + 'k/' + Math.round(f.attributes.import / 1e3) + 'k').join(' ') + (tr.error ? ' ERR ' + JSON.stringify(tr.error) : ''));
const bos = await q('Daily_Chokepoints_Data', { where: `portid='chokepoint3' AND date >= DATE '${d0}'`, outFields: 'date,n_total', orderByFields: 'date' });
log.push('BOSPORUS: ' + (bos.features || []).map((f) => new Date(f.attributes.date).toISOString().slice(5, 10) + ':' + f.attributes.n_total).join(' '));
for (const u of ['https://www.vesselfinder.com/aismap.js', 'https://www.vesselfinder.com/aismap?zoom=11&lat=41.12&lon=29.06&width=100%25&height=560&names=true']) { try { const r = await fetch(u); const x = await r.text(); if (u.endsWith('.js')) fs.writeFileSync(out + '/aismap.js', x); log.push('VF ' + r.status + ' ' + u.slice(30, 60) + ' :: ' + x.slice(0, 200).replace(/\s+/g, ' ')); } catch (e) { log.push('VF ERR ' + e.message); } }
// 3) the page
const b = await chromium.launch(); const pg = await b.newPage({ viewport: { width: 1440, height: 900 }, userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36' });
pg.on('console', (m) => { if (m.type() === 'error' || m.type() === 'warning') log.push('console.' + m.type() + ': ' + m.text().slice(0, 300)); });
pg.on('pageerror', (e) => log.push('PAGEERROR ' + e.message.slice(0, 300)));
await pg.goto(process.env.PAGE_URL || ('file://' + process.cwd() + '/index.html'), { waitUntil: 'load', timeout: 120000 });
const TAB = process.env.TAB || 'ship', FNS = (process.env.FNS || 'TRPT,CHKP,DTIC,NAVL,AIS').split(',');
await pg.click(`button[data-tab="${TAB}"]`);
await pg.waitForFunction(() => window.TTship && window.TTship.st !== 'loading', null, { timeout: 90000 }).catch(() => log.push('TTship not ready after 90s'));
await pg.waitForTimeout(3000);
log.push('STATE: ' + await pg.evaluate(() => { const S = window.TTship || {}; return JSON.stringify({ st: S.st, err: S.err, last: S.last, tr: S.tr && S.tr.length, ports: S.ports && S.ports.length, chkErr: S.chkErr, chk: (S.chk || []).map((c) => c.id + ':' + c.last + ':' + Math.round(c.n7) + ':' + (c.yoy == null ? 'na' : c.yoy.toFixed(1))), mon: S.mon && S.mon.map((m) => m.m).slice(-4) }); }));
for (const fn of FNS) {
  await pg.click(`#${TAB} .fnbar button[data-fn="${fn}"]`); await pg.waitForTimeout(fn === 'AIS' ? 20000 : 2000);
  if (fn === 'AIS') log.push('AIS frames: ' + pg.frames().map((f) => f.url().slice(0, 80)).join(' | '));
  await pg.locator('#' + TAB).screenshot({ path: `${out}/${fn}.png` });
  if (process.env.CLICK) { for (const sel of process.env.CLICK.split(';')) { const l = pg.locator(`#${TAB} .fsub[data-fn="${fn}"] ` + sel).first(); if (await l.count()) await l.click(); } await pg.waitForTimeout(800); await pg.locator('#' + TAB).screenshot({ path: `${out}/${fn}_2.png` }); }
}
fs.writeFileSync(out + '/log.txt', log.join('\n') + '\n'); console.log(log.join('\n'));
await b.close();
