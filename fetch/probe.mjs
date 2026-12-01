// One-off: check which public feeds answer from GitHub's runners. URLs come from PROBE_URLS (one per line).
import fs from 'fs';
const urls = (process.env.PROBE_URLS || '').split(/[|\n]/).map((s) => s.trim()).filter(Boolean);
const out = [];
for (const u of urls) {
  const [method, url, body] = u.startsWith('POST ') ? ['POST', ...u.slice(5).split(' ', 2)] : ['GET', u];
  try {
    const r = await fetch(url, { method, body, headers: { 'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36', 'Accept': '*/*', ...(body ? { 'Content-Type': 'application/json' } : {}) } });
    const t = await r.text();
    out.push(`== ${r.status} ${r.headers.get('content-type')} items=${(t.match(/<item>/g) || []).length} len=${t.length} ${method} ${url}\n${t.slice(0, 700).replace(/\s+/g, ' ')}\n`);
  } catch (e) { out.push(`== ERR ${url} ${e.message}`); }
}
fs.mkdirSync('shots', { recursive: true }); fs.writeFileSync('shots/probe.txt', out.join('\n')); console.log(out.join('\n'));
