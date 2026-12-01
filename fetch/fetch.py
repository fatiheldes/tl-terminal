"""Refresh data/*.txt for the TL Terminal page without an LLM.

Calls the public Borsa MCP server (https://borsa.surucu.dev/mcp) directly. Borsa tool answers are
written verbatim (as the Claude connector returned them); EVDS series are fetched through Borsa's
get_evds_data tool and rewritten into the EVDS-connector markdown table the page parses.
Web-compiled files (wgb, news, kap, gundem, lig) and manual snapshots are not touched.

Usage: python fetch/fetch.py [--mode auto|morning|intraday] [--dry-run]
"""
import argparse
import asyncio
import calendar
import datetime as dt
import json
import pathlib
import re
import sys
import time
from zoneinfo import ZoneInfo

from fastmcp import Client

import news

URL = 'https://borsa.surucu.dev/mcp'
ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / 'data'
IST = ZoneInfo('Europe/Istanbul')
NOW = dt.datetime.now(IST)
TODAY = NOW.date()
MCODES = 'FGHJKMNQUVXZ'
LOG = []  # (file, status, note)
DRY = False
SEM = asyncio.Semaphore(2)
QUICK = False  # half-hourly runs: market quotes and news only
# files a quick run refreshes (everything else changes at most daily: EVDS, return windows, long histories)
QUICK_FILES = {'fx', 'crypto', 'bist', 'bist_quotes', 'gainers', 'losers', 'us_quotes', 'gq1', 'gq2', 'gq3', 'fxq1', 'fxq2', 'futs1', 'futs2',
               'struct', 'volq1', 'volq2', 'futq', 'futs_spot', 'cmq1', 'cmq2', 'cmc_cl', 'cmc_bz', 'cmc_ng', 'etq1', 'etq2', 'etq3', 'etq4',
               'wiq1', 'wiq2', 'wiq3', 'b30q1', 'b30q2', 'b30q3', 'bsq1', 'bsq2', 'pmq1', 'pmq2', 'pmq3', 'pmqt', 'nav_q', 'xu100_daily',
               'usd', 'gold_hist', 'tech', 'cal_this', 'cal_global'}
RETRY = []  # calls to try once more at the end of the run
SECOND_PASS = False


# ---------------------------------------------------------------- helpers
def iso(d):
    return d.isoformat()


def minus_months(d, n):
    y, m = d.year, d.month - n
    while m <= 0:
        m += 12
        y -= 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def first_of_month_ago(n):
    return minus_months(TODAY.replace(day=1), n)


def add_months(y, m, k):
    t = y * 12 + (m - 1) + k
    return t // 12, t % 12 + 1


def contract(root, y, m, suffix):
    return f'{root}{MCODES[m - 1]}{y % 100:02d}.{suffix}'


def text_of(res):
    out = []
    for b in getattr(res, 'content', None) or []:
        t = getattr(b, 'text', None)
        if t:
            out.append(t)
    return '\n'.join(out)


def save(name, text, note=''):
    p = DATA / f'{name}.txt'
    old = p.read_text(encoding='utf-8') if p.exists() else None
    if old == text:
        LOG.append((name, 'same', note))
        return
    p.write_text(text, encoding='utf-8')
    LOG.append((name, 'updated', note))


def keep(name, why):
    LOG.append((name, 'KEPT', why[:160].replace('\n', ' ')))


def tsv_block(text):
    m = re.search(r'```tsv\s*\n([\s\S]*?)```', text)
    if not m:
        return None, None
    lines = [l for l in m.group(1).split('\n') if l.strip()]
    return lines[0].split('\t'), [l.split('\t') for l in lines[1:]]


def replace_tsv(text, head, rows):
    body = '\n'.join(['\t'.join(head)] + ['\t'.join(r) for r in rows])
    return re.sub(r'```tsv\s*\n[\s\S]*?```', lambda _: '```tsv\n' + body + '\n```', text, count=1)


async def call(client, tool, args, tries=4):
    last = ''
    for i in range(tries):
        try:
            async with SEM:  # a fresh session per call: a 503 then only costs this call, not the whole run
                async with Client(URL, timeout=180) as c:
                    res = await c.call_tool(tool, args, timeout=180, raise_on_error=False)
            t = text_of(res)
            if getattr(res, 'is_error', False):
                raise RuntimeError('tool error: ' + t[:200])
            if not t.strip():
                last = 'empty answer'
            elif re.search(r'service unavailable|internal server error|rate limit', t, re.I) and '```tsv' not in t:
                last = t[:200]
            else:
                return t
        except Exception as e:  # noqa: BLE001
            last = f'{type(e).__name__}: {e}'
        if i < tries - 1:
            await asyncio.sleep(15 * 2 ** i)
    raise RuntimeError(last)


def ok_quote(t):
    m = re.search(r'^successful_count:\s*(\d+)', t, re.M)
    return not (m and m.group(1) == '0')


async def borsa(client, name, tool, args, check=ok_quote, post=None):
    if QUICK and name not in QUICK_FILES:
        return None
    try:
        t = await call(client, tool, args)
    except Exception as e:  # noqa: BLE001
        keep(name, str(e))
        if not SECOND_PASS:
            RETRY.append((name, lambda: borsa(client, name, tool, args, check, post)))
        return None
    if check and not check(t):
        keep(name, 'tool returned no data: ' + t[:120])
        return None
    if post:
        try:
            t = post(t)
        except Exception as e:  # noqa: BLE001
            keep(name, f'post-processing failed: {e}')
            return None
        if t is None:
            keep(name, 'post-processing rejected the answer')
            return None
    save(name, t)
    return t


# ---------------------------------------------------------------- history shortening
def shorten(t):
    head, rows = tsv_block(t)
    if not head or 'data' not in head:
        return t
    di = head.index('data')
    drop = head.index('warnings') if 'warnings' in head else None
    out = []
    for r in rows:
        r = r + [''] * (len(head) - len(r))
        try:
            bars = json.loads(r[di])
            r[di] = json.dumps([{'date': str(b.get('date'))[:10], 'close': b.get('close')} for b in bars], ensure_ascii=False)
        except Exception:  # noqa: BLE001
            pass
        if drop is not None:
            r = r[:drop] + r[drop + 1:]
        out.append(r)
    h = head if drop is None else head[:drop] + head[drop + 1:]
    return replace_tsv(t, h, out)


def drop_unpriced(t):
    """Futures curves: drop contracts that came back without a price."""
    head, rows = tsv_block(t)
    if not head:
        return None
    si, pi = head.index('symbol'), head.index('current_price')
    good = [r for r in rows if len(r) > pi and r[si].strip() and r[pi].strip() not in ('', 'nan')]
    if len(good) < 3:
        return None
    t = replace_tsv(t, head, good)
    t = re.sub(r'^symbols:.*$', 'symbols: ' + ', '.join(r[si] for r in good), t, count=1, flags=re.M)
    t = re.sub(r'^successful_count:.*$', f'successful_count: {len(good)}', t, count=1, flags=re.M)
    return t


