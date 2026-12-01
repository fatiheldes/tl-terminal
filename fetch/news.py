"""News tab feeds without an LLM: KAP-related headlines (Google News search), agenda by category
(Anadolu Ajansı RSS, Google News as fallback) and the Süper Lig table (ESPN public API).
Headlines are shown as published, with a link to the article; nothing is summarised or rewritten."""
import datetime as dt
import email.utils
import html
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

IST = ZoneInfo('Europe/Istanbul')
UA = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'}


def get(url, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def rss(url):
    root = ET.fromstring(get(url))
    out = []
    for it in root.iter('item'):
        t = (it.findtext('title') or '').strip()
        link = (it.findtext('link') or '').strip()
        src = (it.findtext('source') or '').strip()
        try:
            when = email.utils.parsedate_to_datetime(it.findtext('pubDate')).astimezone(IST)
        except Exception:  # noqa: BLE001
            continue
        if src and t.endswith(' - ' + src):
            t = t[: -len(src) - 3]
        t = html.unescape(re.sub(r'\s+', ' ', t)).strip()
        if t and link.startswith('http'):
            out.append({'when': when, 'title': t, 'url': link, 'source': src})
    return out


def clean(s):
    return re.sub(r'[\t\r\n]+', ' ', str(s)).strip()


def table(meta, head, rows):
    return ('## metadata\n' + ''.join(f'{k}: {v}\n' for k, v in meta.items()) + '## data\n```tsv\n'
            + '\t'.join(head) + '\n' + ''.join('\t'.join(clean(c) for c in r) + '\n' for r in rows) + '```\n')


# ---------------------------------------------------------------- agenda
AA = {'Politika': 'politika', 'Ekonomi': 'ekonomi', 'Dünya': 'dunya', 'Spor': 'spor'}
GN = {'Politika': 'NATION', 'Ekonomi': 'BUSINESS', 'Dünya': 'WORLD', 'Spor': 'SPORTS'}


def gundem(now, per_cat=12, days=3):
    rows, srcs = [], set()
    for cat in AA:
        items = []
        try:
            items = [dict(x, source=x['source'] or 'Anadolu Ajansı') for x in rss(f'https://www.aa.com.tr/tr/rss/default?cat={AA[cat]}')]
        except Exception:  # noqa: BLE001
            pass
        items = [x for x in items if (now - x['when']).days < days]
        if items:
            srcs.add('Anadolu Ajansı')
        if len(items) < 6:  # AA's politics feed has gone stale: top up from Google News
            try:
                items += [x for x in rss(f'https://news.google.com/rss/headlines/section/topic/{GN[cat]}?hl=tr&gl=TR&ceid=TR:tr') if (now - x['when']).days < days]
                srcs.add('Google Haberler')
            except Exception:  # noqa: BLE001
                pass
        seen = set()
        for x in sorted(items, key=lambda x: x['when'], reverse=True):
            k = x['title'].lower()[:60]
            if k in seen:
                continue
            seen.add(k)
            rows.append([x['when'].strftime('%Y-%m-%d'), x['when'].strftime('%H:%M'), cat, x['title'], x['source'], x['url']])
            if sum(1 for r in rows if r[2] == cat) >= per_cat:
                break
    if len(rows) < 8:
        return None
    return table({'source': ', '.join(sorted(srcs)) + ' (RSS; başlıklar yayımlandığı gibi)', 'updated': now.strftime('%Y-%m-%d %H:%M') + ' Istanbul'},
                 ['date', 'time', 'category', 'headline', 'source', 'url'], rows)


# ---------------------------------------------------------------- KAP-related headlines
TYPES = [('Özel durum', r'özel durum'), ('Genel kurul', r'genel kurul'), ('Pay işlemi', r'pay alım satım|içeriden'), ('Temettü', r'temett|kâr payı|kar payı'), ('Geri alım', r'geri al'), ('Derecelendirme', r'derecelendirme|rating|not(unu)? (teyit|yükselt|düşür)'),
         ('Finansman', r'pay dışında sermaye piyasası|borçlanma aracı|tahvil|bono|sukuk|kira sertifika'), ('Diğer', r'varant|sertifika'),
         ('Sermaye', r'sermaye|bedelsiz|bedelli|pay bölünme'),
         ('Halka arz', r'halka arz'), ('Birleşme', r'birleşme|devral'), ('Yönetim', r'atandı|atama|genel müdür|istifa|yönetim kurulu|ceo'),
         ('Finansman', r'borçlanma|kredi|ihraç'), ('Yeni iş', r'yeni iş|sözleşme|ihale|sipariş|anlaşma|iş aldı|iş birliği|işbirliği'),
         ('Satış', r'satış|sattı|elden çıkar'), ('Yatırım', r'yatırım|satın al|iştirak|fabrika|kapasite'),
         ('Finansal', r'bilanço|finansal|net kâr|net kar|zarar|gelir|faaliyet')]


def tr_lower(s):
    return s.replace('İ', 'i').replace('I', 'ı').lower()


def tr_title(s):
    return ' '.join((w[0].replace('i', 'İ').replace('ı', 'I').upper() + w[1:]) if w and not w.endswith('.') else w.upper() for w in tr_lower(s).split())


def kind(title):
    t = tr_lower(title)
    return next((k for k, rx in TYPES if re.search(rx, t)), 'Diğer')


def kap(now, names, days=5, limit=60):
    """names: {TICKER: company name}. Keeps headlines that name a known ticker or company."""
    words = {}
    for tk, nm in names.items():
        w = re.sub(r'[^\wÇĞİÖŞÜçğıöşü ]', ' ', nm.upper()).split()
        if len(w) >= 2 and len(' '.join(w[:2])) >= 8:
            words[' '.join(w[:2])] = tk
        elif w and len(w[0]) >= 6:
            words[w[0]] = tk
    items = []
    for q in ('KAP açıklaması', "KAP'a bildirdi", 'KAP bildirimi', 'Özel Durum Açıklaması', 'İlişkin Bildirim KAP'):
        try:
            items += rss('https://news.google.com/rss/search?' + urllib.parse.urlencode({'q': q + f' when:{days}d', 'hl': 'tr', 'gl': 'TR', 'ceid': 'TR:tr'}))
        except Exception:  # noqa: BLE001
            pass
    rows, seen = [], set()
    for x in sorted(items, key=lambda x: x['when'], reverse=True):
        t = x['title']
        k = t.lower()[:70]
        if k in seen or (now - x['when']).days >= days:
            continue
        # relayed KAP feed: "KAP *** COMPANY *** CODE[,CODE] *** Disclosure title" — the code is explicit, any company qualifies
        m = re.match(r'^KAP\s*\*+\s*(.+?)\s*\*+\s*([A-Z0-9,\s]+?)\s*\*+\s*(.+)$', t)
        if m:
            if re.search(r'\bFON(U)?\b|SERBEST FON|PORTFÖY YÖNETİMİ', m.group(1).upper()) or re.search(r'portföy dağılım|fon ', tr_lower(m.group(3))):
                continue  # investment-fund reports, not company news
            if re.search(r'varant|sertifika|kurumsal yönetim|kamuoyu aydınlatma platformu duyurusu', tr_lower(m.group(3))) or 'KAMUOYU AYDINLATMA' in m.group(1).upper():
                continue  # routine paperwork
            codes = [c.strip() for c in m.group(2).split(',') if c.strip()]
            code = next((c for c in codes if c in names), None) or max(codes, key=len)
            t = m.group(3).strip() + ' · ' + tr_title(m.group(1).strip())
        else:
            up = t.upper()
            code = next((c for c in re.findall(r'\b[A-ZÇĞİÖŞÜ]{4,6}\b', up) if c in names), None)
            if not code:
                code = next((tk for w, tk in words.items() if w in up), None)
            if not code:
                continue
        seen.add(k)
        rows.append([x['when'].strftime('%Y-%m-%d'), x['when'].strftime('%H:%M'), code, kind(t.split(' · ')[0]), t, x['source'] or 'Google Haberler', x['url']])
        if len(rows) >= limit:
            break
    if len(rows) < 5:
        return None
    return table({'source': 'Google Haberler aramasıyla KAP açıklamalarını konu alan haberler (başlıklar yayımlandığı gibi)',
                  'updated': now.strftime('%Y-%m-%d %H:%M') + ' Istanbul'},
                 ['date', 'time', 'code', 'type', 'summary', 'source', 'url'], rows)


# ---------------------------------------------------------------- Süper Lig
TR_NAMES = {'Fenerbahce': 'Fenerbahçe', 'Besiktas': 'Beşiktaş', 'Basaksehir': 'Başakşehir', 'Istanbul Basaksehir': 'Başakşehir',
            'Goztepe': 'Göztepe', 'Kasimpasa': 'Kasımpaşa', 'Eyupspor': 'Eyüpspor', 'Genclerbirligi': 'Gençlerbirliği',
            'Fatih Karagumruk': 'Karagümrük', 'Karagumruk': 'Karagümrük', 'Caykur Rizespor': 'Rizespor', 'Gaziantep FK': 'Gaziantep FK',
            'Istanbulspor': 'İstanbulspor', 'Amed SFK': 'Amedspor', 'Amed': 'Amedspor', 'Sivasspor': 'Sivasspor', 'Kocaelispor': 'Kocaelispor', 'Amedspor': 'Amedspor'}


def lig(now):
    j = json.loads(get('https://site.api.espn.com/apis/v2/sports/soccer/tur.1/standings'))
    ch = (j.get('children') or [{}])[0]
    ents = (ch.get('standings') or {}).get('entries') or []
    rows = []
    for e in ents:
        st = {s.get('name'): s.get('value') for s in e.get('stats', [])}
        nm = (e.get('team') or {}).get('displayName') or ''
        nm = TR_NAMES.get(nm, nm)
        iv = lambda k: '' if st.get(k) is None else str(int(st[k]))  # noqa: E731
        rows.append([iv('rank'), nm, iv('gamesPlayed'), iv('wins'), iv('ties'), iv('losses'), iv('pointDifferential'), iv('points')])
    rows = [r for r in rows if r[0] and r[7]]
    rows.sort(key=lambda r: int(r[0]))
    if len(rows) < 10:
        return None
    return table({'source': 'ESPN · ' + str(ch.get('name') or 'Süper Lig'), 'updated': now.strftime('%Y-%m-%d %H:%M') + ' Istanbul'},
                 ['rank', 'team', 'played', 'won', 'drawn', 'lost', 'gd', 'points'], rows)
