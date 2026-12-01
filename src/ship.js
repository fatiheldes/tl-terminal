// SHIPPING tab: merchant-ship traffic as a high-frequency read on Türkiye's foreign trade.
// Live, in the browser: IMF PortWatch (AIS-based daily port calls, estimated import/export tonnes, chokepoint transits)
// via its public ArcGIS REST API; VesselFinder's free embed for the live AIS map; EVDS balance of payments already in the page.
(function () {
  const BASE = 'https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/';
  const CHOKE = [['chokepoint3', 'İstanbul Boğazı', '#ff4545'], ['chokepoint1', 'Süveyş Kanalı', '#ffa028'], ['chokepoint4', 'Bab el-Mandeb', '#c86bff'], ['chokepoint6', 'Hürmüz Boğazı', '#3cc8f0'],
    ['chokepoint8', 'Cebelitarık', '#2ee66b'], ['chokepoint7', 'Ümit Burnu', '#e8e8e8'], ['chokepoint2', 'Panama Kanalı', '#ff6b9a'], ['chokepoint28', 'Kerç Boğazı', '#ffd23c'], ['chokepoint5', 'Malakka Boğazı', '#8a8aff']];
  const L = d3.formatLocale({ decimal: ',', thousands: '.', grouping: [3], currency: ['', ''] });
  const N = (v, d) => v == null || !isFinite(v) ? '—' : L.format(',.' + (d == null ? 1 : d) + 'f')(v);
  const isN = (v) => typeof v === 'number' && isFinite(v);
  const sgn = (v) => v > 0 ? '+' : v < 0 ? '−' : '';
  const PC = (v) => isN(v) ? sgn(v) + N(Math.abs(v), 1) + '%' : '—';
  const DAY = 864e5;
  const iso = (t) => new Date(t).toISOString().slice(0, 10);
  const dkey = (v) => typeof v === 'number' ? iso(v) : String(v).slice(0, 10);
  const pch = (a, b) => isN(a) && isN(b) && b ? (a / b - 1) * 100 : null;
  const S = { st: 'idle', err: '' };

  async function q1(layer, params) {
    // POST (form body, no preflight): the grouped daily query is ~2000 characters as a GET URL, which ArcGIS can reject as "Invalid URL"
    const body = new URLSearchParams(Object.assign({ f: 'json', returnGeometry: 'false' }, params));
    const r = await fetch(BASE + layer + '/FeatureServer/0/query', { method: 'POST', body }); if (!r.ok) { const e = new Error(layer + ': HTTP ' + r.status); e.retry = r.status >= 500; throw e; }
    const j = await r.json(); if (j.error) { const e = new Error(layer + ': ' + (j.error.message || 'ArcGIS error') + (j.error.details && j.error.details.length ? ' (' + j.error.details.join('; ') + ')' : '')); e.retry = true; throw e; }
    return { rows: (j.features || []).map((f) => f.attributes), more: !!j.exceededTransferLimit };
  }
  // PortWatch's hosted tables fail intermittently: the same query answers "Invalid URL" or "Object reference not set…" on one call and data on the next.
  // So retry ArcGIS-side errors a few times with a growing pause before giving up.
  async function q(layer, params) {
    for (let i = 0; ; i++) {
      try { return await q1(layer, params); } catch (e) { if (!e.retry || i >= 5) throw e; await new Promise((ok) => setTimeout(ok, 800 * (i + 1))); }
    }
  }
  const sum = (fields) => JSON.stringify(fields.map((f) => ({ statisticType: 'sum', onStatisticField: f, outStatisticFieldName: f })));
  // trailing n-day mean over a dense daily series
  // PortWatch's newest day(s) are often still filling in (e.g. 1 ship through the Bosporus); drop trailing days far below the recent norm
  const trimTail = (arr, k) => { for (let i = 0; i < 3 && arr.length > 35; i++) { const ref = d3.median(arr.slice(-31, -1), (x) => x[k]); if (ref > 0 && arr[arr.length - 1][k] < 0.6 * ref) arr.pop(); else break; } return arr; };
  const roll = (arr, k, n) => arr.map((d, i) => { if (i < n - 1) return null; let s = 0; for (let j = i - n + 1; j <= i; j++) s += arr[j][k] || 0; return s / n; });

  async function load() {
    S.st = 'loading'; redraw();
    try {
      const d0 = iso(Date.now() - 800 * DAY), c0 = iso(Date.now() - 740 * DAY), cm = iso(Date.now() - 370 * DAY); // ~25 months: monthly y/y and a full year-ago line
      const PF = ['portcalls', 'portcalls_tanker', 'portcalls_container', 'portcalls_dry_bulk', 'portcalls_general_cargo', 'portcalls_roro', 'import', 'export', 'import_tanker', 'export_tanker', 'export_container', 'import_container'];
      const trP = q('Daily_Ports_Data', { where: `ISO3='TUR' AND date >= DATE '${d0}'`, groupByFieldsForStatistics: 'date', outStatistics: sum(PF), orderByFields: 'date' });
      const chkW = (a, b) => `portid IN (${CHOKE.map((c) => "'" + c[0] + "'").join(',')}) AND date >= DATE '${a}'` + (b ? ` AND date < DATE '${b}'` : '');
      // two date ranges (9 chokepoints × ~370 days ≈ 3,300 rows each, under the table's limit); paging by ObjectId offset errored
      const chkQ = (a, b) => q('Daily_Chokepoints_Data', { where: chkW(a, b), outFields: 'date,portid,n_total,n_tanker,n_cargo,n_container,n_dry_bulk,capacity', orderByFields: 'date', resultRecordCount: 10000 });
      const chkP = Promise.all([chkQ(c0, cm).catch(() => ({ rows: [] })), chkQ(cm)])
        .then(([a, b]) => ({ rows: a.rows.concat(b.rows) }), (e) => ({ err: String(e.message || e) })); // chokepoints are optional: a failure here must not blank the port panels
      const tr = (await trP).rows;
      // dense daily Türkiye series
      const by = new Map(tr.map((r) => [dkey(r.date), r]));
      const keys = Array.from(by.keys()).sort(); if (!keys.length) throw new Error('PortWatch boş döndü');
      const days = []; for (let t = Date.parse(keys[0]); t <= Date.parse(keys[keys.length - 1]); t += DAY) { const r = by.get(iso(t)) || {}; const o = { date: iso(t), t }; PF.forEach((f) => { o[f] = r[f] || 0; }); days.push(o); }
      trimTail(days, 'portcalls');
      PF.forEach((f) => { const m = roll(days, f, 7); days.forEach((d, i) => { d[f + '_7'] = m[i]; }); });
      S.tr = days; S.last = days[days.length - 1].date;
      // ports: last 4 weeks vs the same 4 weeks a year earlier
      const lt = Date.parse(S.last), w = (a, b) => `ISO3='TUR' AND date >= DATE '${iso(a)}' AND date <= DATE '${iso(b)}'`;
      const PP = ['portcalls', 'import', 'export', 'portcalls_tanker', 'portcalls_container'];
      const [p1, p0] = await Promise.all([q('Daily_Ports_Data', { where: w(lt - 27 * DAY, lt), groupByFieldsForStatistics: 'portname', outStatistics: sum(PP) }), q('Daily_Ports_Data', { where: w(lt - 391 * DAY, lt - 364 * DAY), groupByFieldsForStatistics: 'portname', outStatistics: sum(PP) })]);
      const prev = new Map(p0.rows.map((r) => [r.portname, r]));
      S.ports = p1.rows.map((r) => { const b = prev.get(r.portname) || {}; return { name: r.portname, calls: r.portcalls, calls_y: pch(r.portcalls, b.portcalls), imp: r.import, exp: r.export, ton_y: pch((r.import || 0) + (r.export || 0), (b.import || 0) + (b.export || 0)), tank: r.portcalls ? r.portcalls_tanker / r.portcalls * 100 : null, cont: r.portcalls ? r.portcalls_container / r.portcalls * 100 : null }; })
        .filter((r) => r.calls > 0).sort((a, b) => b.calls - a.calls);
      // chokepoints
      const chr = await chkP; S.chkErr = chr.err || ''; if (chr.err) console.warn('ship chokepoints', chr.err);
      const ch = chr.rows || [];
      S.chk = CHOKE.map(([id, name, color]) => {
        const m = new Map(ch.filter((r) => r.portid === id).map((r) => [dkey(r.date), r]));
        const ks = Array.from(m.keys()).sort(); if (!ks.length) return null;
        const d = []; for (let t = Date.parse(ks[0]); t <= Date.parse(ks[ks.length - 1]); t += DAY) { const r = m.get(iso(t)) || {}; d.push({ date: iso(t), t, n: r.n_total || 0, tank: r.n_tanker || 0, cargo: r.n_cargo || 0, cap: r.capacity || 0 }); }
        trimTail(d, 'n');
        ['n', 'tank', 'cargo', 'cap'].forEach((k) => { const r7 = roll(d, k, 7); d.forEach((x, i) => { x[k + '_7'] = r7[i]; }); });
        const L1 = d[d.length - 1], ago = d.find((x) => x.t === L1.t - 364 * DAY);
        const m30 = d3.mean(d.slice(-30), (x) => x.n);
        return { id, name, color, d, last: L1.date, n7: L1.n_7, n30: m30, n7y: ago && ago.n_7, yoy: ago ? pch(L1.n_7, ago.n_7) : null, tank: L1.n_7 ? L1.tank_7 / L1.n_7 * 100 : null, cap7: L1.cap_7 };
      }).filter(Boolean);
      // monthly Türkiye tonnage (full months only)
      const mon = d3.rollups(days, (v) => ({ n: v.length, exp: d3.sum(v, (x) => x.export), imp: d3.sum(v, (x) => x.import), calls: d3.sum(v, (x) => x.portcalls) }), (x) => x.date.slice(0, 7))
        .map(([m, v]) => Object.assign({ m }, v)).filter((x) => x.n >= new Date(Date.UTC(+x.m.slice(0, 4), +x.m.slice(5, 7), 0)).getUTCDate()).sort((a, b) => a.m < b.m ? -1 : 1);
      mon.forEach((x) => { const y = mon.find((z) => z.m === (+x.m.slice(0, 4) - 1) + x.m.slice(4)); x.exp_y = y ? pch(x.exp, y.exp) : null; x.imp_y = y ? pch(x.imp, y.imp) : null; x.calls_y = y ? pch(x.calls, y.calls) : null; });
      S.mon = mon;
      S.st = 'ok'; window.TTship = S; setTimeout(() => document.dispatchEvent(new Event('tt-ship')), 0);
    } catch (e) { console.error('ship', e); S.st = 'err'; S.err = String(e.message || e); }
    redraw();
  }
  document.addEventListener('DOMContentLoaded', () => setTimeout(() => { if (S.st === 'idle') load(); }, 1500));
  const ensure = () => { if (S.st === 'idle') load(); return S.st === 'ok'; };
  const NAMES = [];
  const draw = (name, fn) => { NAMES.push(name); dash.draw(name, (el) => { if (!ensure()) { if (!el.closest('.kv')) { el.replaceChildren(); const p = document.createElement('div'); p.className = 'tt-empty'; p.textContent = S.st === 'err' ? 'PortWatch verisi alınamadı: ' + S.err : 'PortWatch verisi yükleniyor…'; el.appendChild(p); } else el.textContent = S.st === 'err' ? '—' : '…'; return; } fn(el); }); };
  function redraw() { NAMES.forEach((n) => window.TTredraw && window.TTredraw(n)); }
  const tone = (el, v) => { el.classList.toggle('up', isN(v) && v > 0.05); el.classList.toggle('dn', isN(v) && v < -0.05); };
  const kv = (name, fn) => draw(name, (el) => { const r = fn(); el.textContent = r && r.text != null ? r.text : '—'; if (r && 'tone' in r) tone(el, r.tone); });
  const TRL = () => S.tr[S.tr.length - 1], TRY = () => S.tr.find((x) => x.t === TRL().t - 364 * DAY);
  const CK = (id) => (S.chk || []).find((c) => c.id === id);
  const D = (s) => TT.parseD(s);
  // chokepoint panels: say why they are empty when that one PortWatch layer failed
  const noChk = (el, cols) => { if (S.chk && S.chk.length) return false; el.replaceChildren(); const t = 'Geçiş noktası verisi alınamadı (PortWatch): ' + (S.chkErr || 'veri yok');
    if (cols) { const td = el.insertRow().insertCell(); td.colSpan = cols; td.className = 'mu'; td.textContent = t; } else { const p = document.createElement('div'); p.className = 'tt-empty'; p.textContent = t; el.appendChild(p); } return true; };

  // KPIs
  kv('sh-k-calls', () => ({ text: N(TRL().portcalls_7, 0) + '/gün' }));
  kv('sh-k-calls-c', () => { const y = TRY(); const v = y && pch(TRL().portcalls_7, y.portcalls_7); return { text: 'yıllık ' + PC(v) + ' · liman çağrısı, 7G ort.', tone: v }; });
  kv('sh-k-exp', () => ({ text: N(TRL().export_7 / 1000, 0) + ' bin t' }));
  kv('sh-k-exp-c', () => { const y = TRY(); const v = y && pch(TRL().export_7, y.export_7); return { text: 'yıllık ' + PC(v) + ' · deniz yolu ihracat/gün', tone: v }; });
  kv('sh-k-imp', () => ({ text: N(TRL().import_7 / 1000, 0) + ' bin t' }));
  kv('sh-k-imp-c', () => { const y = TRY(); const v = y && pch(TRL().import_7, y.import_7); return { text: 'yıllık ' + PC(v) + ' · deniz yolu ithalat/gün' }; });
  kv('sh-k-ratio', () => ({ text: N(TRL().export_7 / TRL().import_7, 2) + '×' }));
  kv('sh-k-ratio-c', () => { const y = TRY(); return { text: '1Y önce ' + (y ? N(y.export_7 / y.import_7, 2) + '×' : '—') + ' · ihracat/ithalat tonajı' }; });
  kv('sh-k-bos', () => { const c = CK('chokepoint3'); return c && { text: N(c.n7, 0) + '/gün' }; });
  kv('sh-k-bos-c', () => { const c = CK('chokepoint3'); return c && { text: 'yıllık ' + PC(c.yoy) + ' · gemi geçişi, 7G ort.', tone: c.yoy }; });
  kv('sh-k-suez', () => { const c = CK('chokepoint1'); return c && { text: N(c.n7, 0) + '/gün' }; });
  kv('sh-k-suez-c', () => { const c = CK('chokepoint1'); return c && { text: 'yıllık ' + PC(c.yoy) + ' · veri ' + TT.dt(c.last), tone: c.yoy }; });

  // TRPT: Türkiye ports
  const last365 = (a) => a.filter((x) => x.t >= Date.parse(S.last) - 365 * DAY);
  draw('sh-tr-ton', (el) => { const d = last365(S.tr); TT.chart(el, [
    { name: 'İhracat (bin t/gün, 7G)', color: '#2ee66b', width: 2.2, values: d.map((x) => ({ x: D(x.date), y: x.export_7 / 1000 })) },
    { name: 'İthalat (bin t/gün, 7G)', color: '#ff6b6b', width: 2.2, values: d.map((x) => ({ x: D(x.date), y: x.import_7 / 1000 })) },
    { name: 'İhracat, 1Y önce', color: '#2ee66b', dash: true, width: 1, values: d.map((x) => { const y = S.tr.find((z) => z.t === x.t - 364 * DAY); return { x: D(x.date), y: y && y.export_7 != null ? y.export_7 / 1000 : null }; }) }],
  { height: 240, yFmt: (v) => N(v, 0), tipFmt: (v) => N(v, 0) + ' bin t' }); });
  draw('sh-tr-type', (el) => { const d = last365(S.tr); const f = (k, n, c, w) => ({ name: n, color: c, width: w || 1.6, values: d.map((x) => ({ x: D(x.date), y: x[k + '_7'] })) }); TT.chart(el, [f('portcalls', 'Toplam', '#ffa028', 2.4), f('portcalls_general_cargo', 'Genel kargo', '#e8e8e8'), f('portcalls_tanker', 'Tanker', '#ff4545'), f('portcalls_dry_bulk', 'Dökme', '#c86bff'), f('portcalls_container', 'Konteyner', '#3cc8f0'), f('portcalls_roro', 'Ro-Ro', '#2ee66b')], { height: 240, yFmt: (v) => N(v, 0), tipFmt: (v) => N(v, 1) + ' çağrı' }); });
  draw('sh-ports', (tb) => {
    tb.replaceChildren();
    S.ports.slice(0, 25).forEach((r, i) => { const tr = tb.insertRow(); const c = (t, cls) => { const td = tr.insertCell(); td.textContent = t; if (cls) td.className = cls; return td; };
      c((i + 1) + '.', 'mu'); c(r.name, 'hi'); c(N(r.calls, 0), 'r yl'); tone(c(PC(r.calls_y), 'r'), r.calls_y); c(N(r.exp / 1000, 0), 'r'); c(N(r.imp / 1000, 0), 'r'); c(r.imp >= 5000 ? N(r.exp / r.imp, 2) + '×' : '—', 'r'); tone(c(PC(r.ton_y), 'r'), r.ton_y); c(N(r.tank, 0) + '%', 'r mu'); c(N(r.cont, 0) + '%', 'r mu'); });
  });
  draw('sh-ports-s', (el) => { el.textContent = 'son 4 hafta · ' + TT.dt(S.last) + '\'e kadar · tonaj bin t · yıllık = geçen yılın aynı 4 haftası'; });

  // CHKP: chokepoints
  draw('sh-chk', (tb) => {
    if (noChk(tb, 8)) return; tb.replaceChildren();
    S.chk.forEach((r) => { const tr = tb.insertRow(); const c = (t, cls) => { const td = tr.insertCell(); td.textContent = t; if (cls) td.className = cls; return td; };
      const nm = c(r.name, 'hi'); nm.style.color = r.color; c(N(r.n7, 0), 'r yl'); c(N(r.n30, 0), 'r'); c(N(r.n7y, 0), 'r mu'); tone(c(PC(r.yoy), 'r'), r.yoy); c(N(r.tank, 0) + '%', 'r'); c(N(r.cap7 / 1e6, 2) + ' mn', 'r'); c(TT.dt(r.last), 'mu'); });
  });
  draw('sh-chk-yoy', (el) => { if (noChk(el)) return; TT.hbars(el, S.chk.filter((r) => isN(r.yoy)).sort((a, b) => b.yoy - a.yoy).map((r) => ({ label: r.name, v: r.yoy, hl: r.id === 'chokepoint3' })), { lw: 130, rh: 20, fmt: (v) => PC(v) }); });
  draw('sh-bos', (el) => { if (noChk(el)) return; const c = CK('chokepoint3'); if (!c) return; const d = c.d.filter((x) => x.t >= Date.parse(c.last) - 365 * DAY);
    TT.chart(el, [{ name: 'Toplam (7G)', color: '#ff4545', width: 2.4, values: d.map((x) => ({ x: D(x.date), y: x.n_7 })) }, { name: 'Tanker', color: '#ffa028', width: 1.6, values: d.map((x) => ({ x: D(x.date), y: x.tank_7 })) }, { name: 'Kargo', color: '#3cc8f0', width: 1.6, values: d.map((x) => ({ x: D(x.date), y: x.cargo_7 })) },
      { name: 'Toplam, 1Y önce', color: '#ff4545', dash: true, width: 1, values: d.map((x) => { const y = c.d.find((z) => z.t === x.t - 364 * DAY); return { x: D(x.date), y: y ? y.n_7 : null }; }) }], { height: 240, yFmt: (v) => N(v, 0), tipFmt: (v) => N(v, 1) + ' gemi' }); });
  draw('sh-red', (el) => { if (noChk(el)) return; const ids = ['chokepoint1', 'chokepoint4', 'chokepoint6', 'chokepoint7']; TT.chart(el, ids.map(CK).filter(Boolean).map((c) => ({ name: c.name, color: c.color, width: 1.8, values: c.d.filter((x) => x.n_7 != null).map((x) => ({ x: D(x.date), y: x.n_7 })) })), { height: 240, yFmt: (v) => N(v, 0), tipFmt: (v) => N(v, 1) + ' gemi/gün' }); });

  // DTIC: monthly seaborne trade + EVDS external balance
  draw('sh-mon-exp', (el) => TT.bars(el, S.mon.filter((x) => isN(x.exp_y)).map((x) => ({ x: D(x.m + '-01'), y: x.exp_y })), { label: 'Deniz yolu ihracat tonajı, yıllık %', signColor: true, height: 150, yFmt: (v) => N(v, 0) + '%', tipFmt: (v) => PC(v) }));
  draw('sh-mon-imp', (el) => TT.bars(el, S.mon.filter((x) => isN(x.imp_y)).map((x) => ({ x: D(x.m + '-01'), y: x.imp_y })), { label: 'Deniz yolu ithalat tonajı, yıllık %', signColor: true, height: 150, yFmt: (v) => N(v, 0) + '%', tipFmt: (v) => PC(v) }));
  draw('sh-mon-tbl', (tb) => {
    tb.replaceChildren();
    S.mon.slice().reverse().slice(0, 13).forEach((x) => { const tr = tb.insertRow(); const c = (t, cls) => { const td = tr.insertCell(); td.textContent = t; if (cls) td.className = cls; return td; };
      c(x.m, 'hi'); c(N(x.exp / 1e6, 2), 'r yl'); tone(c(PC(x.exp_y), 'r'), x.exp_y); c(N(x.imp / 1e6, 2), 'r'); tone(c(PC(x.imp_y), 'r'), x.imp_y); c(N(x.exp / x.imp, 2) + '×', 'r'); c(N(x.calls, 0), 'r mu'); tone(c(PC(x.calls_y), 'r'), x.calls_y); });
  });
  // EVDS balance of payments, already embedded (not dependent on PortWatch)
  dash.draw('sh-ca', (el) => { const d = dash.data('e_ext'); const s = d.status === 'ok' ? d.data.filter((r) => isN(r.ca)) : []; if (!s.length) return;
    const f = (k, n, c, w, ds) => ({ name: n, color: c, width: w, dash: ds, values: s.filter((r) => isN(r[k])).map((r) => ({ x: D(r.date), y: r[k] / 1000 })) });
    TT.chart(el, [f('ca_12m', 'Cari denge, 12A', '#ffd23c', 2.4), f('energy_12m', 'Enerji dengesi, 12A', '#ff6b6b', 1.6), f('core_12m', 'Altın & enerji hariç, 12A', '#2ee66b', 1.6), f('gold_12m', 'Altın dengesi, 12A', '#ffa028', 1.2, true)], { height: 230, yFmt: (v) => '$' + N(v, 0) + 'mr', tipFmt: (v) => '$' + N(v, 1) + 'mr', refs: [{ y: 0, label: '0' }] }); });

  // AIS: VesselFinder live map in a sandboxed srcdoc iframe
  const AREAS = { BOS: ['İstanbul Boğazı', 41.12, 29.06, 11], CNK: ['Çanakkale', 40.2, 26.45, 10], MRM: ['Marmara · Ambarlı', 40.85, 28.7, 9], IZT: ['İzmit Körfezi', 40.74, 29.65, 11], ALI: ['İzmir · Aliağa', 38.7, 26.85, 10], MER: ['Mersin', 36.75, 34.65, 11], ISK: ['İskenderun · Ceyhan', 36.75, 35.95, 10], KRD: ['Karadeniz', 43.0, 34.0, 6], SUE: ['Süveyş', 30.3, 32.45, 8], BAB: ['Bab el-Mandeb', 12.8, 43.3, 8], HOR: ['Hürmüz', 26.4, 56.4, 8] };
  let area = 'BOS'; try { area = localStorage.getItem('tl-ais') || 'BOS'; } catch (e) { /* ignore */ }
  dash.draw('sh-ais-btn', (el) => {
    if (el.childElementCount) return;
    Object.entries(AREAS).forEach(([k, a]) => { const b = document.createElement('button'); b.type = 'button'; b.dataset.area = k; b.textContent = a[0]; b.setAttribute('aria-pressed', String(k === area)); b.addEventListener('click', () => { area = k; try { localStorage.setItem('tl-ais', k); } catch (e) { /* ignore */ } el.querySelectorAll('button').forEach((x) => x.setAttribute('aria-pressed', String(x.dataset.area === k))); window.TTredraw('sh-ais'); }); el.appendChild(b); });
  });
  dash.draw('sh-ais', (el) => {
    if (el.offsetParent === null || el.dataset.area === area) return;
    el.dataset.area = area; const a = AREAS[area];
    // the map page itself, built the way VesselFinder's aismap.js builds it; ra must be the embedding page's URL (in a srcdoc frame it was about:srcdoc and the map was refused)
    const ra = /^file:/.test(location.href) ? 'testingonly' : encodeURIComponent(location.href.split('#')[0]);
    const src = `https://www.vesselfinder.com/aismap?zoom=${a[3]}&lat=${a[1]}&lon=${a[2]}&width=100%25&height=560&names=${a[3] >= 10}&track=false&fleet=false&fleet_name=false&fleet_hide_old_positions=false&clicktoact=false&store_pos=true&ra=${ra}`;
    const f = document.createElement('iframe'); f.name = 'vesselfinder'; f.title = 'Canlı AIS gemi haritası · ' + a[0]; f.loading = 'lazy'; f.src = src; f.style.cssText = 'width:100%;height:560px;border:0;display:block;background:#0a0a0a';
    const ln = document.createElement('a'); ln.href = 'https://www.vesselfinder.com/'; ln.target = '_blank'; ln.rel = 'noopener'; ln.className = 'note'; ln.textContent = 'Harita görünmüyorsa VesselFinder\'da aç ↗';
    el.replaceChildren(f, ln);
  });
})();