# ---------------------------------------------------------------- EVDS via Borsa get_evds_data
def fmt_date(d, kind):
    if kind in ('d', 'w'):
        return d.strftime('%d-%m-%Y')
    if kind == 'm':
        return f'{d.year}-{d.month}'
    if kind == 'q':
        return f'{d.year}-Q{(d.month - 1) // 3 + 1}'
    return str(d.year)


def parse_evds(t):
    head, rows = tsv_block(t)
    if head:
        return [h.strip() for h in head], rows
    # single-observation layout: "Date: ...", "CODE: value"
    kv = dict(re.findall(r'^([A-Za-z0-9_.]+):\s*(.*)$', t.split('## veriler', 1)[-1], re.M))
    if 'Date' not in kv:
        return None, None
    keys = ['Date'] + [k for k in kv if k.startswith('TP.')]
    return keys, [[kv[k] for k in keys]]


async def evds(client, name, codes, start, kind, freq=None):
    if QUICK:
        return None
    freq = freq or {'d': 'workday', 'w': 'weekly', 'm': 'monthly', 'q': 'quarterly', 'a': 'annual'}[kind]
    args = {'action': 'multi_series', 'series_codes': codes, 'start_date': iso(start), 'end_date': iso(TODAY),
            'frequency': freq, 'limit': 5000, 'decimals': 6}
    if kind == 'w':
        args['aggregation'] = 'last'
    try:
        t = await call(client, 'get_evds_data', args)
    except Exception as e:  # noqa: BLE001
        keep(name, str(e))
        if not SECOND_PASS:
            RETRY.append((name, lambda: evds(client, name, codes, start, kind, freq)))
        return None
    head, rows = parse_evds(t)
    if not head or not rows:
        keep(name, 'no table in answer: ' + t[:160])
        return None
    idx = {h: i for i, h in enumerate(head)}
    missing = [c for c in codes if c not in idx]
    if len(missing) == len(codes):
        keep(name, 'no requested series in answer')
        return None
    oldv = old_table(name) if missing else {}
    cols = ['Tarih'] + (['YEARWEEK'] if kind == 'w' else []) + [c.replace('.', '_') for c in codes]
    out, seen = [], set()
    for r in rows:
        try:
            d = dt.date.fromisoformat(r[idx['Date']].strip()[:10])
        except ValueError:
            continue
        if kind == 'w':
            d = d + dt.timedelta(days=4 - d.weekday())  # EVDS labels weekly data on Fridays
        label = fmt_date(d, kind)
        if label in seen:
            continue
        seen.add(label)
        vals = []
        for c in codes:
            if c in missing:  # series the server did not return: carry the previous file's value for this date
                vals.append(oldv.get(label, {}).get(c.replace('.', '_'), ''))
                continue
            v = r[idx[c]].strip() if idx[c] < len(r) else ''
            vals.append('' if v.lower() in ('nan', 'none', 'null', '') else v)
        if not any(vals) and kind != 'd':
            continue
        cells = [label] + ([f'{d.isocalendar()[0]}-{d.isocalendar()[1]}'] if kind == 'w' else []) + vals
        out.append('| ' + ' | '.join(cells) + ' |')
    if not out:
        keep(name, 'answer had no dated rows')
        return None
    text = (f'Bugünün tarihi: {TODAY.strftime("%d-%m-%Y")}\n\n'
            + '| ' + ' | '.join(cols) + ' |\n'
            + '| ' + ' | '.join(['---'] * len(cols)) + ' |\n'
            + '\n'.join(out) + f'\n\n({len(out)} satır.)\n')
    save(name, text, ('kept old values for ' + ', '.join(missing)) if missing else '')
    return text


def old_table(name):
    p = DATA / f'{name}.txt'
    if not p.exists():
        return {}
    lines = [l for l in p.read_text(encoding='utf-8').split('\n') if l.startswith('|')]
    if len(lines) < 3:
        return {}
    cells = lambda l: [x.strip() for x in l.strip().strip('|').split('|')]  # noqa: E731
    head = cells(lines[0])
    return {r[0]: dict(zip(head, r)) for r in map(cells, lines[2:])}


def trb_maturity(code):
    m = re.search(r'TRB(\d{2})(\d{2})(\d{2})', code)
    return dt.date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None


async def refresh_bill_list(client, morning):
    p = DATA / 'bills_codes.txt'
    cur = [c for c in p.read_text().strip().split('-TP.') if c]
    cur = [c if c.startswith('TP.') else 'TP.' + c for c in cur]
    soon = any((trb_maturity(c) - TODAY).days < 7 for c in cur if trb_maturity(c))
    if not (morning or soon):
        return cur
    try:
        t = await call(client, 'get_evds_data', {'action': 'series_list', 'datagroup_code': 'bie_pydibs', 'limit': 5000})
    except Exception as e:  # noqa: BLE001
        keep('bills_codes', 'series_list failed: ' + str(e))
        return cur
    cands = sorted({c for c in re.findall(r'TP\.TRB\d{6}T\d+(?:\.ORAN)?', t) if not c.endswith('.ORAN')})
    cands = [c for c in cands if trb_maturity(c) and (trb_maturity(c) - TODAY).days >= 7]
    live = []
    for i in range(0, len(cands), 20):
        chunk = cands[i:i + 20]
        try:
            a = await call(client, 'get_evds_data', {'action': 'multi_series', 'series_codes': chunk,
                                                     'start_date': iso(TODAY - dt.timedelta(days=7)), 'end_date': iso(TODAY),
                                                     'frequency': 'workday', 'limit': 50})
        except Exception:  # noqa: BLE001
            continue
        head, rows = parse_evds(a)
        if not head:
            continue
        for c in chunk:
            if c in head:
                j = head.index(c)
                recent = [r for r in rows if j < len(r) and r[j].strip().lower() not in ('', 'nan')
                          and (TODAY - dt.date.fromisoformat(r[0][:10])).days <= 5]
                if recent:
                    live.append(c)
    live = sorted(live, key=trb_maturity)[:6]
    if not live:
        keep('bills_codes', f'no qualifying bills among {len(cands)} candidates')
        return cur
    save('bills_codes', '-'.join(live) + '\n', 'changed' if live != cur else '')
    return live


# ---------------------------------------------------------------- heatmap
def n4(v):
    if v is None or v == '':
        return ''
    try:
        x = round(float(v), 4)
    except (TypeError, ValueError):
        return ''
    return str(int(x)) if x == int(x) else repr(x)


