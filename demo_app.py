# CanaryDoom demo app: checkout service behind the checkout_v2 Flagsmith flag.
# Server-side SDK, LOCAL evaluation. Each request evaluates once; the exact result
# is stamped on the telemetry event. Never evaluate twice per request.
import os, time, uuid, json, sqlite3, threading, requests
from flask import Flask, request, jsonify, render_template_string
import flagsmith

DB = os.environ.get('CANARYDOOM_DB', 'canarydoom.db')
REFRESH = int(os.environ.get('FS_REFRESH_SECONDS', '10'))
fs = flagsmith.Flagsmith(environment_key=os.environ['FS_SERVER_KEY'],
                         enable_local_evaluation=True,
                         environment_refresh_interval_seconds=REFRESH)

SHELL_CSS = """
  :root { --ink:#0f172a; --mut:#64748b; --line:#e2e8f0; --bg:#f8fafc; --sky:#38bdf8; --ind:#818cf8; }
  * { box-sizing: border-box; }
  body { font-family: -apple-system, system-ui, 'Segoe UI', sans-serif; margin: 0; background: var(--bg); color: var(--ink); -webkit-font-smoothing: antialiased; }
  main { max-width: 760px; margin: 0 auto; padding: 18px 20px 56px; }
  nav { display:flex; align-items:center; gap:6px; flex-wrap:wrap; padding: 4px 0 18px; }
  nav .brand { display:flex; align-items:center; gap:10px; font-weight:800; font-size:17px; color:var(--ink); text-decoration:none; margin-right:auto; }
  nav .logo { width:30px; height:30px; border-radius:9px; background:linear-gradient(135deg,var(--sky),var(--ind)); color:#fff; display:grid; place-items:center; font-weight:900; }
  nav a.l { font-size:13px; color:var(--mut); text-decoration:none; padding:6px 10px; border-radius:999px; }
  nav a.l:hover, nav a.l.on { background:#fff; color:var(--ink); box-shadow:0 0 0 1px var(--line); }
  h1 { font-size: 26px; margin: 4px 0 6px; letter-spacing:-.3px; }
  h2 { font-size: 15px; margin: 0 0 8px; }
  .sub { color: var(--mut); margin: 0 0 18px; font-size: 15px; line-height:1.55; }
  .muted { color: var(--mut); font-size: 13px; }
  .card { background:#fff; border:1px solid var(--line); border-radius:14px; padding:16px; margin:12px 0; box-shadow:0 1px 2px rgba(15,23,42,.04); }
  .grid { display:grid; grid-template-columns: repeat(auto-fit,minmax(140px,1fr)); gap:10px; }
  .g3 { grid-template-columns: repeat(3,1fr); } .g2 { grid-template-columns: repeat(2,1fr); }
  .chips { display:flex; flex-wrap:wrap; gap:8px; margin:0 0 6px; } .chips span { font-size:12.5px; font-weight:600; padding:6px 12px; border-radius:999px; background:#fff; border:1px solid var(--line); color:#334155; }
  @media (max-width:560px) { nav .brand { flex-basis:100%; margin-bottom:6px; } .grid { grid-template-columns: repeat(2,1fr); } .g3 { grid-template-columns: repeat(3,1fr); gap:8px; } .g3 .stat { padding:12px 10px; } .g3 .stat b { font-size:18px; white-space:nowrap; } .stat b { font-size:22px; } .g2m { grid-template-columns:1fr !important; } }
  .stat { background:#fff; border:1px solid var(--line); border-radius:14px; padding:14px; }
  .stat b { display:block; font-size:24px; overflow-wrap:anywhere; letter-spacing:-.5px; } .stat span { font-size:12px; color:var(--mut); text-transform:uppercase; letter-spacing:.8px; }
  a.tile { display:block; background:#fff; border:1px solid var(--line); border-radius:14px; padding:16px; text-decoration:none; color:var(--ink); transition:transform .12s, box-shadow .12s; }
  a.tile:hover { transform:translateY(-2px); box-shadow:0 8px 24px rgba(15,23,42,.08); }
  a.tile b { font-size:16px; } a.tile small { display:block; color:var(--mut); margin-top:4px; line-height:1.45; font-size:13px; }
  a.tile i { font-style:normal; font-size:11px; font-weight:700; color:#0369a1; background:#e0f2fe; padding:2px 8px; border-radius:999px; float:right; }
  .pill { font-size:12px; padding:3px 10px; border-radius:999px; font-weight:700; display:inline-block; }
  .ok { background:#dcfce7; color:#166534; } .bad { background:#fee2e2; color:#991b1b; } .neu { background:#e2e8f0; color:#475569; }
  table { width:100%; border-collapse:collapse; font-size:13px; } th { text-align:left; color:var(--mut); font-weight:600; font-size:11px; text-transform:uppercase; letter-spacing:.8px; padding:6px 8px; border-bottom:1px solid var(--line); }
  td { padding:7px 8px; border-bottom:1px solid #f1f5f9; font-family: ui-monospace,Menlo,monospace; font-size:12px; } .tw { overflow-x:auto; }
  .dots { display:grid; grid-template-columns: repeat(auto-fill,minmax(14px,1fr)); gap:4px; }
  .dots i { aspect-ratio:1; border-radius:4px; background:#e2e8f0; } .dots i.on { background:linear-gradient(135deg,var(--sky),var(--ind)); }
  code { background:#eef2f7; padding:1px 6px; border-radius:5px; font-size:12.5px; }
  a { color:#0369a1; }
  .hero { padding:22px; border-radius:18px; background:linear-gradient(135deg,#0f172a,#1e293b); color:#e2e8f0; margin:4px 0 16px; }
  .hero h1 { color:#fff; font-size:30px; } .hero p { color:#94a3b8; margin:0 0 14px; line-height:1.55; }
  .btn { display:inline-block; padding:11px 18px; border-radius:11px; background:linear-gradient(135deg,var(--sky),var(--ind)); color:#0b1220; font-weight:800; text-decoration:none; font-size:14px; }
  footer { margin-top:28px; font-size:12px; color:var(--mut); text-align:center; }

  main > * { animation: up .6s cubic-bezier(.22,1,.36,1) both; } main > *:nth-child(2) { animation-delay:.05s } main > *:nth-child(3) { animation-delay:.1s } main > *:nth-child(4) { animation-delay:.15s } main > *:nth-child(5) { animation-delay:.2s }
  @keyframes up { from { opacity:0; transform: translateY(14px) scale(.99); } to { opacity:1; transform:none; } }
  .hero { position:relative; overflow:hidden; } .hero::before { content:''; position:absolute; width:340px; height:340px; right:-90px; top:-120px; background: radial-gradient(circle, rgba(56,189,248,.35), transparent 65%); animation: glow 7s ease-in-out infinite alternate; }
  @keyframes glow { from { transform: translate(0,0) scale(1); } to { transform: translate(-30px,20px) scale(1.2); } }
  .hero > * { position:relative; }
  .btn, button { transition: transform .15s cubic-bezier(.22,1,.36,1), box-shadow .2s, filter .2s; cursor:pointer; }
  .btn:hover { transform: translateY(-2px); box-shadow: 0 10px 26px rgba(56,189,248,.45); filter: brightness(1.06); }
  .btn:active, button:active { transform: translateY(1px) scale(.96); }
  input { transition: border-color .2s, box-shadow .2s; } input:focus { outline:none; border-color:#38bdf8 !important; box-shadow:0 0 0 4px rgba(56,189,248,.18); }
  .stat { transition: transform .2s, box-shadow .2s; } .stat:hover { transform: translateY(-2px); box-shadow:0 8px 22px rgba(15,23,42,.07); }
  a.tile:active { transform: scale(.985); }
  .chips span { transition: transform .15s, border-color .15s; } .chips span:hover { transform: translateY(-2px); border-color:#38bdf8; }
  .dots i { animation: dpop .5s cubic-bezier(.34,1.56,.64,1) both; animation-delay: calc(var(--i) * 3ms); transition: transform .12s; } .dots i:hover { transform: scale(1.5); }
  @keyframes dpop { from { transform: scale(0); } to { transform: scale(1); } }
  tr { transition: background .15s; } tbody tr:hover, table tr:hover td { background:#f8fafc; }
  .pill { letter-spacing:.2px; }
  button.ctl { display:flex; align-items:center; gap:12px; width:100%; padding:10px 14px; border-radius:14px; border:1px solid var(--line); background:#f1f5f9; color:var(--ink); font-size:15px; font-weight:700; text-align:left; }
  button.ctl .knob { width:46px; height:26px; border-radius:999px; background:#cbd5e1; position:relative; flex:none; transition:background .25s; } button.ctl .knob::after { content:''; position:absolute; top:3px; left:3px; width:20px; height:20px; border-radius:50%; background:#fff; box-shadow:0 1px 4px rgba(0,0,0,.25); transition:transform .25s cubic-bezier(.34,1.56,.64,1); }
  button.ctl.on { background:#fee2e2; border-color:#fecaca; } button.ctl.on .knob { background:#ef4444; } button.ctl.on .knob::after { transform:translateX(20px); } button.ctl:disabled { opacity:.6; }
  .btn.loading { opacity:.8; pointer-events:none; } .prog { display:none; height:10px; background:#e2e8f0; border-radius:999px; overflow:hidden; margin-top:14px; } .prog i { display:block; height:100%; width:0; background:linear-gradient(90deg,var(--sky),var(--ind)); border-radius:999px; transition:width .2s; }
  nav a.back { font-weight:600; border:1px solid var(--line); background:#fff; }
  .tip { position:absolute; z-index:5; transform:translate(-50%,-100%); background:#0f172a; color:#fff; font-size:12px; font-weight:700; padding:5px 10px; border-radius:8px; white-space:nowrap; pointer-events:none; box-shadow:0 6px 18px rgba(15,23,42,.3); animation:tipin .18s cubic-bezier(.34,1.56,.64,1); } .tip::after { content:''; position:absolute; left:50%; bottom:-4px; width:8px; height:8px; background:#0f172a; transform:translateX(-50%) rotate(45deg); } .tip small { font-weight:500; opacity:.7; margin-left:6px; }
  @keyframes tipin { from { opacity:0; transform:translate(-50%,-80%) scale(.85); } to { opacity:1; } }
  .dots i.sel { outline:2px solid #0f172a; outline-offset:1px; transform:scale(1.4); } .dots i { cursor:pointer; }
  @media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation: none !important; transition: none !important; } }
"""
NAV = """<nav><a class="brand" href="/"><span class="logo">F</span>CanaryDoom</a>
 {% if back %}<a class="l back" href="/">&larr; Home</a>{% endif %}</nav>"""
