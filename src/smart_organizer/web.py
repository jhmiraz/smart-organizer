"""Local dashboard at http://127.0.0.1:8420 (stdlib server, no extra dependencies)."""
import collections
import html
import json
import logging
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template

from . import brain, storage

PORT = 8420
URL = f"http://127.0.0.1:{PORT}"
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
log = logging.getLogger("organizer")


class RecentLog(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = collections.deque(maxlen=60)
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record):
        self.lines.append(self.format(record))


recent = RecentLog()
log.addHandler(recent)


def rows_html(query: str) -> str:
    out = []
    for r in storage.history(100, query or None):
        src, dst = Path(r["src"]), Path(r["dst"])
        when = time.strftime("%b %d, %H:%M", time.localtime(r["ts"]))
        action = ('<span class="muted">undone</span>' if r["undone"]
                  else f'<button class="ghost" data-undo="{r["id"]}">Undo</button>')
        out.append(
            f'<tr><td class="muted nowrap">{when}</td>'
            f'<td><div class="new"><span class="folder">{html.escape(dst.parent.name)}/</span>{html.escape(dst.name)}</div>'
            f'<div class="muted small">was {html.escape(src.name)} · {html.escape(r["summary"] or "")}</div></td>'
            f'<td class="right">{action}</td></tr>')
    return "".join(out) or '<tr><td colspan="3" class="muted empty">Nothing organized yet. Download a file to see it here.</td></tr>'


def provider_of(cfg) -> str:
    p = cfg.get("provider")
    return p if p in brain.PROVIDERS else ("custom" if cfg.get("api_base") else "auto")


def ai_status() -> dict:
    cfg = storage.load_config()
    p = brain.PROVIDERS[provider_of(cfg)]
    if brain.last_error:
        return {"ok": False, "text": "last file failed: " + brain.last_error}
    try:
        conn = brain.resolve()
        brain.list_models(conn["base"], conn["key"], 3)
        where = "runs on this computer" if p.get("local") or "127.0.0.1" in conn["base"] else f"sends previews to {p['name']}"
        return {"ok": True, "text": f"{conn['model']} · {where}"}
    except Exception as e:  # any failure just means "not connected" on the page
        brain.forget()
        return {"ok": False, "text": brain.explain(e)}


def conn_from_form(form) -> tuple:
    """Connection settings typed in the form; a blank key means the key saved for that provider."""
    provider = form.get("provider") if form.get("provider") in brain.PROVIDERS else "auto"
    base = form.get("api_base", "").strip()
    if not base.startswith(("http://", "https://")):
        base = ""  # blank = auto-detect (local AI) or the provider's default
    key = form.get("api_key", "").strip() or storage.load_config().get("keys", {}).get(provider, "")
    return provider, {"base": base, "key": key, "model": form.get("model", "").strip()}


SAMPLE = {"text": "ACME Internet Services\nINVOICE\nDate: 2026-11-02\nMonthly fiber plan .... $39.99\nTotal due $39.99"}


def test_connection(form) -> dict:
    provider, conn = conn_from_form(form)
    if provider not in ("auto", "custom") and not brain.PROVIDERS[provider].get("local") and not conn["key"]:
        return {"ok": False, "text": "Paste your API key first."}
    try:
        conn = brain.resolve(conn)
        r = brain.classify(Path("Downloads/document(4).pdf"), SAMPLE, ["Bills", "Screenshots"], conn)
        return {"ok": True, "text": f"Works with {conn['model']}. Sample bill was named: {r['folder']}/{r['filename']}.pdf",
                "model": conn["model"], "base": conn["base"]}
    except Exception as e:
        return {"ok": False, "text": brain.explain(e)}


def models_for(form) -> dict:
    provider, conn = conn_from_form(form)
    try:
        base = conn["base"] or brain.resolve({**conn, "model": "x"})["base"]
        return {"models": brain.list_models(base, conn["key"])}
    except Exception as e:
        return {"error": brain.explain(e)}


def save_settings(org, form):
    cfg = storage.load_config()
    provider, conn = conn_from_form(form)
    cfg.update(provider=provider, api_base=conn["base"], model=conn["model"])
    keys = cfg.setdefault("keys", {})
    if form.get("api_key", "").strip():
        keys[provider] = form["api_key"].strip()
    if form.get("clear_key"):
        keys.pop(provider, None)
    cfg.pop("api_key", None)  # old single-key format
    cfg["folders"] = [line.strip() for line in form.get("folders", "").splitlines() if line.strip()]
    storage.save_config(cfg)
    brain.configure(cfg)
    from .daemon import DEFAULT_FOLDERS
    org.set_folders(cfg["folders"] or DEFAULT_FOLDERS)
    log.info("Settings saved (AI: %s)", brain.PROVIDERS[provider]["name"])