def components(t):
    head, rows = tsv_block(t)
    out = []
    if head:
        h = [x.strip().lower() for x in head]
        si = next((i for i, x in enumerate(h) if x in ('symbol', 'code', 'ticker')), None)
        ni = next((i for i, x in enumerate(h) if x in ('name', 'company', 'title')), None)
        if si is not None:
            for r in rows:
                if si < len(r) and r[si].strip():
                    out.append((r[si].strip(), r[ni].strip() if ni is not None and ni < len(r) else ''))
    if not out:
        for m in re.finditer(r'"symbol":\s*"([^"]+)"(?:,\s*"name":\s*"([^"]*)")?', t):
            out.append((m.group(1), m.group(2) or ''))
    return out


async def heatmap(client, name, code, market):
    try:
        t = await call(client, 'get_index_data', {'code': code, 'market': market, 'include_components': True})
    except Exception as e:  # noqa: BLE001  (the constituent list rarely changes: fall back to the file's)
        t = str(e)
    comps = components(t)
    if len(comps) < 20:  # fall back to the universe already in the file
        head, rows = tsv_block((DATA / f'{name}.txt').read_text(encoding='utf-8'))
        comps = [(r[0], r[1]) for r in rows or [] if len(r) > 1]
    if len(comps) < 20:
        keep(name, f'only {len(comps)} components parsed: ' + t[:200])
        return
    names = dict(comps)
    syms = list(dict.fromkeys(s for s, _ in comps))
    # Indicators are computed here from ~3 months of daily closes, the same way for BIST and Nasdaq: the tool's own
    # technical output had a flat MACD signal for US stocks and a constant "yatay" trend for BIST.
    # The server returns daily bars only for windows of at most 30 days (31-180 days come back weekly, longer monthly):
    # ~3 months of daily OHLCV from three 29-day windows, one year of weekly bars from two 179-day windows.
    dwins = [(TODAY - dt.timedelta(days=a), TODAY - dt.timedelta(days=b)) for a, b in ((89, 60), (59, 30), (29, 0))]
    wwins = [(TODAY - dt.timedelta(days=a), TODAY - dt.timedelta(days=b)) for a, b in ((358, 180), (179, 0))]
    why = []
    daily, weekly = {}, {}

    def parse_bars(t, batch, want):
        head, rows = tsv_block(t)
        res = {}
        if not head:
            why.append('no table: ' + t[:160].replace('\n', ' | '))
            return res

        def bar(b):
            f = lambda k: float(b[k]) if b.get(k) not in (None, '', 'nan') else None  # noqa: E731
            return (f('open'), f('high'), f('low'), f('close'), f('volume'))
        if 'data' in head:  # multi-symbol layout: one row per symbol, bars as JSON
            for r in rows:
                rec = dict(zip(head, r))
                iv = rec.get('bar_interval', '') or 'daily'
                if (want == 'daily') != (iv in ('daily', '1d')):
                    why.append(f'{want} wanted, got {iv}')
                    continue
                try:
                    res[rec.get('symbol', '').strip()] = {str(b['date'])[:10]: bar(b) for b in json.loads(rec['data']) if b.get('close') is not None}
                except Exception:  # noqa: BLE001
                    pass
        elif 'date' in head and 'close' in head and len(batch) == 1:  # single-symbol layout
            res[batch[0]] = {r[head.index('date')][:10]: bar(dict(zip(head, r))) for r in rows if len(r) == len(head) and r[head.index('close')].strip() not in ('', 'nan')}
        return res

    async def fetch_batch(batch, wins, want, store):
        for a, b in wins:
            try:
                t = await call(client, 'get_historical_data', {'symbol': batch, 'market': market, 'start_date': iso(a), 'end_date': iso(b)})
            except Exception as e:  # noqa: BLE001
                why.append(str(e)[:120])
                continue
            for sym, bars in parse_bars(t, batch, want).items():
                store.setdefault(sym, {}).update(bars)

    B = [syms[i:i + 10] for i in range(0, len(syms), 10)]
    await asyncio.gather(*[fetch_batch(b, dwins, 'daily', daily) for b in B], *[fetch_batch(b, wwins, 'weekly', weekly) for b in B])
    short = [x for x in syms if len(daily.get(x, {})) < 52]
    if short and len(short) <= 20:  # a batch that failed: try those symbols one by one
        await asyncio.gather(*[fetch_batch([x], dwins, 'daily', daily) for x in short])
    out = []
    for sym in syms:
        d = [v for _, v in sorted(daily.get(sym, {}).items()) if v[3] is not None]
        if len(d) < 52:
            continue
        w = [v for _, v in sorted(weekly.get(sym, {}).items()) if v[3] is not None]
        ind = indicators(d, w)
        out.append([sym, names.get(sym, '')] + [n4(ind[k]) for k in COLS])
    if len(out) < len(syms) * 0.6:
        keep(name, f'daily bars for only {len(out)}/{len(syms)} symbols; ' + ' / '.join(sorted(set(why))[:3]))
        return
    text = ('## metadata\nsource: Borsa MCP get_historical_data (daily OHLCV ~3 months + weekly 1 year); indicators computed in fetch/fetch.py\n'
            f'updated: {NOW.strftime("%Y-%m-%d %H:%M")} Istanbul\n## data\n```tsv\n'
            + '\t'.join(['symbol', 'name'] + COLS) + '\n' + '\n'.join('\t'.join(r) for r in out) + '\n```\n')
    save(name, text, f'{len(out)}/{len(syms)} symbols')


COLS = ['price', 'chg1d', 'chg5d', 'chg1m', 'chg3m', 'chg1y', 'sma20', 'sma50', 'sma200', 'rsi', 'macd', 'macd_signal', 'macd_hist', 'macd_cross',
        'stoch_k', 'stoch_d', 'adx', 'pdi', 'mdi', 'cci', 'atr_pct', 'bb_pctb', 'bb_width', 'vol_ratio', 'hi52', 'lo52']


def ema(xs, n):
    k, e, out = 2 / (n + 1), None, []
    for x in xs:
        e = x if e is None else x * k + e * (1 - k)
        out.append(e)
    return out


def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def wilder(xs, n):
    """Wilder smoothing (RMA) of a series; returns the full smoothed list (None before n values)."""
    out, a = [], None
    for i, x in enumerate(xs):
        if i < n - 1:
            out.append(None)
        elif i == n - 1:
            a = sum(xs[:n]) / n
            out.append(a)
        else:
            a = (a * (n - 1) + x) / n
            out.append(a)
    return out