def page(title, body_tpl, cur='', back=True, **ctx):
    tpl = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width, initial-scale=1"><title>{{ title }} - CanaryDoom</title><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 32 32%27%3E%3Crect width=%2732%27 height=%2732%27 rx=%278%27 fill=%27%2338bdf8%27/%3E%3Ctext x=%2716%27 y=%2723%27 font-size=%2720%27 font-weight=%27bold%27 text-anchor=%27middle%27 fill=%27%230b1220%27 font-family=%27sans-serif%27%3EF%3C/text%3E%3C/svg%3E"><meta name="theme-color" content="#0b1220"><meta name="description" content="CanaryDoom is an AI release agent for Flagsmith. It reads live telemetry, proposes a rollout change, and a human approves it on their phone."><meta property="og:title" content="CanaryDoom, an AI release agent for Flagsmith"><meta property="og:description" content="Describe a goal, review the evidence-backed plan, approve on your phone. Built for Toggle Wars (AI agents track).">'
           '<style>' + SHELL_CSS + '</style></head><body><main>' + NAV + body_tpl +
           '<footer>CanaryDoom &middot; built for Toggle Wars with Flagsmith &middot; AI assistance (Instinct) disclosed</footer></main>'
           '<script>document.querySelectorAll(".stat b").forEach(function(el){var m=el.textContent.trim().match(/^(\\d+(?:\\.\\d+)?)(%?)$/);if(!m||matchMedia("(prefers-reduced-motion: reduce)").matches)return;var to=parseFloat(m[1]),dec=m[1].indexOf(".")>-1?1:0,t0=performance.now();(function f(n){var k=Math.min(1,(n-t0)/900),e=1-Math.pow(1-k,3);el.textContent=(to*e).toFixed(dec)+m[2];if(k<1)requestAnimationFrame(f)})(t0)});</script></body></html>')
    return render_template_string(tpl, title=title, cur=cur, back=back, **ctx)