def make_handler(org):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, code, body, ctype="application/json", extra=()):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Frame-Options", "DENY")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj):
            self._send(200, json.dumps(obj))

        def _trusted(self) -> bool:
            # Block other websites (CSRF) and DNS rebinding from driving this local server.
            if self.headers.get("Host") not in ALLOWED_HOSTS:
                return False
            origin = self.headers.get("Origin")
            return self.command == "GET" or origin is None or origin.split("//", 1)[-1] in ALLOWED_HOSTS

        def do_GET(self):
            if not self._trusted():
                return self._send(403, "forbidden", "text/plain")
            url = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(url.query)
            if url.path == "/":
                self._send(200, page(org), "text/html")
            elif url.path == "/ping":
                self._send(200, "smart-organizer", "text/plain")
            elif url.path == "/activity":
                self._json({"rows": rows_html(qs.get("q", [""])[0]), "log": "\n".join(reversed(recent.lines))})
            elif url.path == "/status":
                self._json({"ai": ai_status(), "paused_until": org.paused_until if org.paused else 0,
                            "folders": [str(f) for f in org.folders], "dry_run": org.dry_run})
            else:
                self._send(404, "not found", "text/plain")

        def do_POST(self):
            if not self._trusted():
                return self._send(403, "forbidden", "text/plain")
            length = min(int(self.headers.get("Content-Length") or 0), 65536)
            form = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(length).decode(),
                                                              keep_blank_values=True).items()}
            if self.path == "/undo":
                try:
                    self._json({"msg": "Restored " + Path(storage.undo(int(form["id"])).split(" -> ")[-1]).name})
                except (LookupError, OSError, ValueError, KeyError) as e:
                    self._json({"msg": f"Can't undo: {e}"})
            elif self.path == "/pause":
                minutes = float(form.get("minutes", 0))
                org.paused_until = time.time() + minutes * 60 if minutes else 0.0
                log.info("Paused for %d min" % minutes if minutes else "Resumed")
                self._json({"ok": True})
            elif self.path == "/test":
                self._json(test_connection(form))
            elif self.path == "/models":
                self._json(models_for(form))
            elif self.path == "/settings":
                save_settings(org, form)
                self._send(303, "", "text/plain", [("Location", "/?saved=1")])
            else:
                self._send(404, "not found", "text/plain")

    return Handler


def start(org, port=PORT):
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(org))
    except OSError as e:
        log.error("Dashboard not started, port %d is busy (%s)", port, e)
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("Dashboard: %s", URL)
    return server


def _script_json(obj) -> str:
    return json.dumps(obj).replace("</", "<\\/")


def page(org) -> str:
    cfg = storage.load_config()
    provider = provider_of(cfg)
    options = "".join(f'<option value="{k}"{" selected" if k == provider else ""}>{html.escape(p["name"])}</option>'
                      for k, p in brain.PROVIDERS.items())
    return PAGE.substitute(
        options=options,
        api_base=html.escape(cfg.get("api_base", "")),
        model=html.escape(cfg.get("model", "")),
        folders=html.escape("\n".join(map(str, org.folders))),
        rows=rows_html(""),
        providers=_script_json(brain.PROVIDERS),
        saved_keys=_script_json({k: True for k in cfg.get("keys", {})}),
    )