def indicators(d, w):
    """d: daily bars (o, h, l, c, v) oldest first, ~60; w: weekly bars, ~1 year.
    Standard definitions: RSI(14) and ADX/DMI(14) and ATR(14) with Wilder smoothing, MACD(12,26,9), slow Stochastic(14,3,3),
    CCI(20), Bollinger(20,2), volume vs 20-day average. SMA200 uses 40 weekly closes (≈200 trading days)."""
    c = [b[3] for b in d]
    h = [b[1] if b[1] is not None else b[3] for b in d]
    l_ = [b[2] if b[2] is not None else b[3] for b in d]
    v = [b[4] for b in d]
    last = c[-1]
    pct = lambda a, b: (a / b - 1) * 100 if a is not None and b else None  # noqa: E731
    wc = [b[3] for b in w]
    # RSI
    g = [max(b - a, 0) for a, b in zip(c, c[1:])]
    ls = [max(a - b, 0) for a, b in zip(c, c[1:])]
    ag, al = wilder(g, 14)[-1], wilder(ls, 14)[-1]
    rsi = 100.0 if not al else 100 - 100 / (1 + ag / al)
    # MACD and the last signal-line cross (signed: +n = bullish cross n bars ago, within 5 bars)
    macd = [a - b for a, b in zip(ema(c, 12), ema(c, 26))]
    sig = ema(macd, 9)
    hist = [a - b for a, b in zip(macd, sig)]
    cross = 0
    for k in range(1, 6):
        if hist[-k] * hist[-k - 1] < 0:
            cross = k if hist[-k] > 0 else -k
            break
    # slow stochastic 14,3,3
    raw = [100 * (c[i] - min(l_[i - 13:i + 1])) / (max(h[i - 13:i + 1]) - min(l_[i - 13:i + 1])) if max(h[i - 13:i + 1]) > min(l_[i - 13:i + 1]) else 50
           for i in range(13, len(c))]
    k_ = [sum(raw[i - 2:i + 1]) / 3 for i in range(2, len(raw))]
    stoch_k, stoch_d = k_[-1], sum(k_[-3:]) / 3
    # ADX / DMI 14, ATR 14
    tr = [max(h[i] - l_[i], abs(h[i] - c[i - 1]), abs(l_[i] - c[i - 1])) for i in range(1, len(c))]
    pdm = [max(h[i] - h[i - 1], 0) if h[i] - h[i - 1] > l_[i - 1] - l_[i] else 0 for i in range(1, len(c))]
    mdm = [max(l_[i - 1] - l_[i], 0) if l_[i - 1] - l_[i] > h[i] - h[i - 1] else 0 for i in range(1, len(c))]
    atr_s, pdm_s, mdm_s = wilder(tr, 14), wilder(pdm, 14), wilder(mdm, 14)
    pdi_s = [100 * p / a if p is not None and a else None for p, a in zip(pdm_s, atr_s)]
    mdi_s = [100 * m / a if m is not None and a else None for m, a in zip(mdm_s, atr_s)]
    dx = [100 * abs(p - m) / (p + m) if p is not None and m is not None and p + m else 0 for p, m in zip(pdi_s, mdi_s) if p is not None]
    adx = wilder(dx, 14)[-1] if len(dx) >= 14 else None
    # CCI 20
    tp = [(a + b + x) / 3 for a, b, x in zip(h, l_, c)]
    m20 = sum(tp[-20:]) / 20
    md = sum(abs(x - m20) for x in tp[-20:]) / 20
    cci = (tp[-1] - m20) / (0.015 * md) if md else None
    # Bollinger 20, 2
    ma = sum(c[-20:]) / 20
    sd = (sum((x - ma) ** 2 for x in c[-20:]) / 20) ** 0.5
    vol_ratio = None
    if v[-1] and all(x is not None for x in v[-21:-1]) and sum(v[-21:-1]):
        vol_ratio = v[-1] / (sum(v[-21:-1]) / 20)
    hi52 = max([b[1] for b in w if b[1] is not None] + h[-60:]) if w else max(h)
    lo52 = min([b[2] for b in w if b[2] is not None] + l_[-60:]) if w else min(l_)
    return {'price': last, 'chg1d': pct(last, c[-2]), 'chg5d': pct(last, c[-6]), 'chg1m': pct(last, c[-22] if len(c) > 21 else None),
            'chg3m': pct(last, wc[-14] if len(wc) > 13 else c[0]), 'chg1y': pct(last, wc[0] if len(wc) >= 48 else None),
            'sma20': ma, 'sma50': sma(c, 50), 'sma200': sma(wc, 40),
            'rsi': rsi, 'macd': macd[-1], 'macd_signal': sig[-1], 'macd_hist': hist[-1], 'macd_cross': cross,
            'stoch_k': stoch_k, 'stoch_d': stoch_d, 'adx': adx, 'pdi': pdi_s[-1], 'mdi': mdi_s[-1], 'cci': cci,
            'atr_pct': atr_s[-1] / last * 100 if atr_s[-1] else None, 'bb_pctb': (last - (ma - 2 * sd)) / (4 * sd) if sd else None,
            'bb_width': 4 * sd / ma * 100 if ma else None, 'vol_ratio': vol_ratio, 'hi52': hi52, 'lo52': lo52}