def wants_html():
    if request.args.get('format') == 'json': return False
    return 'text/html' in request.headers.get('Accept', '')

LANDING_BODY = """
<div class="hero"><h1>Release features without the 3 AM panic.</h1>
 <p>CanaryDoom is an AI release agent for Flagsmith. It watches live telemetry, finds the root cause when errors appear, and proposes a rollout change. A human approves it on their phone. Nothing ships without that tap.</p></div>
<div class="chips"><span>Flag: checkout_v2</span><span>3 safety gates</span><span>Human approval</span><span>Free tier</span></div>
<a class="tile" href="https://canarydoom-control.onrender.com/dashboard" style="display:flex;align-items:center;gap:14px;border:1px solid #38bdf8;background:linear-gradient(135deg,#f0f9ff,#eef2ff)">
 <span class="logo" style="width:44px;height:44px;border-radius:12px;background:linear-gradient(135deg,#38bdf8,#818cf8);color:#fff;display:grid;place-items:center;font-weight:900;font-size:20px;flex:none">&#8594;</span>
 <span style="flex:1"><b style="font-size:17px">Go to the agent dashboard</b><small>Watch the rollout, ask the AI release agent, stage a change and approve it from your phone.</small></span></a>
<h2 style="margin-top:20px">Explore the live demo service</h2>
<div class="grid g2 g2m">
 <a class="tile" href="/checkout"><i>live</i><b>Checkout</b><small>One request, evaluated against the flag right now. See the v1 or v2 experience for any identity.</small></a>
 <a class="tile" href="/events"><i>telemetry</i><b>Events</b><small>Every request this service served, with error rate and unique identities.</small></a>
 <a class="tile" href="/cohort-probe"><i>cohort</i><b>Cohort</b><small>Which of the 300 test identities are in the rollout, shown as a live map.</small></a>
 <a class="tile" href="/health"><i>status</i><b>Health</b><small>Service status, fault switch and a user traffic button.</small></a></div>
<div class="card"><h2>How it stays safe</h2>
 <p class="sub" style="margin:0">Approval links are single-use, hash-bound and expire. The agent can only call a whitelist of tools. A policy engine refuses big jumps and rollouts without fresh traffic. Every step is written to an audit journal and recovery is verified after each change.</p></div>
"""