PAGE = Template("""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Smart Organizer</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--text:#1a1d23;--muted:#6b7280;--line:#e5e7eb;--accent:#2563eb;--ok:#16a34a;--bad:#dc2626;--warn:#d97706}
@media (prefers-color-scheme:dark){:root{--bg:#0f1115;--card:#181b21;--text:#e6e8eb;--muted:#9aa1ac;--line:#2a2f37;--accent:#60a5fa;--ok:#4ade80;--bad:#f87171;--warn:#fbbf24}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:960px;margin:0 auto;padding:24px 16px 64px}
header{display:flex;align-items:center;gap:16px;flex-wrap:wrap;margin-bottom:20px}
h1{font-size:22px;margin:0;flex:1}h2{font-size:16px;margin:0 0 12px}
a{color:var(--accent)}code{font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px;margin-bottom:16px}
.status{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
.stat .label{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
.stat .value{word-break:break-word}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px;background:var(--muted)}
.dot.ok{background:var(--ok)}.dot.bad{background:var(--bad)}.dot.warn{background:var(--warn)}
button{font:inherit;border:1px solid var(--accent);background:var(--accent);color:#fff;border-radius:8px;padding:7px 14px;cursor:pointer}
button.ghost{background:transparent;color:var(--accent)}button:hover{filter:brightness(1.1)}button:disabled{opacity:.6;cursor:wait}
input,textarea,select{font:inherit;width:100%;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--text)}
textarea{min-height:84px;font-family:ui-monospace,monospace;font-size:13px}
label{display:block;font-size:13px;color:var(--muted);margin:12px 0 4px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:0 16px}@media(max-width:640px){.grid2{grid-template-columns:1fr}}
.row{display:flex;gap:8px}.row input{flex:1}
.hint{font-size:13px;color:var(--muted);margin:6px 0 0}
.result{margin-top:12px;padding:10px 12px;border-radius:8px;font-size:14px;display:none}
.result.ok{display:block;background:color-mix(in srgb,var(--ok) 14%,transparent)}.result.bad{display:block;background:color-mix(in srgb,var(--bad) 14%,transparent)}
.actions{display:flex;gap:10px;margin-top:16px;flex-wrap:wrap}
.banner{border-color:var(--warn)}
table{width:100%;border-collapse:collapse}td{padding:10px 6px;border-top:1px solid var(--line);vertical-align:top}
.new{font-weight:500;word-break:break-all}.folder{color:var(--accent)}
.muted{color:var(--muted)}.small{font-size:13px}.nowrap{white-space:nowrap}.right{text-align:right}.empty{text-align:center;padding:28px}
@media(max-width:640px){td.nowrap{white-space:normal;font-size:12px;width:56px}}
.toolbar{display:flex;gap:12px;align-items:center;margin-bottom:8px}.toolbar h2{margin:0;flex:1}.toolbar input{max-width:260px}
pre{margin:0;max-height:260px;overflow:auto;font-size:12.5px;white-space:pre-wrap;color:var(--muted)}
details summary{cursor:pointer;font-weight:600}
[hidden]{display:none!important}
#toast{position:fixed;bottom:20px;left:50%;transform:translateX(-50%);background:var(--text);color:var(--bg);padding:10px 16px;border-radius:8px;opacity:0;transition:opacity .2s;pointer-events:none}
#toast.show{opacity:1}
</style></head><body><main>
<header><h1>Smart Organizer</h1><button id="pause" class="ghost">Pause 1 hour</button></header>

<section class="card status">
  <div class="stat"><div class="label">Organizer</div><div class="value" id="state"><span class="dot"></span>…</div></div>
  <div class="stat"><div class="label">AI</div><div class="value" id="ai"><span class="dot"></span>checking…</div></div>
  <div class="stat"><div class="label">Watching</div><div class="value small" id="folders">…</div></div>
</section>

<section class="card" id="setup-card"><details id="setup"><summary id="setup-title">Settings</summary>
<form method="post" action="/settings" id="form">
  <label for="provider">AI provider</label>
  <select id="provider" name="provider">$options</select>
  <p class="hint" id="privacy"></p>

  <div id="base-row"><label for="api_base">Server address</label>
    <input id="api_base" name="api_base" value="$api_base" placeholder="http://127.0.0.1:8080/v1"></div>

  <div id="key-row"><label for="api_key">API key <a id="key-link" target="_blank" rel="noopener">Get a key</a></label>
    <input id="api_key" name="api_key" type="password" autocomplete="off">
    <label style="display:flex;gap:8px;align-items:center;margin-top:6px"><input type="checkbox" name="clear_key" style="width:auto"> Remove the saved key for this provider</label></div>

  <label for="model">Model</label>
  <div class="row"><input id="model" name="model" value="$model" placeholder="Blank = the server's first model">
    <button type="button" class="ghost" id="load-models">List models</button></div>
  <select id="model-pick" hidden style="margin-top:8px"></select>
  <p class="hint">Pick a model that can see images (e.g. Qwen-VL, Gemma 3, GPT-4.1, Gemini) so screenshots are sorted by what's in them.</p>

  <label for="folders_in">Watched folders (one per line; blank = Downloads, Desktop, Screenshots)</label>
  <textarea id="folders_in" name="folders">$folders</textarea>

  <div class="result" id="result"></div>
  <div class="actions"><button type="button" class="ghost" id="test">Test connection</button><button type="submit">Save</button></div>
</form></details></section>

<section class="card">
  <div class="toolbar"><h2>Recent activity</h2><input id="q" type="search" placeholder="Search name or summary"></div>
  <table><tbody id="rows">$rows</tbody></table>
</section>

<section class="card"><details><summary>Log</summary><pre id="log"></pre></details></section>
</main><div id="toast"></div>
<script>
const PROVIDERS = $providers, SAVED_KEYS = $saved_keys;
const el = id => document.getElementById(id);
function toast(msg){ const t = el('toast'); t.textContent = msg; t.classList.add('show'); setTimeout(() => t.classList.remove('show'), 2500); }
async function post(url, data){ const r = await fetch(url, {method: 'POST', body: new URLSearchParams(data)}); return r.json(); }
function dot(cls, text){ const d = document.createElement('span'); d.className = 'dot ' + cls; const s = document.createElement('span'); s.textContent = text; return [d, s]; }

function applyProvider(fill){
  const id = el('provider').value, p = PROVIDERS[id], hosted = !p.local && id !== 'custom';
  if (fill) { el('api_base').value = p.base; el('model').value = p.model; el('result').className = 'result'; el('model-pick').hidden = true; }
  el('api_base').placeholder = id === 'auto' ? 'Blank = find a local AI automatically, or type its address' : 'http://127.0.0.1:8080/v1';
  el('key-row').hidden = !!p.local;
  el('key-link').hidden = !p.key_url; el('key-link').href = p.key_url || '#';
  el('api_key').placeholder = SAVED_KEYS[id] ? 'Saved (hidden). Paste a new key to replace it.' : (hosted ? 'Paste your API key' : 'Only if your server needs one');
  const privacy = el('privacy'); privacy.replaceChildren();
  privacy.append(p.local ? 'Private: everything stays on this computer. ' : (id === 'custom' ? 'Any OpenAI-compatible server, local or online. ' :
    'Short text snippets and small previews of new files are sent to ' + p.name + '. '));
  if (p.note) privacy.append(p.note + ' ');
  if (p.help) { const a = document.createElement('a'); a.href = p.help; a.target = '_blank'; a.rel = 'noopener'; a.textContent = 'Install ' + p.name; privacy.append(a); }
  if (id === 'auto') privacy.append('Finds a running llama.cpp, Ollama, LM Studio or vLLM server by itself.');
}
el('provider').onchange = () => applyProvider(true);

function showResult(ok, text){ const r = el('result'); r.className = 'result ' + (ok ? 'ok' : 'bad'); r.textContent = (ok ? '✓ ' : '✗ ') + text; }
el('test').onclick = async () => {
  const b = el('test'); b.disabled = true; b.textContent = 'Testing…';
  try { const d = await post('/test', new FormData(el('form'))); showResult(d.ok, d.text); if (d.ok && !el('model').value) el('model').placeholder = d.model; }
  finally { b.disabled = false; b.textContent = 'Test connection'; }
};
el('load-models').onclick = async () => {
  const d = await post('/models', new FormData(el('form')));
  if (d.error) return showResult(false, d.error);
  const pick = el('model-pick'), head = document.createElement('option');
  head.value = ''; head.textContent = 'Choose from ' + d.models.length + ' models…';
  pick.replaceChildren(head, ...d.models.map(m => { const o = document.createElement('option'); o.value = o.textContent = m; o.selected = m === el('model').value; return o; }));
  pick.hidden = false;
};
el('model-pick').onchange = e => { if (e.target.value) el('model').value = e.target.value; };

let pausedUntil = 0, setupShown = false;
async function refresh(){
  const d = await (await fetch('/activity?q=' + encodeURIComponent(el('q').value))).json();
  el('rows').innerHTML = d.rows; el('log').textContent = d.log;
}
async function status(){
  const d = await (await fetch('/status')).json();
  pausedUntil = d.paused_until;
  el('state').replaceChildren(...(pausedUntil ? dot('warn', 'Paused until ' + new Date(pausedUntil * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}))
                                              : dot('ok', d.dry_run ? 'Running (dry run: nothing moves)' : 'Running')));
  el('ai').replaceChildren(...dot(d.ai.ok ? 'ok' : 'bad', d.ai.ok ? d.ai.text : 'Not connected: ' + d.ai.text));
  el('folders').textContent = d.folders.join(', ') || 'nothing';
  el('pause').textContent = pausedUntil ? 'Resume' : 'Pause 1 hour';
  el('setup-card').classList.toggle('banner', !d.ai.ok);
  el('setup-title').textContent = d.ai.ok ? 'Settings' : 'Connect an AI to start organizing';
  if (!d.ai.ok && !setupShown) { el('setup').open = true; setupShown = true; }
}
el('pause').onclick = async () => { await post('/pause', {minutes: pausedUntil ? 0 : 60}); status(); };
el('q').oninput = refresh;
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-undo]'); if (!b) return;
  b.disabled = true; toast((await post('/undo', {id: b.dataset.undo})).msg); refresh();
});
if (location.search.includes('saved')) { toast('Settings saved'); history.replaceState(null, '', '/'); }
applyProvider(false); refresh(); status(); setInterval(refresh, 3000); setInterval(status, 15000);
</script></body></html>""")