# ---------------------------------------------------------------- the run
async def run(morning):
    t0 = TODAY
    d = lambda n: t0 - dt.timedelta(days=n)  # noqa: E731
    c = None  # each call opens its own session
    if True:
        if QUICK:
            bills = []
        else:
            bills = await refresh_bill_list(c, morning)

        # --- critical EVDS first; stop if they fail
        crit = await asyncio.gather(
            evds(c, 'rates', ['TP.BISTTLREF.ORAN', 'TP.APIFON4', 'TP.AOFOBAP'], d(183), 'd'),
            evds(c, 'bills', bills, d(120), 'd'),
            evds(c, 'bonds', ['TP.TRT100227T13', 'TP.TRT131027T36', 'TP.TRT150328T24', 'TP.TRT081128T15', 'TP.TRT120929T12',
                              'TP.TRT021030T18', 'TP.TRT160431T35', 'TP.TRT051033T12', 'TP.TRT270934T18'], d(37), 'd'))
        if not QUICK and not all(crit):
            await asyncio.sleep(120)
            crit = [x for x in crit if x] + [await f() for n, f in RETRY if n in ('rates', 'bills', 'bonds')]
            RETRY[:] = [(n, f) for n, f in RETRY if n not in ('rates', 'bills', 'bonds')]
            if len([x for x in crit if x]) < 3:
                return False

        jobs = [
            evds(c, 'coupons1', ['TP.TRT100227T13.ORAN', 'TP.TRT131027T36.ORAN', 'TP.TRT150328T24.ORAN', 'TP.TRT081128T15.ORAN',
                                 'TP.TRT120929T12.ORAN'], d(3), 'd', 'daily'),
            evds(c, 'coupons2', ['TP.TRT160431T35.ORAN', 'TP.TRT021030T18.ORAN', 'TP.TRT051033T12.ORAN', 'TP.TRT270934T18.ORAN'],
                 d(3), 'd', 'daily'),
            evds(c, 'frn', ['TP.TRT020130T19', 'TP.TRT050630T11', 'TP.TRT110930T36', 'TP.TRT160431T19', 'TP.TRT100332T15'], d(7), 'd'),
            evds(c, 'frn_coupons', ['TP.TRT020130T19.ORAN', 'TP.TRT050630T11.ORAN', 'TP.TRT110930T36.ORAN', 'TP.TRT160431T19.ORAN',
                                    'TP.TRT100332T15.ORAN'], d(3), 'd', 'daily'),
            evds(c, 'funding', ['TP.APIFON1.TOP', 'TP.APIFON2.TOP', 'TP.APIFON3', 'TP.IHBAP'], d(120), 'd'),
            evds(c, 'mm_daily', ['TP.PY.P01.ON', 'TP.PY.P02.ON', 'TP.PY.P06.ON', 'TP.PY.P03.ON', 'TP.PY.P02.1H', 'TP.APIFON1.IHA',
                                 'TP.APIFON1.KOT.T', 'TP.APIFON2.LIK', 'TP.PPIBSM', 'TP.PPIGBTL', 'TP.PY.P06.ONI'], d(120), 'd'),
        ]
        if morning:
            iso_ = lambda p: [f'TP.{p}.{x}' for x in ['USA', 'DEU', 'GBR', 'JPN', 'CHN', 'BRA', 'MEX', 'ZAF', 'IND', 'CZE', 'POL',  # noqa: E731
                                                         'HUN', 'KOR', 'IDN']]
            jobs += [
                evds(c, 'mm_weekly', ['TP.TRY.MT01', 'TP.TRY.MT02', 'TP.TRY.MT03', 'TP.TRY.MT04', 'TP.TRY.MT06', 'TP.KTF17',
                                      'TP.YIOSBAVADE.C1.D11T', 'TP.YIOSBAVADE.C1.D122T', 'TP.YIOSBAVADE.C1.D125T'], d(180), 'w'),
                evds(c, 'fxops', ['TP.SWAPTEKTAR.SWAPKSTOKUSDTUTAR', 'TP.SWAPTEKTAR.BISWAPSTOKUSDTUTAR', 'TP.SWAPTEKTAR.SWAPASTOKUSDTUTAR',
                                  'TP.SWAPTEKTAR.TOTALSTOKALIMYONLU', 'TP.SWAPTEKTAR.TOTALSTOKSATIMYONLU', 'TP.TLUZVADDOV.S1',
                                  'TP.TLUZVADDOV.S2', 'TP.TLUZVADDOV.S3'], d(180), 'w'),
                evds(c, 'reer', ['TP.RK.T1.Y', 'TP.RK.T2.Y', 'TP.RK.T3.Y'], first_of_month_ago(25), 'm'),
                evds(c, 'pka', ['TP.PKAUO.S01.D.U', 'TP.PKAUO.S01.E.U', 'TP.PKAUO.S04.C.U', 'TP.PKAUO.S04.H.U', 'TP.PKAUO.S04.D.U',
                                'TP.PKAUO.S05.C.U'], first_of_month_ago(13), 'm'),
                evds(c, 'reserves', ['TP.AB.TOPLAM', 'TP.AB.C1', 'TP.AB.C2'], d(180), 'w'),
                evds(c, 'nonres', ['TP.MKNETHAR.M2', 'TP.MKNETHAR.M8', 'TP.MKNETHAR.M1', 'TP.MKNETHAR.M16'], d(180), 'w'),
                evds(c, 'polrates1', [f'TP.BISPOLFAIZ.{x}' for x in ['TUR', 'USA', 'XM', 'GBR', 'JPN', 'CHN', 'BRA', 'MEX']],
                     first_of_month_ago(14), 'm'),
                evds(c, 'polrates2', [f'TP.BISPOLFAIZ.{x}' for x in ['ZAF', 'IND', 'CZE', 'AUS', 'POL', 'HUN', 'KOR', 'IDN']],
                     first_of_month_ago(14), 'm'),
                evds(c, 'gcpi', iso_('IMFCPIND') + ['TP.IMFCPIND.TUR'], first_of_month_ago(16), 'm'),
                evds(c, 'gca', iso_('IMFCA') + ['TP.IMFCA.TUR'], dt.date(t0.year - 1, 1, 1), 'q'),
                evds(c, 'ggdp1', iso_('IMFGDPUSDN'), dt.date(t0.year - 2, 1, 1), 'a'),
                evds(c, 'ggdp2', ['TP.IMFGDPUSDN.TUR'], dt.date(t0.year - 2, 1, 1), 'a'),
                evds(c, 'debt', ['TP.DIBSVADE.C5.ST', 'TP.DIBSVADE.C3.ST', 'TP.EBONDYAZDEG.ST', 'TP.YIOSBAYAZDEG.S11T',
                                 'TP.YIOSBAYAZDEG.S122T', 'TP.YIOSBAYAZDEG.S125T', 'TP.YIOSBAYAZDEG.S126T', 'TP.YDOSBAYAZDEG.S11T',
                                 'TP.YDOSBAYAZDEG.S122T'], d(180), 'w'),
                evds(c, 'ibs', ['TP.KB.A01', 'TP.KB.A05', 'TP.KB.A09'], first_of_month_ago(14), 'm'),
                evds(c, 'eco_cpi', ['TP.TUKFIY2025.GENEL', 'TP.FE25.OKTG03', 'TP.FE25.OKTG04', 'TP.FE25.OKTG09', 'TP.FE25.OKTG10',
                                    'TP.FE25.OKTG18', 'TP.FE25.OKTG23', 'TP.FE25.OKTG24', 'TP.TUFE1YI.T1', 'TP.KFE.TR'],
                     first_of_month_ago(37), 'm'),
                evds(c, 'eco_act', ['TP.TSANAYMT2021.BCD', 'TP.TSANAYMT2021.C', 'TP.KKO.MA', 'TP.GY1.N2', 'TP.TG2.Y01', 'TP.TIG08',
                                    'TP.TIG06', 'TP.TIG07'], first_of_month_ago(37), 'm'),
                evds(c, 'eco_gdp', ['TP.GSYIH60.HY.B1GQ', 'TP.GSYIH60.HY.P311', 'TP.GSYIH60.HY.P32', 'TP.GSYIH60.HY.P51G',
                                    'TP.GSYIH60.HY.P6', 'TP.GSYIH60.HY.P7'], dt.date(t0.year - 4, 1, 1), 'q'),
                evds(c, 'eco_ext', ['TP.HARICCARIACIK.K1', 'TP.HARICCARIACIK.K4', 'TP.HARICCARIACIK.K7', 'TP.HARICCARIACIK.K8',
                                    'TP.HARICCARIACIK.K10', 'TP.KB.GEN01', 'TP.KB.GEN12', 'TP.KB.GEN17', 'TP.KB.GEN34', 'TP.KB.GEN35'],
                     first_of_month_ago(37), 'm'),
                evds(c, 'pm_house', ['TP.AKONUTSAT1.KTRTOPLAM', 'TP.AKONUTSAT1.KMA', 'TP.AKONUTSAT2.KTRTOPLAM', 'TP.AKONUTSAT3.KTRTOPLAM',
                                     'TP.AKONUTSAT1.KTR100', 'TP.AKONUTSAT1.KTR510', 'TP.AKONUTSAT1.KTR310', 'TP.KFE.TR', 'TP.KFE.TR10'],
                     first_of_month_ago(37), 'm'),
                evds(c, 'trade', ['TP.IHRACATBEC.9999', 'TP.ITHALATBEC.9999'], first_of_month_ago(37), 'm'),
                evds(c, 'cr_rates', ['TP.KTFTUK', 'TP.KTF101', 'TP.KTF11', 'TP.KTF12', 'TP.KTF17', 'TP.KTF18', 'TP.KTF17.USD',
                                     'TP.KTF17.EUR', 'TP.TRY.MT06', 'TP.USD.MT06'], d(385), 'w'),
                evds(c, 'cr_loans', [f'TP.HPBITABLO6.{x}' for x in [1, 2, 3, 7, 11, 16, 20, 33, 50, 55]], d(480), 'w'),
            ]

        # --- Borsa
        Q = lambda n, s, mk='us', **kw: borsa(c, n, 'get_quote', {'symbol': s, 'market': mk}, **kw)  # noqa: E731
        H = lambda n, s, mk, per, **kw: borsa(c, n, 'get_historical_data', {'symbol': s, 'market': mk, 'period': per}, **kw)  # noqa: E731
        B10 = ['THYAO', 'GARAN', 'AKBNK', 'YKBNK', 'ISCTR', 'ASELS', 'KCHOL', 'BIMAS', 'TUPRS', 'SISE']
        y, m = t0.year, t0.month
        zq = [contract('ZQ', *add_months(y, m, k), 'CBT') for k in range(10)]
        q0 = next(k for k in range(3) if (m + k) % 3 == 0)
        sr3 = [contract('SR3', *add_months(y, m, q0 + 3 * k), 'CME') for k in range(9)] + ['ZT=F']
        cl0 = 1 if t0.day <= 18 else 2
        ng0 = 1 if t0.day <= 23 else 2
        off = [0, 1, 2, 3, 4, 5, 8, 11, 17, 23]
        cl = [contract('CL', *add_months(y, m, cl0 + k), 'NYM') for k in off]
        bz = [contract('BZ', *add_months(y, m, 3 + k), 'NYM') for k in off]
        ng = [contract('NG', *add_months(y, m, ng0 + k), 'NYM') for k in [0, 1, 2, 3, 4, 6, 7, 9, 10, 12]]
        G = [['SPY', 'QQQ', 'IWM', 'VTI', 'ACWI', 'EFA', 'EEM', 'VEA', 'VWO', 'VXUS'],
             ['XLK', 'XLF', 'XLE', 'XLV', 'XLI', 'XLY', 'XLP', 'XLU', 'XLB', 'XLC'],
             ['XLRE', 'SMH', 'IBIT', 'GLD', 'SLV', 'USO', 'VUG', 'VTV', 'SCHD', 'MTUM'],
             ['EWJ', 'EWG', 'EWU', 'FXI', 'INDA', 'EWZ', 'EWW', 'TUR', 'EWY', 'EZU']]
        WI = [['^GSPC', '^IXIC', '^DJI', '^RUT', '^GSPTSE', '^BVSP', '^MXX', 'XU100.IS'],
              ['^STOXX50E', '^GDAXI', '^FTSE', '^FCHI', '^IBEX', 'FTSEMIB.MI', '^AEX', '^SSMI'],
              ['^N225', '^HSI', '000001.SS', '^KS11', '^TWII', '^BSESN', '^AXJO', '^JKSE']]
        BB = [['AEFES', 'AKBNK', 'ASELS', 'ASTOR', 'BIMAS', 'EKGYO', 'ENKAI', 'EREGL', 'FROTO', 'GARAN'],
              ['GUBRF', 'ISCTR', 'KCHOL', 'KRDMD', 'MGROS', 'PETKM', 'PGSUS', 'SAHOL', 'SASA', 'SISE'],
              ['TAVHL', 'TCELL', 'THYAO', 'TOASO', 'TRALT', 'TRMET', 'TTKOM', 'TUPRS', 'VAKBN', 'YKBNK']]
        SS = [['XBANK', 'XUSIN', 'XHOLD', 'XELKT', 'XGMYO', 'XULAS', 'XKMYA', 'XMANA', 'XUTEK', 'XGIDA'],
              ['XINSA', 'XTRZM', 'XSGRT', 'XILTM', 'XTEKS', 'XMESY', 'XTAST', 'XUMAL', 'XKAGT', 'XFINK']]
        PM = [['BX', 'KKR', 'APO', 'ARES', 'CG', 'TPG', 'BAM', 'OWL', 'III.L', 'PGHN.SW'],
              ['ARCC', 'OBDC', 'BXSL', 'FSK', 'MAIN', 'HTGC', 'GBDC', 'PSEC', 'BIZD', 'PSP'],
              ['VNQ', 'REET', 'IGF', 'IPO', 'ARKK', 'PAVE', 'VNQI', 'SRVR']]
        PMT = ['ISGYO', 'TRGYO', 'ZRGYO', 'OZKGY', 'ISGSY', 'GOZDE', 'HDFGS', 'VERTU', 'KLGYO', 'SNGYO']
        SHIP = ['BDRY', 'BWET', 'ZIM', 'MATX', 'DAC', 'SBLK', 'FRO']
        win = {'1w': d(7), '1m': minus_months(t0, 1), '3m': minus_months(t0, 3), 'ytd': dt.date(y - 1, 12, 31),
               '1y': minus_months(t0, 12)}
        CA = lambda n, a, w, usd=True: borsa(c, n, 'compare_assets',  # noqa: E731
                                             dict({'assets': a, 'start_date': iso(win[w])}, **({'base_currency': 'USD'} if usd else {})),
                                             check=lambda t: '```tsv' in t)
        SH = dict(post=shorten)

        # quotes that should be close together in time go first
        jobs += [
            Q('fx', ['USD', 'EUR', 'GBP', 'CHF', 'JPY', 'gram-altin', 'BRENT'], 'fx'),
            Q('volq1', ['^VIX9D', '^VIX', '^VIX3M', '^VIX6M', '^VIX1Y', '^VVIX', '^SKEW', '^MOVE', '^VXN', '^VXD']),
            Q('volq2', ['^OVX', '^GVZ', '^VXEEM', '^VXTLT', '^VXSLV']),
            Q('futq', ['ES=F', 'NQ=F', 'YM=F', 'RTY=F', 'NKD=F', '6E=F', '6S=F', '6B=F', '6A=F', '6C=F']),
            Q('futs_spot', ['^NDX']),
            *[Q(f'wiq{i + 1}', g) for i, g in enumerate(WI)],
            Q('crypto', ['BTC-USD', 'ETH-USD'], 'crypto'),
            H('usd', 'USD', 'fx', '3mo'), H('gold_hist', 'gram-altin', 'fx', '3mo'),
            H('xu100_hist', 'XU100', 'bist', '3mo'), H('xu100_daily', 'XU100', 'bist', '1mo'),
            borsa(c, 'bist', 'get_index_data', {'code': 'XU100', 'market': 'bist'}),
            Q('bist_quotes', B10, 'bist'), H('bist_hist', B10, 'bist', '5d'),
            borsa(c, 'tech', 'get_technical_analysis', {'symbol': ['XU100'] + [s for s in B10 if s != 'ISCTR'], 'market': 'bist',
                                                        'timeframe': '1d'}),
            borsa(c, 'gainers', 'scan_stocks', {'index': 'XU100', 'preset': 'big_gainers'}, check=None),
            borsa(c, 'losers', 'scan_stocks', {'index': 'XU100', 'preset': 'big_losers'}, check=None),
            Q('us_quotes', ['SPY', 'QQQ', 'DIA', 'AAPL', 'NVDA', 'MSFT', 'TSLA']),
            borsa(c, 'cal_this', 'get_economic_calendar', {'country': 'TR', 'period': 'this_week'}, check=None),
            borsa(c, 'cal_next', 'get_economic_calendar', {'country': 'TR', 'period': 'next_week'}, check=None),
            borsa(c, 'cal_global', 'get_economic_calendar', {'importance': 'high', 'period': 'this_week'}, check=None),
            Q('gq1', ['^IRX', '^FVX', '^TNX', '^TYX', 'TLT', 'IEF', 'SHY', 'EMB', 'EMLC', 'HYG']),
            Q('gq2', ['LQD', 'BWX', 'BNDX', 'TIP', 'AGG', 'IGOV', 'JNK', 'VWOB', 'DX-Y.NYB', '^VIX']),
            Q('gq3', ['2YY=F', 'ZT=F', 'ZN=F', 'ZB=F', 'TUR', 'CEW']),
            Q('fxq1', ['EURUSD=X', 'GBPUSD=X', 'USDJPY=X', 'USDCHF=X', 'AUDUSD=X', 'USDCAD=X', 'USDCNY=X', 'USDTRY=X', 'EURTRY=X',
                       'USDBRL=X']),
            Q('fxq2', ['USDMXN=X', 'USDZAR=X', 'USDINR=X', 'USDPLN=X', 'USDHUF=X', 'USDCZK=X', 'USDKRW=X', 'USDIDR=X', 'USDCLP=X',
                       'USDCOP=X']),
            Q('futs1', zq), Q('futs2', sr3),
            Q('struct', ['ZQ=F', 'SR3=F', 'ZF=F', 'UB=F', 'MBB', 'VMBS', 'JAAA', 'CMBS', 'BKLN', 'FLOT']),
            Q('cmq1', ['CL=F', 'BZ=F', 'NG=F', 'RB=F', 'HO=F', 'GC=F', 'SI=F', 'HG=F', 'PL=F', 'PA=F']),
            Q('cmq2', ['ZC=F', 'ZW=F', 'ZS=F', 'KC=F', 'SB=F', 'CC=F', 'CT=F', 'LE=F', 'ALI=F', 'TTF=F']),
            Q('cmc_cl', cl, post=drop_unpriced), Q('cmc_bz', bz, post=drop_unpriced), Q('cmc_ng', ng, post=drop_unpriced),
            *[Q(f'etq{i + 1}', g) for i, g in enumerate(G)],
            *[CA(f'etr{i + 1}_{w}', g, w) for i, g in enumerate(G) for w in ('1w', '1m')],
            *[Q(f'b30q{i + 1}', g, 'bist') for i, g in enumerate(BB)],
            *[Q(f'bsq{i + 1}', g, 'bist') for i, g in enumerate(SS)],
            *[Q(f'pmq{i + 1}', g) for i, g in enumerate(PM)],
            Q('pmqt', PMT, 'bist'),
            Q('nav_q', SHIP),
            H('us_yh', ['^IRX', '^FVX', '^TNX', '^TYX'], 'us', '6mo', **SH),
        ]
        if morning:
            jobs += [
                borsa(c, 'inflation', 'get_macro_data', {'data_type': 'inflation', 'region': 'tr', 'limit': 24}, check=None),
                Q('usmm', ['BIL', 'SGOV', 'SHV', 'USFR', 'TFLO', 'MINT', 'JPST', 'ICSH', 'GBIL', 'TBLL']),
                H('volh', ['^VIX', '^VIX3M', '^MOVE', '^VVIX'], 'us', '6mo', **SH),
                H('spxd', ['^GSPC', '^NDX'], 'us', '1mo', **SH),
                *[CA(f'etr{i + 1}_{w}', g, w) for i, g in enumerate(G) for w in ('3m', 'ytd', '1y')],
                *[CA(f'wir{i + 1}_{w}', g, w) for i, g in enumerate(WI) for w in ('1w', '1m', 'ytd', '1y')],
                *[CA(f'b30r{i + 1}_{w}', g, w, usd=False) for i, g in enumerate(BB) for w in ('1w', '1m', 'ytd')],
                *[bsa(c, f'bsa{i + 1}_{w}', g, win[w]) for i, g in enumerate(SS) for w in ('1w', '1m', 'ytd')],
                *[CA(f'pmr{i + 1}_{w}', g, w) for i, g in enumerate(PM) for w in ('1m', 'ytd', '1y')],
                *[CA(f'pmrt_{w}', PMT, w, usd=False) for w in ('1m', 'ytd')],
                H('nav_h', SHIP, 'us', '1y', **SH),
                H('etf_h', ['TLT', 'IEF', 'SHY', 'AGG', 'TIP', 'LQD', 'HYG', 'EMB', 'EMLC', 'BWX'], 'us', '6mo', **SH),
                H('etf_h2', ['JNK', 'IGOV', 'BNDX', 'VWOB', 'CEW', 'TUR'], 'us', '6mo', **SH),
                H('fxh1', ['EURUSD=X', 'GBPUSD=X', 'USDJPY=X', 'USDCHF=X', 'AUDUSD=X', 'USDCAD=X', 'USDCNY=X', 'USDBRL=X', 'USDMXN=X',
                           'USDZAR=X'], 'us', '6mo', **SH),
                H('fxh2', ['USDINR=X', 'USDPLN=X', 'USDHUF=X', 'USDCZK=X', 'USDKRW=X', 'USDIDR=X', 'USDCLP=X', 'USDCOP=X', 'EURTRY=X',
                           'DX-Y.NYB'], 'us', '6mo', **SH),
                H('fxh3', ['USDTRY=X', 'GBPTRY=X'], 'us', '6mo', **SH),
                H('cmh1', ['CL=F', 'BZ=F', 'NG=F', 'RB=F', 'HO=F', 'GC=F', 'SI=F', 'HG=F', 'PL=F', 'PA=F'], 'us', '6mo', **SH),
                H('cmh2', ['ZC=F', 'ZW=F', 'ZS=F', 'KC=F', 'SB=F', 'CC=F', 'CT=F', 'LE=F', 'ALI=F', 'TTF=F'], 'us', '6mo', **SH),
                borsa(c, 'fq1', 'get_fund_data', {'symbol': ['TI2', 'TTE', 'AFT', 'YAY', 'IPJ', 'MAC', 'TCD', 'GTA', 'KUT', 'IPB'],
                                                  'compare_mode': True}),
                borsa(c, 'fq2', 'get_fund_data', {'symbol': ['AFA', 'IJC', 'TMG', 'GL1', 'IIH', 'NNF', 'AES', 'IPV', 'GMA', 'PPJ'],
                                                  'compare_mode': True}),
                borsa(c, 'fq3', 'get_fund_data', {'symbol': ['ZBJ', 'VK6', 'HLL', 'BGP', 'IOO', 'TIV', 'TZV', 'TSI', 'KZL', 'GUM'],
                                                  'compare_mode': True}),
                borsa(c, 'fmm', 'screen_funds', {'category': 'Para Piyasası', 'sort_by': 'return_1m', 'limit': 15}, check=None),
                borsa(c, 'fdebt', 'screen_funds', {'category': 'Borçlanma Araçları', 'sort_by': 'return_1m', 'limit': 30}, check=None),
                *[borsa(c, f'fd{i + 1}', 'get_fund_data', {'symbol': s, 'include_portfolio': True})
                  for i, s in enumerate(['TI2', 'AFT', 'GTA', 'TCD', 'IPV', 'ZBJ'])],
                heatmap(c, 'heat_bist', 'XU100', 'bist'),
                heatmap(c, 'heat_ndx', 'QQQ', 'us'),
            ]
        jobs.append(run_news())
        await asyncio.gather(*jobs)
        if RETRY:
            global SECOND_PASS
            SECOND_PASS = True
            await asyncio.sleep(120)
            names = {n for n, _ in RETRY}
            LOG[:] = [x for x in LOG if not (x[1] == 'KEPT' and x[0] in names)]
            await asyncio.gather(*[f() for _, f in RETRY])
    return True