CHECKOUT_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CanaryDoom checkout</title><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 32 32%27%3E%3Crect width=%2732%27 height=%2732%27 rx=%278%27 fill=%27%2338bdf8%27/%3E%3Ctext x=%2716%27 y=%2723%27 font-size=%2720%27 font-weight=%27bold%27 text-anchor=%27middle%27 fill=%27%230b1220%27 font-family=%27sans-serif%27%3EF%3C/text%3E%3C/svg%3E"><meta name="theme-color" content="#0b1220"><meta name="description" content="CanaryDoom is an AI release agent for Flagsmith. It reads live telemetry, proposes a rollout change, and a human approves it on their phone."><meta property="og:title" content="CanaryDoom, an AI release agent for Flagsmith"><meta property="og:description" content="Describe a goal, review the evidence-backed plan, approve on your phone. Built for Toggle Wars (AI agents track).">
<style>
  body { font-family: -apple-system, system-ui, sans-serif; margin: 0; background: #f8fafc; color: #0f172a; }
  main { max-width: 640px; margin: 0 auto; padding: 24px 20px 48px; }
  .topbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }
  h1 { font-size: 22px; margin: 0; }
  .flag { font-size: 13px; padding: 4px 10px; border-radius: 999px; font-weight: 600; }
  .on { background: #dcfce7; color: #166534; }
  .off { background: #e2e8f0; color: #475569; }
  .card { background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 16px; margin: 12px 0; }
  .card h2 { font-size: 15px; margin: 0 0 8px; }
  .badge { display: inline-block; font-size: 12px; padding: 2px 8px; border-radius: 6px; background: #e2e8f0; color: #475569; }
  .live { background: #38bdf8; color: #fff; }
  .row { display: flex; justify-content: space-between; font-size: 14px; padding: 6px 0; border-bottom: 1px solid #f1f5f9; }
  .row:last-child { border-bottom: 0; }
  .err { background: #fef2f2; border-color: #fecaca; color: #991b1b; }
  .muted { color: #64748b; font-size: 13px; }
  form { margin: 16px 0; display: flex; gap: 8px; }
  input { flex: 1; padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 15px; }
  button { padding: 10px 16px; border: 0; border-radius: 8px; background: #0f172a; color: #fff; font-size: 15px; }
  a { color: #0369a1; }
  .card { animation: up .6s cubic-bezier(.22,1,.36,1) both; transition: transform .2s, box-shadow .2s; box-shadow: 0 1px 2px rgba(15,23,42,.04); } .card:nth-of-type(2) { animation-delay:.08s }
  .card:hover { transform: translateY(-2px); box-shadow: 0 10px 28px rgba(15,23,42,.07); }
  @keyframes up { from { opacity:0; transform: translateY(14px) scale(.99); } to { opacity:1; transform:none; } }
  .flag { transition: transform .2s; } .flag:hover { transform: scale(1.06); }
  .badge.live { box-shadow: 0 0 0 0 rgba(56,189,248,.6); animation: ring 2.2s infinite; } @keyframes ring { 0% { box-shadow: 0 0 0 0 rgba(56,189,248,.5); } 70%,100% { box-shadow: 0 0 0 8px rgba(56,189,248,0); } }
  button { transition: transform .15s cubic-bezier(.22,1,.36,1), box-shadow .2s; cursor:pointer; } button:hover { transform: translateY(-2px); box-shadow:0 8px 20px rgba(15,23,42,.25); } button:active { transform: translateY(1px) scale(.96); }
  input { transition: border-color .2s, box-shadow .2s; } input:focus { outline:none; border-color:#38bdf8; box-shadow:0 0 0 4px rgba(56,189,248,.18); }
  .row { transition: background .15s; } .row:hover { background:#f8fafc; }
  @media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation: none !important; transition: none !important; } }
</style>
</head>
<body>
<main>
  <div class="topbar">
    <h1>Checkout</h1>
    <span class="flag {{ 'on' if enabled else 'off' }}">checkout_v2: {{ 'ON' if enabled else 'OFF' }}</span>
    <span class="badge" title="multivariate A/B flag, provisioned as a Flagsmith experiment">layout: {{ layout }}</span>
  </div>
  <p class="muted">Identity <b>{{ identity }}</b>, request <code>{{ request_id[:8] }}</code>, {{ latency_ms }} ms.</p>
  {% if error %}
  <div class="card err"><b>Failed (HTTP {{ status }})</b><br>{{ error }}</div>
  {% endif %}
  <div class="card">
    <h2>Served to you <span class="badge live">{{ 'v2 (treatment)' if enabled else 'v1 (control)' }}</span></h2>
    {% if enabled %}
    <div class="row"><span>Payment flow</span><b>New one-page checkout</b></div>
    <div class="row"><span>Upstream timeout</span><b>{{ timeout_ms }} ms</b></div>
    <div class="row"><span>Recommendation engine</span><b>Enabled</b></div>
    {% else %}
    <div class="row"><span>Payment flow</span><b>Classic 3-step checkout</b></div>
    <div class="row"><span>Upstream timeout</span><b>Default (2000 ms)</b></div>
    <div class="row"><span>Recommendation engine</span><b>Disabled</b></div>
    {% endif %}
  </div>
  <div class="card">
    <h2>The other side of the flag</h2>
    {% if enabled %}
    <div class="row"><span>Payment flow</span><span>Classic 3-step checkout</span></div>
    <div class="row"><span>Upstream timeout</span><span>Default (2000 ms)</span></div>
    {% else %}
    <div class="row"><span>Payment flow</span><span>New one-page checkout</span></div>
    <div class="row"><span>Upstream timeout</span><span>Configured by flag value</span></div>
    {% endif %}
    <p class="muted">Users outside the rollout cohort see this version. CanaryDoom moves identities
       between the two by changing the flag percentage in Flagsmith, with human approval.</p>
  </div>
  <form method="get" action="/checkout">
    <input name="identity" placeholder="Try identity, e.g. user_042" value="{{ identity if identity != 'anonymous' else '' }}">
    <button type="submit">Check</button>
  </form>
  <p class="muted"><a href="/">&larr; Home</a> &middot; <a href="/checkout?identity={{ identity }}&format=json">JSON</a></p>
</main>
</body>
</html>
"""

app = Flask(__name__)
_fault_on = False
_lock = threading.Lock()

def _emit_metric_event(identity, variant):
    """Best-effort experiment metric event to Flagsmith (/api/v1/events/):
    an error on this request, tied to the identity and the A/B flag."""
    def go():
        try:
            requests.post('https://api.flagsmith.com/api/v1/events/',
                headers={'X-Environment-Key': os.environ['FS_SERVER_KEY']},
                json={'events': [{'event': os.environ.get('CANARYDOOM_EXP_EVENT', 'checkout_error'),
                                  'feature_name': os.environ.get('CANARYDOOM_EXP_FLAG', 'checkout_layout'),
                                  'identifier': identity,
                                  'timestamp': int(time.time()),
                                  'traits': {'variant': variant}}]}, timeout=4)
        except Exception:
            pass
    threading.Thread(target=go, daemon=True).start()

def db():
    c = sqlite3.connect(DB, timeout=30)
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('''CREATE TABLE IF NOT EXISTS events(
        request_id TEXT PRIMARY KEY, ts REAL, identity TEXT, endpoint TEXT,
        flag_enabled INTEGER, timeout_ms INTEGER, latency_ms REAL,
        status INTEGER, error TEXT, payload TEXT)''')
    return c


@app.route('/')
def index():
    return page('Release agent for Flagsmith', LANDING_BODY, back=False)

@app.route('/health')
def health():
    if wants_html():
        with _lock: f = _fault_on
        return page('Health', """<h1>Health</h1><p class="sub">Service status and demo controls.</p>
        <div class="grid g2"><div class="stat"><span>Service</span><b><span class="pill ok">OK</span></b></div>
        <div class="stat"><span>Fault switch</span><b><span class="pill {{ 'bad' if f else 'neu' }}" id="fpill">{{ 'ON' if f else 'OFF' }}</span></b></div></div>
        <div class="card"><h2>Fault switch</h2>
         <p class="muted" style="margin:0 0 12px">ON makes users on the new checkout (v2) get 504 errors. This is the incident the agent detects and rolls back.</p>
         <button class="ctl {{ 'on' if f }}" id="fbtn" type="button" role="switch" aria-checked="{{ 'true' if f else 'false' }}"><span class="knob"></span><span class="lab" id="flab">{{ 'Fault ON' if f else 'Fault OFF' }}</span></button></div>
        <div class="card"><h2>User traffic</h2>
         <p class="muted" style="margin:0 0 12px">Sends one checkout request for each of the 300 test users, so the agent has fresh telemetry.</p>
         <button class="btn" id="tbtn" type="button">Generate user traffic</button>
         <div class="prog" id="prog"><i id="progfill"></i></div><div class="muted" id="ptxt" style="margin-top:8px"></div></div>
        <script>
        (function(){
          var fb=document.getElementById('fbtn'), fl=document.getElementById('flab'), fp=document.getElementById('fpill');
          function paint(on){ fb.classList.toggle('on',on); fb.setAttribute('aria-checked',on?'true':'false'); fl.textContent=on?'Fault ON':'Fault OFF'; fp.textContent=on?'ON':'OFF'; fp.className='pill '+(on?'bad':'neu'); }
          fb.onclick=function(){ if(fb.disabled)return; var want=!fb.classList.contains('on'); fb.disabled=true; fl.textContent='Switching...';
            fetch('/fault/'+(want?'on':'off')).then(function(r){return r.json()}).then(function(j){paint(!!j.fault_on)}).catch(function(){paint(!want)}).then(function(){fb.disabled=false}); };
          var tb=document.getElementById('tbtn'), pr=document.getElementById('prog'), pf=document.getElementById('progfill'), pt=document.getElementById('ptxt');
          tb.onclick=function(){ if(tb.disabled)return; tb.disabled=true; tb.classList.add('loading'); tb.textContent='Sending traffic...'; pr.style.display='block';
            var ids=[]; for(var i=1;i<=300;i++) ids.push('user_'+String(i).padStart(3,'0'));
            var done=0, errs=0, next=0, N=ids.length;
            function worker(){ if(next>=N) return Promise.resolve(); var id=ids[next++];
              return fetch('/checkout?format=json&identity='+id).then(function(r){ if(!r.ok) errs++; }).catch(function(){errs++}).then(function(){ done++; pf.style.width=(100*done/N)+'%'; pt.textContent=done+' / '+N+' users'; return worker(); }); }
            Promise.all([worker(),worker(),worker(),worker(),worker(),worker()]).then(function(){ tb.disabled=false; tb.classList.remove('loading'); tb.textContent='Generate user traffic'; pt.textContent='Done: '+N+' requests sent'+(errs?(', '+errs+' returned errors (expected if the fault switch is ON)'):', no errors'); });
          };
        })();
        </script>""", f=f)
    return jsonify(ok=True)

@app.errorhandler(404)
def not_found(e):
    if 'text/html' in request.headers.get('Accept', ''):
        return page('Not found', """<h1>Page not found</h1><p class="sub">That route does not exist on this service.</p><a class="btn" href="/">Back to CanaryDoom</a>"""), 404
    return jsonify(error='not found'), 404

@app.errorhandler(405)
def bad_method(e):
    return jsonify(error='method not allowed'), 405

@app.route('/fault/<state>')
def fault(state):
    global _fault_on
    if state not in ('on', 'off', 'status'):
        return jsonify(error="use /fault/on, /fault/off or /fault/status"), 400
    with _lock:
        if state != 'status':
            _fault_on = (state == 'on')
        cur = _fault_on
    return jsonify(fault_on=cur)

@app.route('/checkout')
def checkout():
    t0 = time.time()
    identity = request.args.get('identity', 'anonymous')
    rid = str(uuid.uuid4())
    status, err = 200, None
    flags = fs.get_identity_flags(identity)          # single evaluation, stamped below
    enabled = flags.is_feature_enabled('checkout_v2')
    val = flags.get_feature_value('checkout_v2')
    # multivariate A/B flag; the experiment assigns control/treatment per identity
    layout = flags.get_feature_value('checkout_layout') or 'control'
    timeout_ms = None
    try:
        timeout_ms = json.loads(val).get('timeout_ms') if val else None
    except Exception:
        pass
    if enabled:
        # checkout_v2 path: when the fault switch is on, this version's aggressive
        # timeout makes the upstream call fail for the treatment cohort
        with _lock:
            f = _fault_on
        if f:
            status, err = 504, f'upstream timeout after timeout_ms={timeout_ms}'
        time.sleep(0.02)
    else:
        time.sleep(0.02)  # stable v1 path
    lat = (time.time() - t0) * 1000
    payload = {'timeout_ms': timeout_ms} if enabled else {}
    payload['layout'] = layout
    if status >= 500:
        _emit_metric_event(identity, layout)
    c = db()
    c.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)',
              (rid, time.time(), identity, 'checkout', int(enabled), timeout_ms,
               round(lat, 2), status, err, json.dumps(payload)))
    c.commit(); c.close()
    body = {'request_id': rid, 'identity': identity, 'checkout_v2': enabled,
            'checkout_layout': layout}
    if err: body['error'] = err
    if request.args.get('format') == 'json':
        return jsonify(body), status
    return render_template_string(CHECKOUT_PAGE, identity=identity, enabled=enabled,
                                  timeout_ms=timeout_ms, error=err, status=status,
                                  layout=layout,
                                  request_id=rid, latency_ms=round(lat, 1)), status


@app.route('/events')
def events():
    try:
        since = float(request.args.get('since', '0'))
    except (TypeError, ValueError):
        return jsonify(error='since must be a number (unix seconds)'), 400
    c = db()
    rows = c.execute('SELECT request_id,ts,identity,endpoint,flag_enabled,timeout_ms,latency_ms,status,error FROM events WHERE ts>? ORDER BY ts LIMIT 5000', (since,)).fetchall()
    c.close()
    cols = ['request_id','ts','identity','endpoint','flag_enabled','timeout_ms','latency_ms','status','error']
    if wants_html():
        ev = [dict(zip(cols, r)) for r in rows]
        errs = sum(1 for x in ev if x['status'] != 200)
        v2 = sum(1 for x in ev if x['flag_enabled'])
        recent = list(reversed(ev[-30:]))
        return page('Events', """<h1>Events</h1><p class="sub">Telemetry recorded by this service. This is the evidence CanaryDoom reads before it proposes anything.</p>
        <div class="grid"><div class="stat"><span>Requests</span><b>{{ n }}</b></div><div class="stat"><span>Unique identities</span><b>{{ u }}</b></div>
        <div class="stat"><span>On v2</span><b>{{ v2 }}</b></div><div class="stat"><span>Errors</span><b>{{ errs }}</b></div></div>
        <div class="card"><h2>Latest 30</h2>{% if recent %}<div class="tw"><table><tr><th>identity</th><th>flag</th><th>status</th><th>ms</th></tr>
        {% for x in recent %}<tr><td>{{ x.identity }}</td><td>{{ 'v2' if x.flag_enabled else 'v1' }}</td><td><span class="pill {{ 'ok' if x.status==200 else 'bad' }}">{{ x.status }}</span></td><td>{{ x.latency_ms }}</td></tr>{% endfor %}</table></div>
        {% else %}<p class="muted">No events yet. Open <a href="/checkout">/checkout</a> or run traffic and they appear here.</p>{% endif %}</div>
        <p class="muted">JSON for tools: <a href="/events?format=json">/events?format=json</a> (supports ?since=)</p>""",
        cur='events', n=len(ev), u=len({x['identity'] for x in ev}), v2=v2, errs=errs, recent=recent)
    return jsonify(events=[dict(zip(cols, r)) for r in rows])


@app.route('/cohort-probe')
def cohort_probe():
    # What does THIS instance currently see? Evaluate the synthetic identity set.
    try:
        n = int(request.args.get('n', '300'))
    except ValueError:
        return jsonify(error='n must be an integer'), 400
    n = max(1, min(n, 1000))
    on = []
    allids = []
    for i in range(1, n + 1):
        ident = f'user_{i:03d}'
        try:
            flags = fs.get_identity_flags(ident)
            allids.append(ident)
            if flags.is_feature_enabled('checkout_v2'):
                on.append(ident)
        except Exception as e:
            return jsonify(error=str(e)), 500
    if wants_html():
        onset = set(on)
        return page('Cohort', """<h1>Rollout cohort</h1><p class="sub">Each square is one test identity. Blue squares currently get the new checkout (v2). Tap a square to see who it is. Assignment is stable: raising the percentage only adds identities.</p>
        <div class="grid g3"><div class="stat"><span>Identities</span><b>{{ n }}</b></div><div class="stat"><span>On v2</span><b>{{ k }}</b></div>
        <div class="stat"><span>Share</span><b>{{ pct }}%</b></div></div>
        <div class="card" id="cmap" style="position:relative"><div class="dots">{% for i in ids %}<i class="{{ 'on' if i in onset }}" style="--i:{{ loop.index }}" data-id="{{ i }}"></i>{% endfor %}</div></div>
        <script>(function(){var card=document.getElementById("cmap"),tip=null,sel=null;function clear(){if(tip){tip.remove();tip=null}if(sel){sel.classList.remove("sel");sel=null}}card.addEventListener("click",function(e){var t=e.target;if(!t.matches||!t.matches(".dots i")){clear();return}if(sel===t){clear();return}clear();sel=t;t.classList.add("sel");tip=document.createElement("div");tip.className="tip";tip.innerHTML=t.dataset.id+"<small>"+(t.classList.contains("on")?"v2":"v1")+"</small>";card.appendChild(tip);var cr=card.getBoundingClientRect(),r=t.getBoundingClientRect();var x=r.left-cr.left+r.width/2,tw=tip.offsetWidth/2;x=Math.max(tw+4,Math.min(cr.width-tw-4,x));tip.style.left=x+"px";tip.style.top=(r.top-cr.top-8)+"px"});document.addEventListener("click",function(e){if(!card.contains(e.target))clear()})})();</script>
        <p class="muted">JSON: <a href="/cohort-probe?format=json">/cohort-probe?format=json</a></p>""",
        cur='cohort', n=n, k=len(on), pct=round(100*len(on)/n,1), ids=allids, onset=onset)
    return jsonify(identities=n, enabled_count=len(on), sample=on[:5])

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', '8100')), threaded=True)
