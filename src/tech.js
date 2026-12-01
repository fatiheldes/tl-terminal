// 1 · EQUITIES › TECH: technical analysis for BIST 100 and Nasdaq-100 (data/heat_bist.txt, data/heat_ndx.txt).
// The morning update computes the indicators from ~3 months of daily OHLCV and one year of weekly bars (fetch/fetch.py):
//   SMA 20/50/200, MACD(12,26,9) and its last signal cross, RSI(14), slow Stochastic(14,3,3), ADX/DMI(14), CCI(20), ATR(14), Bollinger(20,2),
//   volume vs its 20-day average, 52-week high/low, 1D/1W/1M/3M/1Y change.
// The rating combines a trend group (price vs SMA20/50/200, SMA50 vs SMA200, MACD vs signal, DMI direction when ADX ≥ 20) with an
// oscillator group (RSI, Stochastic, CCI extremes), 2:1. It summarises the indicators; it is not a recommendation.
(function () {
  const P = window.TTparse;
  const opt = (f) => (a) => (typeof a.answer === 'string' && !a.answer.trim()) ? [] : f(a);
  ['heat_bist', 'heat_ndx'].forEach((id) => dash.loader(id, { description: '', fn: opt(P.tsv) }));
  const isN = (v) => typeof v === 'number' && isFinite(v);
  const L = d3.formatLocale({ decimal: '.', thousands: ',', grouping: [3], currency: ['', ''] });
  const N = (v, d) => isN(v) ? L.format(',.' + (d == null ? 2 : d) + 'f')(v) : '—';
  const PC = (v, d) => isN(v) ? (v > 0 ? '+' : v < 0 ? '−' : '') + N(Math.abs(v), d == null ? 1 : d) + '%' : '—';
  const UNI = { heat_bist: 'BIST 100', heat_ndx: 'Nasdaq-100' };
  const st = { u: 'heat_bist', color: 'rating', screen: '', q: '', qRaw: '', sort: 'rating', dir: -1 };
  try { const s = JSON.parse(localStorage.getItem('tl-tech') || '{}'); if (UNI[s.u]) st.u = s.u; if (s.color) st.color = s.color; } catch (e) { /* ignore */ }
  const save = () => { try { localStorage.setItem('tl-tech', JSON.stringify({ u: st.u, color: st.color })); } catch (e) { /* ignore */ } };

  // ---- per-stock derived fields
  const sgn = (b) => (b ? 1 : -1);
  function derive(r) {
    const o = Object.assign({}, r), px = r.price;
    const ma = [];
    if (isN(r.sma20)) ma.push(sgn(px > r.sma20));
    if (isN(r.sma50)) ma.push(sgn(px > r.sma50));
    if (isN(r.sma200)) ma.push(sgn(px > r.sma200));
    if (isN(r.sma50) && isN(r.sma200)) ma.push(sgn(r.sma50 > r.sma200));
    if (isN(r.macd) && isN(r.macd_signal)) ma.push(r.macd > r.macd_signal ? 1 : r.macd < r.macd_signal ? -1 : 0);
    if (isN(r.adx) && isN(r.pdi) && isN(r.mdi)) ma.push(r.adx >= 20 ? sgn(r.pdi > r.mdi) : 0);
    const osc = [];
    if (isN(r.rsi)) osc.push(r.rsi < 30 ? 1 : r.rsi > 70 ? -1 : 0);
    if (isN(r.stoch_k) && isN(r.stoch_d)) osc.push(r.stoch_k < 20 && r.stoch_k > r.stoch_d ? 1 : r.stoch_k > 80 && r.stoch_k < r.stoch_d ? -1 : 0);
    if (isN(r.cci)) osc.push(r.cci < -100 ? 1 : r.cci > 100 ? -1 : 0);
    const avg = (a) => (a.length ? d3.mean(a) : 0);
    o.ma_r = avg(ma); o.osc_r = avg(osc); o.rating = ma.length ? (2 * o.ma_r + o.osc_r) / 3 : null;
    o.vs50 = isN(r.sma50) ? (px / r.sma50 - 1) * 100 : null; o.vs200 = isN(r.sma200) ? (px / r.sma200 - 1) * 100 : null;
    o.pos52 = isN(r.hi52) && isN(r.lo52) && r.hi52 > r.lo52 ? (px - r.lo52) / (r.hi52 - r.lo52) * 100 : null;
    const up = (a, b) => isN(a) && isN(b) && a > b;
    o.trend = up(px, r.sma20) && up(r.sma20, r.sma50) && up(r.sma50, r.sma200) ? 'Strong up' : up(px, r.sma50) && up(r.sma50, r.sma200) ? 'Up'
      : up(r.sma20, px) && up(r.sma50, r.sma20) && up(r.sma200, r.sma50) ? 'Strong down' : up(r.sma50, px) && up(r.sma200, r.sma50) ? 'Down' : 'Range';
    return o;
  }
  const LABEL = (v) => !isN(v) ? '—' : v >= 0.5 ? 'Strong bullish' : v >= 0.15 ? 'Bullish' : v > -0.15 ? 'Neutral' : v > -0.5 ? 'Bearish' : 'Strong bearish';
  const PAL = { 4: '#0f7a35', 3: '#159a45', 2: '#1f6b3c', 1: '#244d34', 0: '#3a3a3a', '-1': '#5a2a2a', '-2': '#7a2a2a', '-3': '#a12a2a', '-4': '#c42020' };
  const CM = { rating: ['rating', 0.25, 'Rating'], d1: ['chg1d', 1, '1D %'], w1: ['chg5d', 2.5, '1W %'], m1: ['chg1m', 5, '1M %'] };
  const bucket = (x) => { const [k, step] = CM[st.color]; return isN(x[k]) ? Math.max(-4, Math.min(4, Math.round(x[k] / step))) : 0; };
  const data = (id) => { const d = dash.data(id || st.u); return d.status === 'ok' && Array.isArray(d.data) ? d.data.filter((r) => r.symbol && isN(r.price)).map(derive) : []; };
  const meta = (id) => { const t = (window.TT_RAW && window.TT_RAW[id || st.u]) || ''; const m = /updated:\s*(\d{4})-(\d\d)-(\d\d) (\d\d:\d\d)/.exec(t); return m ? m[3] + '.' + m[2] + ' ' + m[4] : ''; };

  const SCREENS = [['', 'All stocks'], ['bull', 'Rating bullish'], ['bear', 'Rating bearish'], ['above', 'Above SMA20, 50 and 200'], ['below', 'Below SMA20, 50 and 200'],
    ['golden', 'SMA50 above SMA200'], ['death', 'SMA50 below SMA200'], ['macdup', 'MACD bullish cross (≤5 days)'], ['macddn', 'MACD bearish cross (≤5 days)'],
    ['trend', 'Strong trend (ADX ≥ 25)'], ['ob', 'Overbought (RSI ≥ 70 or Stoch ≥ 80)'], ['os', 'Oversold (RSI ≤ 30 or Stoch ≤ 20)'],
    ['nearhi', 'Within 3% of 52-week high'], ['nearlo', 'Within 3% of 52-week low'], ['vol', 'Volume ≥ 2× 20-day average'], ['squeeze', 'Bollinger squeeze (narrowest 10%)']];
  function screened() {
    let r = data(); const s = st.screen;
    const sq = s === 'squeeze' ? d3.quantile(r.map((x) => x.bb_width).filter(isN).sort(d3.ascending), 0.1) : null;
    const f = { bull: (x) => x.rating >= 0.15, bear: (x) => x.rating <= -0.15, above: (x) => x.price > x.sma20 && x.price > x.sma50 && x.price > x.sma200,
      below: (x) => x.price < x.sma20 && x.price < x.sma50 && x.price < x.sma200, golden: (x) => x.sma50 > x.sma200, death: (x) => x.sma50 < x.sma200,
      macdup: (x) => x.macd_cross > 0, macddn: (x) => x.macd_cross < 0, trend: (x) => x.adx >= 25, ob: (x) => x.rsi >= 70 || x.stoch_k >= 80,
      os: (x) => x.rsi <= 30 || x.stoch_k <= 20, nearhi: (x) => x.price >= 0.97 * x.hi52, nearlo: (x) => x.price <= 1.03 * x.lo52, vol: (x) => x.vol_ratio >= 2,
      squeeze: (x) => isN(x.bb_width) && x.bb_width <= sq }[s];
    if (f) r = r.filter(f);
    if (st.q) r = r.filter((x) => (x.symbol + ' ' + (x.name || '')).toLocaleUpperCase('tr').includes(st.q));
    const k = st.sort;
    if (k === 'symbol' || k === 'name' || k === 'trend') return r.sort((a, b) => st.dir * String(a[k] || '').localeCompare(String(b[k] || ''), 'tr'));
    return r.sort((a, b) => (isN(a[k]) ? (isN(b[k]) ? st.dir * (a[k] - b[k]) : -1) : (isN(b[k]) ? 1 : 0))); // dir −1 = descending; blanks last
  }
  document.addEventListener('tt-universe', (e) => { if (UNI[e.detail]) { st.u = e.detail; save(); } });
  const redraw = () => ['tc-ctl', 'tc-grid', 'tc-leg', 'tc-tbl', 'tc-dist', 'tc-breadth', 'tc-k-adv', 'tc-k-adv-c', 'tc-k-ma', 'tc-k-ma-c', 'tc-k-gc', 'tc-k-gc-c', 'tc-k-hl', 'tc-k-hl-c', 'tc-k-adx', 'tc-k-adx-c', 'tc-k-rt', 'tc-k-rt-c', 'tc-sub'].forEach((n) => window.TTredraw && window.TTredraw(n));

  // ---- controls
  dash.draw('tc-ctl', (el) => {
    el.replaceChildren();
    const lab = (t) => { const s = document.createElement('span'); s.className = 'mu'; s.textContent = t; s.style.margin = '0 4px 0 8px'; el.appendChild(s); };
    const btn = (label, on, fn) => { const b = document.createElement('button'); b.type = 'button'; b.textContent = label; b.setAttribute('aria-pressed', String(on)); b.addEventListener('click', fn); el.appendChild(b); };
    lab('Universe:'); Object.entries(UNI).forEach(([k, v]) => btn(v, st.u === k, () => { st.u = k; save(); redraw(); }));
    lab('Colour:'); Object.entries(CM).forEach(([k, v]) => btn(v[2], st.color === k, () => { st.color = k; save(); redraw(); }));
    lab('Screen:');
    const sel = document.createElement('select'); sel.className = 'ht-q'; sel.setAttribute('aria-label', 'Technical screen'); sel.style.width = '230px';
    SCREENS.forEach(([k, v]) => { const o = document.createElement('option'); o.value = k; o.textContent = v; o.selected = st.screen === k; sel.appendChild(o); });
    sel.addEventListener('change', () => { st.screen = sel.value; ['tc-grid', 'tc-tbl', 'tc-sub'].forEach((n) => window.TTredraw(n)); }); el.appendChild(sel);
    const q = document.createElement('input'); q.type = 'search'; q.placeholder = 'search symbol / name'; q.className = 'ht-q'; q.value = st.qRaw; q.setAttribute('aria-label', 'Search stocks');
    q.addEventListener('input', () => { st.qRaw = q.value; st.q = q.value.trim().toLocaleUpperCase('tr'); ['tc-grid', 'tc-tbl', 'tc-sub'].forEach((n) => window.TTredraw(n)); }); el.appendChild(q);
  });
  dash.draw('tc-sub', (el) => { const r = data(), s = screened(); const u = meta(); el.textContent = UNI[st.u] + ' · ' + (s.length === r.length ? r.length + ' stocks' : s.length + ' of ' + r.length + ' stocks') + (u ? ' · data ' + u : ''); });

  // ---- breadth KPIs
  const share = (r, f) => (r.length ? r.filter(f).length / r.length * 100 : null);
  const kv = (name, fn) => dash.draw(name, (el) => { const r = data(); el.textContent = r.length ? fn(r) : '—'; });
  kv('tc-k-adv', (r) => r.filter((x) => x.chg1d > 0).length + ' / ' + r.filter((x) => x.chg1d < 0).length);
  kv('tc-k-adv-c', (r) => 'advancers / decliners · ' + UNI[st.u] + ' · median 1D ' + PC(d3.median(r, (x) => x.chg1d)));
  kv('tc-k-ma', (r) => N(share(r, (x) => x.price > x.sma50), 0) + '%');
  kv('tc-k-ma-c', (r) => 'above SMA50 · SMA20 ' + N(share(r, (x) => x.price > x.sma20), 0) + '% · SMA200 ' + N(share(r, (x) => x.price > x.sma200), 0) + '%');
  kv('tc-k-gc', (r) => N(share(r, (x) => x.sma50 > x.sma200), 0) + '%');
  kv('tc-k-gc-c', (r) => 'SMA50 above SMA200 · MACD crosses ≤5d ↑' + r.filter((x) => x.macd_cross > 0).length + ' ↓' + r.filter((x) => x.macd_cross < 0).length);
  kv('tc-k-hl', (r) => r.filter((x) => x.price >= 0.97 * x.hi52).length + ' / ' + r.filter((x) => x.price <= 1.03 * x.lo52).length);
  kv('tc-k-hl-c', () => 'within 3% of 52W high / low');
  kv('tc-k-adx', (r) => N(d3.median(r, (x) => x.adx), 1));
  kv('tc-k-adx-c', (r) => 'median ADX · trending (≥25) up ' + r.filter((x) => x.adx >= 25 && x.pdi > x.mdi).length + ' · down ' + r.filter((x) => x.adx >= 25 && x.mdi > x.pdi).length);
  kv('tc-k-rt', (r) => { const m = d3.mean(r, (x) => x.rating); return (m > 0 ? '+' : '') + N(m, 2); });
  kv('tc-k-rt-c', (r) => LABEL(d3.mean(r, (x) => x.rating)) + ' on average · bullish ' + r.filter((x) => x.rating >= 0.15).length + ' · bearish ' + r.filter((x) => x.rating <= -0.15).length);

  // ---- heatmap tiles
  dash.draw('tc-grid', (el) => {
    el.replaceChildren(); const all = data();
    if (!all.length) { const p = document.createElement('div'); p.className = 'tt-empty'; p.textContent = 'No technical data yet: it arrives with the 09:35 weekday update (data/' + st.u + '.txt).'; el.appendChild(p); return; }
    const r = screened().slice().sort((a, b) => (isN(b.rating) ? b.rating : -9) - (isN(a.rating) ? a.rating : -9));
    if (!r.length) { const p = document.createElement('div'); p.className = 'tt-empty'; p.textContent = 'No stock matches this screen.'; el.appendChild(p); return; }
    r.forEach((x) => {
      const t = document.createElement('div'); t.className = 'ht-tile'; t.style.background = PAL[String(bucket(x))];
      t.title = x.symbol + (x.name ? ' · ' + x.name : '') + '\nLast ' + N(x.price) + ' · 1D ' + PC(x.chg1d) + ' · 1W ' + PC(x.chg5d) + ' · 1M ' + PC(x.chg1m) + ' · 1Y ' + PC(x.chg1y)
        + '\nRating ' + N(x.rating, 2) + ' (' + LABEL(x.rating) + ') · trend ' + x.trend
        + '\nvs SMA50 ' + PC(x.vs50) + ' · vs SMA200 ' + PC(x.vs200) + '\nMACD hist ' + N(x.macd_hist, 3) + (x.macd_cross ? ' · ' + (x.macd_cross > 0 ? 'bullish' : 'bearish') + ' cross ' + Math.abs(x.macd_cross) + 'd ago' : '')
        + '\nADX ' + N(x.adx, 1) + ' (+DI ' + N(x.pdi, 1) + ' / −DI ' + N(x.mdi, 1) + ') · RSI ' + N(x.rsi, 1) + ' · Stoch ' + N(x.stoch_k, 0) + '/' + N(x.stoch_d, 0) + ' · CCI ' + N(x.cci, 0)
        + '\nATR ' + N(x.atr_pct, 1) + '% · Bollinger %B ' + N(x.bb_pctb, 2) + ' · volume ' + N(x.vol_ratio, 1) + '× · 52W range ' + N(x.pos52, 0) + '%';
      const s = document.createElement('b'); s.textContent = x.symbol;
      const v = document.createElement('span'); v.textContent = st.color === 'rating' ? (isN(x.rating) ? (x.rating > 0 ? '+' : '') + N(x.rating, 2) : '—') : PC(x[CM[st.color][0]]);
      const z = document.createElement('i'); z.textContent = st.color === 'rating' ? '1D ' + PC(x.chg1d) : x.trend;
      t.append(s, v, z); el.appendChild(t);
    });
  });
  dash.draw('tc-leg', (el) => {
    el.replaceChildren(); const [, step] = CM[st.color];
    const f = (v) => st.color === 'rating' ? (v > 0 ? '+' : '') + N(v, 2) : PC(v, step < 2 ? 1 : 1);
    [['4', '≥ ' + f(3.5 * step)], ['2', f(1.5 * step) + ' … ' + f(2.5 * step)], ['0', '± ' + (st.color === 'rating' ? N(step / 2, 2) : N(step / 2, 1) + '%')], ['-2', f(-2.5 * step) + ' … ' + f(-1.5 * step)], ['-4', '≤ ' + f(-3.5 * step)]]
      .forEach(([k, t]) => { const s = document.createElement('span'); const i = document.createElement('i'); i.style.background = PAL[k]; s.append(i, document.createTextNode(t)); el.appendChild(s); });
    const s = document.createElement('span'); s.textContent = st.color === 'rating' ? '· tiles sorted by rating · hover for all indicators' : '· tiles sorted by rating'; el.appendChild(s);
  });

  // ---- distribution and breadth bars
  dash.draw('tc-dist', (el) => {
    const r = data(); if (!r.length) { el.replaceChildren(); return; }
    const B = [['Strong bullish', (v) => v >= 0.5], ['Bullish', (v) => v >= 0.15 && v < 0.5], ['Neutral', (v) => v > -0.15 && v < 0.15], ['Bearish', (v) => v > -0.5 && v <= -0.15], ['Strong bearish', (v) => v <= -0.5]];
    TT.hbars(el, B.map(([l, f]) => ({ label: l, v: r.filter((x) => isN(x.rating) && f(x.rating)).length })), { lw: 110, rh: 22, fmt: (v) => N(v, 0) + ' stocks' });
  });
  dash.draw('tc-breadth', (el) => {
    const r = data(); if (!r.length) { el.replaceChildren(); return; }
    const items = [['Price > SMA20', (x) => x.price > x.sma20], ['Price > SMA50', (x) => x.price > x.sma50], ['Price > SMA200', (x) => x.price > x.sma200], ['SMA50 > SMA200', (x) => x.sma50 > x.sma200],
      ['MACD > signal', (x) => x.macd > x.macd_signal], ['+DI > −DI', (x) => x.pdi > x.mdi], ['RSI > 50', (x) => x.rsi > 50], ['Stochastic %K > 50', (x) => x.stoch_k > 50]];
    TT.hbars(el, items.map(([l, f]) => ({ label: l, v: share(r, f) - 50 })), { lw: 130, rh: 20, fmt: (v) => N(v + 50, 0) + '%', refs: [{ v: 0, label: '50%', color: '#888' }] });
  });

  // ---- screener table (click a header to sort)
  const COLS = [['symbol', 'Symbol', 's'], ['name', 'Name', 's'], ['price', 'Last', 'n'], ['chg1d', '1D', 'p'], ['chg5d', '1W', 'p'], ['chg1m', '1M', 'p'], ['chg3m', '3M', 'p'], ['chg1y', '1Y', 'p'],
    ['rating', 'Rating', 'r'], ['trend', 'Trend', 's'], ['vs50', 'vs SMA50', 'p'], ['vs200', 'vs SMA200', 'p'], ['macd_hist', 'MACD', 'm'], ['rsi', 'RSI', 'o'], ['stoch_k', 'Stoch %K', 'o'],
    ['adx', 'ADX', 'a'], ['cci', 'CCI', 'c'], ['atr_pct', 'ATR %', 'n1'], ['bb_pctb', 'BB %B', 'b'], ['vol_ratio', 'Vol ×', 'v'], ['pos52', '52W pos.', 'w']];
  dash.draw('tc-tbl', (el) => {
    el.replaceChildren(); const r = screened(); if (!data().length) return;
    const tb = document.createElement('table'); tb.className = 'tb sticky tc-tb'; const th = tb.createTHead().insertRow();
    COLS.forEach(([k, t, ty]) => { const c = document.createElement('th'); c.textContent = t + (st.sort === k ? (st.dir < 0 ? ' ▼' : ' ▲') : ''); if (ty !== 's') c.className = 'r'; c.style.cursor = 'pointer'; c.title = 'Sort by ' + t;
      c.addEventListener('click', () => { if (st.sort === k) st.dir *= -1; else { st.sort = k; st.dir = ty === 's' ? 1 : -1; } window.TTredraw('tc-tbl'); }); th.appendChild(c); });
    const body = tb.createTBody();
    r.forEach((x) => { const tr = body.insertRow(); COLS.forEach(([k, , ty]) => { const td = tr.insertCell(); const v = x[k];
      if (ty === 's') { td.textContent = v || ''; td.className = k === 'symbol' ? 'hi' : 'mu'; if (k === 'symbol') td.style.fontWeight = 700; if (k === 'name') { td.style.fontSize = '10.5px'; td.style.maxWidth = '210px'; td.style.overflow = 'hidden'; td.style.textOverflow = 'ellipsis'; td.style.whiteSpace = 'nowrap'; td.title = v || ''; }
        if (k === 'trend') td.className = /up/i.test(v) ? 'up' : /down/i.test(v) ? 'dn' : 'mu'; return; }
      td.className = 'r';
      if (ty === 'n') { td.textContent = N(v); td.classList.add('yl'); }
      else if (ty === 'n1') td.textContent = N(v, 1);
      else if (ty === 'p') { td.textContent = PC(v); td.classList.toggle('up', v > 0); td.classList.toggle('dn', v < 0); }
      else if (ty === 'r') { td.textContent = isN(v) ? (v > 0 ? '+' : '') + N(v, 2) + ' ' + LABEL(v) : '—'; td.style.color = v >= 0.15 ? 'var(--up)' : v <= -0.15 ? 'var(--dn)' : 'var(--mu)'; td.style.whiteSpace = 'nowrap'; }
      else if (ty === 'm') { td.textContent = N(v, isN(v) && Math.abs(v) < 1 ? 3 : 2) + (x.macd_cross ? (x.macd_cross > 0 ? ' ↑' : ' ↓') + Math.abs(x.macd_cross) + 'd' : ''); td.classList.toggle('up', v > 0); td.classList.toggle('dn', v < 0); td.title = 'MACD − signal; ↑/↓ = signal-line cross n days ago'; }
      else if (ty === 'o') { td.textContent = N(v, 0); const hi = k === 'rsi' ? 70 : 80, lo = k === 'rsi' ? 30 : 20; if (v >= hi) td.classList.add('dn'); else if (v <= lo) td.classList.add('up'); }
      else if (ty === 'a') { td.textContent = N(v, 0) + (isN(x.pdi) && isN(x.mdi) ? (x.pdi > x.mdi ? ' ▲' : ' ▼') : ''); if (v >= 25) td.classList.add(x.pdi > x.mdi ? 'up' : 'dn'); td.title = '+DI ' + N(x.pdi, 1) + ' / −DI ' + N(x.mdi, 1); }
      else if (ty === 'c') { td.textContent = N(v, 0); if (v >= 100) td.classList.add('dn'); else if (v <= -100) td.classList.add('up'); }
      else if (ty === 'b') { td.textContent = N(v, 2); if (v > 1) td.classList.add('dn'); else if (v < 0) td.classList.add('up'); }
      else if (ty === 'v') { td.textContent = isN(v) ? N(v, 1) + '×' : '—'; if (v >= 2) td.classList.add('yl'); }
      else if (ty === 'w') { td.textContent = isN(v) ? N(v, 0) + '%' : '—'; }
    }); });
    el.appendChild(tb);
  });
})();