async def run_news():
    """News tab files (no MCP server involved). Each file is kept as it was if its source fails."""
    names = {}
    for f in ('heat_bist', 'b30q1', 'b30q2', 'b30q3', 'pmqt'):
        head, rows = tsv_block((DATA / f'{f}.txt').read_text(encoding='utf-8')) if (DATA / f'{f}.txt').exists() else (None, None)
        if head and 'symbol' in head:
            i, j = head.index('symbol'), head.index('name') if 'name' in head else None
            for r in rows:
                if len(r) > i and r[i]:
                    names.setdefault(r[i], r[j] if j is not None and j < len(r) and r[j] != r[i] else '')
    for name, fn in (('gundem', lambda: news.gundem(NOW)), ('kap', lambda: news.kap(NOW, names)), ('lig', lambda: news.lig(NOW))):
        try:
            t = await asyncio.to_thread(fn)
        except Exception as e:  # noqa: BLE001
            keep(name, f'{type(e).__name__}: {e}')
            continue
        if t:
            save(name, t)
        else:
            keep(name, 'source returned too little')
    return True


async def run_heat():
    await asyncio.gather(heatmap(None, 'heat_bist', 'XU100', 'bist'), heatmap(None, 'heat_ndx', 'QQQ', 'us'))
    return True


async def bsa(c, name, syms, s):
    """Sector index closes on the two calendar days ending on window start s (widened back over holidays)."""
    a = s - dt.timedelta(days=1)
    for _ in range(6):
        try:
            t = await call(c, 'get_historical_data', {'symbol': syms, 'market': 'bist', 'start_date': iso(a), 'end_date': iso(s)})
        except Exception as e:  # noqa: BLE001
            keep(name, str(e))
            if not SECOND_PASS:
                RETRY.append((name, lambda: bsa(c, name, syms, s)))
            return
        head, rows = tsv_block(t)
        if head and 'data_points' in head:
            j = head.index('data_points')
            if len(rows) == len(syms) and all(j < len(r) and r[j].strip() not in ('', '0') for r in rows):
                save(name, shorten(t))
                return
        a -= dt.timedelta(days=2)
    keep(name, 'no bars around ' + iso(s))


def main():
    global DRY
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', default='auto', choices=['auto', 'morning', 'intraday', 'quick'])
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--only', default='', help='heat or news: rebuild only those files')
    a = ap.parse_args()
    DRY = a.dry_run
    global QUICK
    QUICK = a.mode == 'quick'
    morning = a.mode == 'morning' or (a.mode == 'auto' and NOW.hour < 12)
    t = time.time()
    ok = asyncio.run(run_heat() if a.only == 'heat' else run_news() if a.only == 'news' else run(morning))
    if ok and not a.only:
        (DATA / 'asof.txt').write_text(NOW.strftime('%d.%m.%Y %H:%M') + '\n', encoding='utf-8')
    kept = [x for x in LOG if x[1] == 'KEPT']
    print(f'mode={"quick" if QUICK else "morning" if morning else "intraday"} dry={DRY} secs={time.time() - t:.0f} '
          f'updated={sum(x[1] == "updated" for x in LOG)} same={sum(x[1] == "same" for x in LOG)} kept={len(kept)}')
    for n, s, note in sorted(LOG):
        if s != 'same':
            print(f'  {s:7} {n} {note}')
    if not ok:
        print('CRITICAL: rates/bills/bonds failed; not building')
        sys.exit(2)


if __name__ == '__main__':
    main()
