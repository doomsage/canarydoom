# Supervisor + control-plane web: spawns the worker as a REAL separate process,
# restarts it after SIGKILL, serves the phone approval page and status JSON.
import os, time, json, signal, subprocess, sys, threading
from flask import Flask, request, jsonify, abort
import approvals as A
import journal as J
import mgmt_api as m
import experiments as X
A_FLAG = os.environ.get('FLAGPILOT_FLAG', 'checkout_v2')
# demo-scale bake time (code default for a real deployment is 1800s)
os.environ.setdefault('FLAGPILOT_MIN_BAKE_S', '20')

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 64 * 1024
_worker = None
_restarts = 0
_lock = threading.Lock()

def start_worker():
    global _worker
    with _lock:
        if _worker and _worker.poll() is None:
            return
        try:
            _worker = subprocess.Popen([sys.executable, 'worker.py'],
                                       stdout=open('worker.log', 'a'), stderr=subprocess.STDOUT)
        except Exception as e:
            J.append('supervisor', 'worker_spawn_error', {'error': str(e)})
            raise

def watchdog():
    global _restarts
    while True:
        time.sleep(2)
        with _lock:
            dead = _worker is not None and _worker.poll() is not None
        if dead:
            rc = _worker.returncode
            J.append('supervisor', 'worker_exit', {'returncode': rc, 'restarts': _restarts})
            start_worker()
            _restarts += 1
            J.append('supervisor', 'worker_restart', {'restarts': _restarts})

PAGE = '''<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>FlagPilot approval</title><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 32 32%27%3E%3Crect width=%2732%27 height=%2732%27 rx=%278%27 fill=%27%2338bdf8%27/%3E%3Ctext x=%2716%27 y=%2723%27 font-size=%2720%27 font-weight=%27bold%27 text-anchor=%27middle%27 fill=%27%230b1220%27 font-family=%27sans-serif%27%3EF%3C/text%3E%3C/svg%3E"><meta name="theme-color" content="#0b1220"><meta name="description" content="FlagPilot is an AI release agent for Flagsmith. It reads live telemetry, proposes a rollout change, and a human approves it on their phone."><meta property="og:title" content="FlagPilot, an AI release agent for Flagsmith"><meta property="og:description" content="Describe a goal, review the evidence-backed plan, approve on your phone. Built for Toggle Wars (AI agents track).">
<style>
 * { box-sizing: border-box; }
 body { font-family: -apple-system, system-ui, sans-serif; margin: 0; min-height: 100vh;
        background: radial-gradient(1200px 800px at 50% -10%, #1e293b 0%, #0b1220 55%);
        color: #e2e8f0; display: flex; align-items: center; justify-content: center; padding: 20px; }
 .card { width: 100%; max-width: 440px; background: rgba(30,41,59,.85); border: 1px solid #334155;
         border-radius: 20px; padding: 28px 24px; backdrop-filter: blur(8px);
         box-shadow: 0 24px 60px rgba(0,0,0,.5); }
 .brand { display: flex; align-items: center; gap: 10px; margin-bottom: 18px; }
 .logo { width: 34px; height: 34px; border-radius: 10px;
         background: linear-gradient(135deg, #38bdf8, #818cf8); display: flex; align-items: center;
         justify-content: center; font-weight: 800; color: #0b1220; font-size: 17px; }
 .brand b { font-size: 17px; letter-spacing: .2px; }
 .brand .sub { color: #64748b; font-size: 12px; margin-left: auto; }
 .status { text-align: center; font-size: 14px; font-weight: 600; padding: 10px; border-radius: 12px; margin-bottom: 18px; }
 .st-wait { background: rgba(251,191,36,.12); color: #fbbf24; animation: pulse 2s infinite; }
 .st-run { background: rgba(56,189,248,.12); color: #38bdf8; animation: pulse 1.2s infinite; }
 .st-done { background: rgba(52,211,153,.14); color: #34d399; }
 .st-bad { background: rgba(248,113,113,.14); color: #f87171; }
 @keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: .55; } }
 .action-label { color: #94a3b8; font-size: 12px; text-transform: uppercase; letter-spacing: 1.2px; margin-bottom: 6px; }
 .action { font-size: 24px; font-weight: 700; line-height: 1.3; margin-bottom: 20px; }
 .action .pct { background: linear-gradient(135deg, #38bdf8, #818cf8); -webkit-background-clip: text;
                background-clip: text; color: transparent; }
 .meta:empty { display:none; }
 .meta { background: #0b1220; border-radius: 12px; padding: 12px 14px; font-size: 13px; margin-bottom: 22px; }
 .meta .row { display: flex; justify-content: space-between; padding: 5px 0; }
 .meta .k { color: #64748b; }
 .meta .v { color: #cbd5e1; font-family: ui-monospace, monospace; font-size: 12px; }
 .safety { display: flex; gap: 8px; align-items: center; color: #34d399; font-size: 12px; margin-bottom: 22px; }
 button { width: 100%; font-size: 19px; font-weight: 800; padding: 18px; border: 0; border-radius: 14px;
          background: linear-gradient(135deg, #38bdf8, #818cf8); color: #0b1220; cursor: pointer;
          letter-spacing: .5px; box-shadow: 0 8px 24px rgba(56,189,248,.35); }
 button:active { transform: scale(.98); }
 button:disabled { background: #334155; color: #64748b; box-shadow: none; cursor: default; }
 .card { animation: cardin .7s cubic-bezier(.22,1,.36,1) both; }
 @keyframes cardin { from { opacity: 0; transform: translateY(22px) scale(.96); } to { opacity: 1; transform: none; } }
 .logo { box-shadow: 0 6px 22px rgba(56,189,248,.35); }
 button { transition: transform .15s cubic-bezier(.22,1,.36,1), box-shadow .2s, filter .2s; }
 button:hover:not(:disabled) { transform: translateY(-2px); box-shadow: 0 14px 34px rgba(56,189,248,.5); filter: brightness(1.07); }
 button:active:not(:disabled) { transform: translateY(1px) scale(.97); box-shadow: 0 3px 10px rgba(56,189,248,.3); }
 button.busy::before { content:''; display:inline-block; width:16px; height:16px; margin-right:10px; vertical-align:-3px; border:3px solid currentColor; border-right-color:transparent; border-radius:50%; animation: spin .7s linear infinite; }
 @keyframes spin { to { transform: rotate(360deg); } }
 .st-done { animation: pop .55s cubic-bezier(.34,1.56,.64,1); }
 @keyframes pop { 0% { transform: scale(.8); opacity:.4; } 100% { transform: scale(1); opacity:1; } }
 .action .pct { display:inline-block; filter: drop-shadow(0 4px 18px rgba(56,189,248,.4)); }
 .meta .row { transition: background .2s; } .meta .row:hover { background: rgba(56,189,248,.06); }
 @media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation: none !important; transition: none !important; } }
</style></head><body>
<div class="card">
 <div class="brand"><div class="logo">F</div><b>FlagPilot</b><span class="sub">human approval</span></div>
 <div class="status st-wait" id="s">loading...</div>
 <div class="action-label">Proposed change</div>
 <div class="action" id="act">-</div>
 <div class="meta" id="meta"></div>
 <div class="safety">&#10003; hash-bound &middot; single-use &middot; expires automatically</div>
 <button id="b" style="display:none" onclick="approve()">APPROVE</button>
</div>
<script>
const aid = location.pathname.split('/').pop();
let busy = false;
function esc(s){ const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }
function describe(a){
  try {
    const act = typeof a.action === 'string' ? JSON.parse(a.action) : a.action;
    if (act.kind === 'set_rollout_pct') return 'Set <b>' + esc(a.flag) + '</b> rollout to <span class="pct">' + esc(String(act.pct)) + '%</span>';
    return esc(act.kind) + ' on <b>' + esc(a.flag) + '</b>';
  } catch(e) { return 'Change flag <b>' + esc(a.flag) + '</b>'; }
}
async function tick(){
  if (busy) return;
  const s = document.getElementById('s'); const b = document.getElementById('b');
  let r;
  try { r = await fetch('/api/approval/'+aid); }
  catch(e) { if (!document.getElementById('act').dataset.ok) { s.className='status st-wait'; s.textContent='Connecting... the server may be waking up'; } return; }
  if (r.status >= 500) { return; }
  if (r.status === 404){
    document.getElementById('act').innerHTML = 'Unknown approval';
    document.getElementById('meta').innerHTML = '';
    s.className='status st-bad'; s.textContent='This link is invalid or has expired'; b.style.display='none';
    return;
  }
  let a; try { a = await r.json(); } catch(e) { return; }
  document.getElementById('act').dataset.ok = '1';
  document.getElementById('act').innerHTML = describe(a);
  document.getElementById('meta').innerHTML =
    '<div class="row"><span class="k">environment</span><span class="v">'+esc(a.environment)+'</span></div>'+
    '<div class="row"><span class="k">incident</span><span class="v">'+esc(a.incident_id)+'</span></div>'+
    '<div class="row"><span class="k">config hash</span><span class="v">'+esc(String(a.expected_config_hash))+'&hellip;</span></div>'+
    '<div class="row"><span class="k">expires in</span><span class="v">'+Math.max(0,Math.round(a.ttl))+'s</span></div>';
  if (a.refused){ s.className='status st-bad'; s.textContent='REFUSED: '+a.refused; b.style.display='none'; }
  else if (a.consumed && a.outcome === 'failed'){ s.className='status st-bad'; s.textContent='Approved, but the change did NOT apply. Nothing was changed or it needs review. See the dashboard timeline.'; b.style.display='none'; }
  else if (a.consumed && a.outcome === 'applying'){ s.className='status st-run'; s.textContent='Approved \u2014 applying the change...'; b.style.display='none'; }
  else if (a.consumed){ s.className='status st-done'; s.textContent='\u2713 EXECUTED \u2014 change is live in Flagsmith'; b.style.display='none'; }
  else if (a.approved){ s.className='status st-run'; s.textContent='Approved \u2014 executor is applying it...' + (a.ttl < 1 ? ' (taking longer than usual, check the dashboard timeline)' : ''); b.style.display='none'; }
  else if (a.expired){ s.className='status st-bad'; s.textContent='EXPIRED'; b.style.display='none'; }
  else { s.className='status st-wait'; s.textContent='Awaiting your approval'; b.style.display='block'; }
}
async function approve(){
  busy = true;
  const bb = document.getElementById('b'); bb.disabled = true; bb.classList.add('busy'); bb.textContent = 'Approving...';
  let failMsg = '';
  try {
    const r = await fetch('/api/approval/'+aid+'/approve', {method:'POST'});
    if (!r.ok) failMsg = r.status === 404 ? 'This approval is no longer valid.' : 'Could not approve (expired or already used).';
  } catch(e) { failMsg = 'Network error. Nothing was approved, tap APPROVE again.'; }
  busy = false; bb.classList.remove('busy'); bb.textContent = 'APPROVE'; bb.disabled = false;
  await tick();
  if (failMsg) { const st = document.getElementById('s'); if (document.getElementById('b').style.display !== 'none') { st.className='status st-bad'; st.textContent = failMsg; } }
}
tick(); setInterval(tick, 2000);
</script></body></html>'''


@app.route('/')
def home():
    return app.redirect('/dashboard')


def _validate_stage(d):
    """Reject malformed or non-actionable proposals at stage time, before any
    approval link exists. The worker re-validates at execution; this is the
    first of two gates."""
    inc = d['incident_id']
    if not isinstance(inc, str) or not (1 <= len(inc) <= 120):
        return jsonify(error='incident_id must be a string of 1..120 chars'), 400
    if d['flag'] != A_FLAG:
        return jsonify(error=f"unknown flag: {d['flag']}"), 400
    try:
        names = {e.get('name') for e in m.environments()}
    except Exception:
        names = None
    if names is not None and d['environment'] not in names:
        return jsonify(error=f"unknown environment: {d['environment']}"), 400
    act = d['action']
    if not isinstance(act, dict) or act.get('kind') != 'set_rollout_pct':
        return jsonify(error='action.kind must be set_rollout_pct'), 400
    pct = act.get('pct')
    if isinstance(pct, bool) or not isinstance(pct, int) or not (0 <= pct <= 100):
        return jsonify(error='action.pct must be an int in 0..100'), 400
    ttl = d.get('ttl_seconds', 900)
    if isinstance(ttl, bool) or not isinstance(ttl, int) or not (5 <= ttl <= 3600):
        return jsonify(error='ttl_seconds must be an int in 5..3600'), 400
    try:
        live = m.intent_hash(m.segment())
    except Exception as e:
        return jsonify(error=f'cannot read live config: {e}'), 503
    if d['expected_config_hash'] != live:
        # Flagsmith reads can lag a few seconds after a write; re-read once before refusing
        time.sleep(4)
        try: live = m.intent_hash(m.segment())
        except Exception: pass
    if d['expected_config_hash'] != live:
        return jsonify(error='CONFIG_HASH_MISMATCH: the flag changed (or Flagsmith is still settling) since the plan was made. Run the plan again in a few seconds.', live=live[:16]), 409
    import policy_engine as P
    try:
        P.validate_proposal(pct, time.time(), J.latest_result_ts() or 0,
                            _recent_unique_ids(), d['environment'])
    except P.Refusal as e:
        J.append(d['incident_id'], 'refused', {'reason': f'POLICY: {e}', 'action': d['action']})
        return jsonify(error=f'POLICY_REFUSED: {e}'), 403
    except Exception as e:
        return jsonify(error=f'policy check unavailable: {e}'), 503
    return None


def _recent_unique_ids(window_s=3600):
    # distinct identities in the demo app's recent telemetry; the policy engine's
    # minimum-sample rule reads this, so it is real evidence, not a constant
    import urllib.request as U
    app_base = os.environ.get('APP_BASE', 'https://flagpilot-2dtm.onrender.com')
    with U.urlopen(f'{app_base}/events?since={time.time() - window_s}', timeout=20) as r:
        ev = json.load(r).get('events', [])
    return len({e.get('identity') for e in ev})

def _stage_core(d, root):
    """Shared by /api/stage and the in-process planner path. Returns (obj, code)."""
    need = ('incident_id', 'flag', 'environment', 'action', 'expected_config_hash')
    missing = [k for k in need if k not in d]
    if missing:
        return {'error': f'missing: {missing}'}, 400
    err = _validate_stage(d)
    if err:
        resp = err[0] if isinstance(err, tuple) else err
        code = err[1] if isinstance(err, tuple) else resp.status_code
        return resp.get_json(), code
    ah = A.action_hash(d['action'])
    c = A._c()
    rows = c.execute('SELECT approval_id, action_hash, expected_config_hash FROM approvals WHERE approved=0 AND consumed=0 AND refused IS NULL AND expires_at>?', (time.time(),)).fetchall()
    c.close()
    for r_ in rows:
        if r_[1] == ah and r_[2] == d['expected_config_hash']:
            return {'approval_id': r_[0], 'url': f'{root}approve/{r_[0]}', 'duplicate': True}, 200
    if len(rows) >= 5:
        return {'error': 'too many pending approvals (max 5); approve or let them expire first'}, 429
    aid = A.create(d['incident_id'], d['flag'], d['environment'],
                   d['action'], d['expected_config_hash'],
                   ttl_seconds=int(d.get('ttl_seconds', 900)))
    J.append(d['incident_id'], 'staged', {'approval_id': aid, 'action': d['action']})
    return {'approval_id': aid, 'url': f'{root}approve/{aid}'}, 200

@app.route('/api/stage', methods=['POST'])
def stage():
    """Create an approval for an intended change. The caller must have read the
    live config and computed expected_config_hash; the worker re-verifies it
    before writing. Human approval is still required to execute."""
    d = request.get_json(force=True)
    root = request.url_root.replace('http://', 'https://', 1)
    obj, code = _stage_core(d, root)
    return jsonify(obj), code


DASH = '''<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>FlagPilot dashboard</title><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 32 32%27%3E%3Crect width=%2732%27 height=%2732%27 rx=%278%27 fill=%27%2338bdf8%27/%3E%3Ctext x=%2716%27 y=%2723%27 font-size=%2720%27 font-weight=%27bold%27 text-anchor=%27middle%27 fill=%27%230b1220%27 font-family=%27sans-serif%27%3EF%3C/text%3E%3C/svg%3E"><meta name="theme-color" content="#0b1220"><meta name="description" content="FlagPilot is an AI release agent for Flagsmith. It reads live telemetry, proposes a rollout change, and a human approves it on their phone."><meta property="og:title" content="FlagPilot, an AI release agent for Flagsmith"><meta property="og:description" content="Describe a goal, review the evidence-backed plan, approve on your phone. Built for Toggle Wars (AI agents track).">
<style>
 * { box-sizing: border-box; }
 body { font-family: -apple-system, system-ui, sans-serif; margin: 0;
        background: radial-gradient(1400px 900px at 50% -20%, #1e293b 0%, #0b1220 60%);
        color: #e2e8f0; min-height: 100vh; }
 header { display: flex; align-items: center; gap: 12px; padding: 18px 22px 8px; flex-wrap: wrap; }
 .logo { width: 38px; height: 38px; border-radius: 11px; background: linear-gradient(135deg,#38bdf8,#818cf8);
         display: flex; align-items: center; justify-content: center; font-weight: 800; color: #0b1220; font-size: 19px; }
 h1 { font-size: 20px; margin: 0; }
 .live { margin-left: auto; display: flex; align-items: center; gap: 7px; font-size: 12px; color: #34d399; font-weight: 700; }
 .dot { width: 9px; height: 9px; border-radius: 50%; background: #34d399; animation: pulse 2s infinite; }
 @keyframes pulse { 0%,100%{opacity:1;} 50%{opacity:.35;} }
 .steps { display: flex; gap: 8px; padding: 8px 22px 14px; flex-wrap: wrap; }
 .step { font-size: 12px; color: #94a3b8; background: rgba(30,41,59,.7); border: 1px solid #334155;
         padding: 6px 12px; border-radius: 999px; }
 .step b { color: #38bdf8; }
 .wrap { display: flex; gap: 16px; padding: 0 22px 26px; flex-wrap: wrap; align-items: flex-start; }
 .col { flex: 1 1 360px; min-width: 320px; }
 .card { background: rgba(30,41,59,.8); border: 1px solid #334155; border-radius: 16px;
         padding: 16px 18px; margin-bottom: 14px; }
 .card h2 { font-size: 12px; text-transform: uppercase; letter-spacing: 1.4px; color: #64748b; margin: 0 0 12px; }
 .pct-row { display: flex; align-items: baseline; gap: 12px; }
 .big { font-size: 64px; font-weight: 800; line-height: 1;
        background: linear-gradient(135deg,#38bdf8,#818cf8); -webkit-background-clip: text; background-clip: text; color: transparent; }
 .delta { font-size: 15px; font-weight: 700; opacity: 0; transition: opacity .4s; }
 .delta.show { opacity: 1; }
 .up { color: #34d399; } .down { color: #fbbf24; }
 .mut { color: #64748b; font-size: 12px; margin-top: 6px; font-family: ui-monospace, monospace; }
 .bar { height: 12px; background: #0b1220; border-radius: 999px; overflow: hidden; margin-top: 14px; }
 .bar > div { height: 100%; background: linear-gradient(90deg,#38bdf8,#818cf8); border-radius: 999px;
              transition: width 1.2s cubic-bezier(.22,1,.36,1); }
 .barlbl { display: flex; justify-content: space-between; font-size: 12px; color: #94a3b8; margin-top: 6px; }
 input { width: 100%; font-size: 15px; padding: 13px 14px; border-radius: 12px; border: 1px solid #475569;
         background: #0b1220; color: #e2e8f0; margin-bottom: 10px; }
 .btn { font-size: 15px; font-weight: 700; padding: 13px 22px; border: 0; border-radius: 12px;
        background: linear-gradient(135deg,#38bdf8,#818cf8); color: #0b1220; cursor: pointer; }
 .btn.ghost { background: transparent; border: 1px solid #475569; color: #cbd5e1; }
 .btn:active { transform: scale(.96); filter: brightness(.9); }
 .btn:disabled { opacity:.55; cursor:not-allowed; transform:none; filter:none; }
 .btn.loading { position:relative; }
 .btn.loading::before { content:''; display:inline-block; width:13px; height:13px; margin-right:9px; vertical-align:-2px;
   border:2px solid currentColor; border-right-color:transparent; border-radius:50%; animation: fpspin .7s linear infinite; }
 .btn.done { background:#14532d; color:#86efac; border:1px solid #22c55e; opacity:1; }
 @keyframes fpspin { to { transform: rotate(360deg); } }
 @media (max-width: 760px) { .col.agent { order: -1; } .col { min-width: 0; flex-basis: 100%; }
   #goal { font-size: 16px; } .big { font-size: 56px; } }
 .plist { list-style: none; margin: 0 0 8px; padding: 0; font-size: 14px; }
 .plist li { padding: 7px 0 7px 26px; position: relative; border-bottom: 1px solid rgba(51,65,85,.6); line-height: 1.45; }
 .plist li:last-child { border-bottom: 0; }
 .plist.fact li::before { content: "\2713"; position: absolute; left: 4px; color: #34d399; font-weight: 700; }
 .plist.assume li::before { content: "?"; position: absolute; left: 6px; color: #fbbf24; font-weight: 700; }
 .plist.risk li::before { content: "!"; position: absolute; left: 7px; color: #f87171; font-weight: 700; }
 .chip { display: inline-block; font-size: 15px; font-weight: 700; padding: 8px 16px; border-radius: 10px;
         background: rgba(56,189,248,.14); color: #38bdf8; border: 1px solid rgba(56,189,248,.35); margin: 4px 0 10px; }
 .reasoning { font-size: 14px; color: #cbd5e1; line-height: 1.55; background: #0b1220; border-radius: 10px; padding: 10px 12px; margin-bottom: 10px; }
 .lbl { font-size: 11px; text-transform: uppercase; letter-spacing: 1.2px; color: #64748b; margin: 10px 0 4px; }
 #stageln { font-size: 13px; margin-top: 10px; word-break: break-all; }
 a { color: #38bdf8; }
 .appr { background: rgba(251,191,36,.08); border: 1px solid rgba(251,191,36,.3); border-radius: 10px;
         padding: 10px 12px; font-size: 13px; margin-bottom: 8px; }
 .tl { font-size: 12.5px; max-height: 420px; overflow-y: auto; }
 .tl .e { padding: 7px 0; border-bottom: 1px solid rgba(51,65,85,.55); animation: slidein .5s ease; line-height: 1.45; }
 @keyframes slidein { from { opacity: 0; transform: translateY(-6px); } to { opacity: 1; transform: none; } }
 .tl .t { color: #64748b; font-family: ui-monospace, monospace; margin-right: 8px; }
 .k { font-weight: 700; }
 .k-staged { color: #fbbf24; } .k-approved { color: #38bdf8; } .k-intent { color: #818cf8; }
 .k-result { color: #34d399; } .k-refused, .k-conflict, .k-error { color: #f87171; }
 .k-snapshot, .k-reconcile { color: #94a3b8; }
 .tl .p { color: #94a3b8; font-family: ui-monospace, monospace; font-size: 11px; word-break: break-all; }
 .pill { font-size: 12px; font-weight: 700; padding: 4px 12px; border-radius: 999px; }
 .ok { background: rgba(52,211,153,.14); color: #34d399; }
 .bad { background: rgba(248,113,113,.14); color: #f87171; }
 body::before { content:''; position: fixed; inset: -20%; z-index: 0; pointer-events: none;
   background: radial-gradient(520px 380px at 18% 12%, rgba(56,189,248,.10), transparent 70%), radial-gradient(560px 420px at 85% 70%, rgba(129,140,248,.10), transparent 70%);
   animation: drift 22s ease-in-out infinite alternate; }
 @keyframes drift { from { transform: translate3d(0,0,0) scale(1); } to { transform: translate3d(-3%,2%,0) scale(1.08); } }
 header, .steps, .wrap { position: relative; z-index: 1; }
 .card { transition: border-color .25s, transform .25s cubic-bezier(.22,1,.36,1), box-shadow .25s; animation: rise .6s cubic-bezier(.22,1,.36,1) both; }
 .col:nth-child(2) .card { animation-delay: .08s; } .card:nth-child(2) { animation-delay: .1s; } .card:nth-child(3) { animation-delay: .2s; }
 .card:hover { border-color: #475569; transform: translateY(-2px); box-shadow: 0 14px 40px rgba(0,0,0,.35); }
 @keyframes rise { from { opacity: 0; transform: translateY(14px) scale(.985); } to { opacity: 1; transform: none; } }
 .step { transition: transform .2s, border-color .2s; } .step:hover { transform: translateY(-2px); border-color: #38bdf8; }
 .logo { box-shadow: 0 6px 22px rgba(56,189,248,.35); }
 .dot { box-shadow: 0 0 0 0 rgba(52,211,153,.6); animation: ring 2s infinite; }
 @keyframes ring { 0% { box-shadow: 0 0 0 0 rgba(52,211,153,.55); } 70%,100% { box-shadow: 0 0 0 9px rgba(52,211,153,0); } }
 .big { filter: drop-shadow(0 6px 28px rgba(56,189,248,.35)); font-variant-numeric: tabular-nums; letter-spacing: -2px; }
 .bar > div { position: relative; overflow: hidden; }
 .bar > div::after { content:''; position:absolute; inset:0; background: linear-gradient(100deg, transparent 20%, rgba(255,255,255,.35) 50%, transparent 80%); transform: translateX(-100%); animation: sweep 3.2s ease-in-out infinite; }
 @keyframes sweep { to { transform: translateX(100%); } }
 input { transition: border-color .2s, box-shadow .2s; } input:focus { outline: none; border-color: #38bdf8; box-shadow: 0 0 0 4px rgba(56,189,248,.18); }
 .btn { transition: transform .15s cubic-bezier(.22,1,.36,1), box-shadow .2s, filter .2s, opacity .2s; box-shadow: 0 6px 20px rgba(56,189,248,.22); }
 .btn:hover:not(:disabled) { transform: translateY(-2px); box-shadow: 0 10px 28px rgba(56,189,248,.38); filter: brightness(1.06); }
 .btn.ghost { box-shadow: none; } .btn.ghost:hover:not(:disabled) { border-color: #38bdf8; color: #fff; box-shadow: 0 8px 24px rgba(56,189,248,.15); }
 .btn:active:not(:disabled) { transform: translateY(1px) scale(.96); box-shadow: 0 2px 8px rgba(56,189,248,.2); }
 .btn.done { animation: pop .45s cubic-bezier(.34,1.56,.64,1); }
 @keyframes pop { 0% { transform: scale(.85); } 100% { transform: scale(1); } }
 .skel { display:inline-block; border-radius: 8px; background: linear-gradient(100deg, #1e293b 30%, #334155 50%, #1e293b 70%); background-size: 200% 100%; animation: shimmer 1.3s linear infinite; color: transparent !important; -webkit-text-fill-color: transparent; }
 @keyframes shimmer { to { background-position: -200% 0; } }
 .tl .e { animation: none; } .tl .e.new { animation: slidein .6s cubic-bezier(.22,1,.36,1), flash 2.4s ease-out; }
 @keyframes flash { 0% { background: rgba(56,189,248,.18); } 100% { background: transparent; } }
 .appr { animation: rise .5s cubic-bezier(.22,1,.36,1); }
 .plist li { animation: rise .45s cubic-bezier(.22,1,.36,1) both; } .plist li:nth-child(2) { animation-delay:.05s } .plist li:nth-child(3) { animation-delay:.1s } .plist li:nth-child(4) { animation-delay:.15s } .plist li:nth-child(5) { animation-delay:.2s }
 .chip { transition: transform .2s; } .chip:hover { transform: scale(1.04); }
 .tl::-webkit-scrollbar { width: 6px; } .tl::-webkit-scrollbar-thumb { background: #334155; border-radius: 6px; }
 .lnkbtn { display:inline-block; white-space:nowrap; text-decoration:none; font-weight:800; font-size:14px; padding:10px 16px; border-radius:11px; background:linear-gradient(135deg,#fbbf24,#f59e0b); color:#1c1304; box-shadow:0 6px 18px rgba(245,158,11,.25); transition: transform .15s cubic-bezier(.22,1,.36,1), box-shadow .2s; }
 .lnkbtn:hover { transform: translateY(-2px); box-shadow:0 10px 26px rgba(245,158,11,.4); } .lnkbtn:active { transform: translateY(1px) scale(.96); }
 .appr { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; }
 .staged { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; padding:12px 14px; border-radius:12px; background:rgba(52,211,153,.08); border:1px solid rgba(52,211,153,.3); }
 .staged .ok2 { color:#34d399; font-weight:700; font-size:14px; }
 @media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation: none !important; transition: none !important; } }
</style></head><body>
<header>
 <div class="logo">F</div><h1>FlagPilot</h1>
 <a href="https://flagpilot-2dtm.onrender.com/" style="margin-left:auto;color:#38bdf8;text-decoration:none;font-size:12px;font-weight:700;border:1px solid #1e3a5f;padding:6px 12px;border-radius:999px">Demo app &#8599;</a>
 <span class="live" style="margin-left:12px"><span class="dot"></span>LIVE</span>
</header>
<div id="conn" style="display:none;margin:6px 22px 0;padding:9px 14px;border-radius:12px;background:rgba(251,191,36,.1);border:1px solid rgba(251,191,36,.35);color:#fbbf24;font-size:13px">Reconnecting to the server. Free hosting can take up to a minute to wake up, this page will fill in on its own.</div>
<div class="steps">
 <span class="step"><b>1</b> describe the goal</span>
 <span class="step"><b>2</b> approve on your phone</span>
 <span class="step"><b>3</b> watch the flag move</span>
</div>
<div class="wrap">
 <div class="col">
  <div class="card">
   <h2>Rollout &middot; <span id="flag">checkout_v2</span></h2>
   <div class="pct-row"><span class="big skel" id="pct">00%</span><span class="delta" id="delta"></span></div>
   <div class="bar"><div id="barfill" style="width:0%"></div></div>
   <div class="barlbl"><span id="cohort">cohort: -</span><span id="hash">-</span></div>
   <div class="mut" id="meta"></div>
  </div>
  <div class="card">
   <h2>System</h2>
   <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
    <span class="pill ok" id="worker">worker -</span>
    <span class="mut" id="wmeta"></span>
   </div>
   <div class="lbl">Pending approvals</div>
   <div id="appr"><span class="mut">none</span></div>
  </div>
  <div class="card">
   <h2>A/B experiment &middot; <span id="exflag">checkout_layout</span></h2>
   <div id="exbody"><span class="mut">checking...</span></div>
   <div style="display:flex;gap:10px;margin-top:10px;flex-wrap:wrap">
    <input id="exhyp" placeholder="hypothesis, e.g. treatment layout cuts the error rate" style="flex:1;min-width:180px">
    <button class="btn ghost" onclick="provisionExp()" id="exbtn">Provision via API</button>
   </div>
  </div>
  <div class="card">
   <h2>Audit timeline</h2>
   <div class="tl" id="timeline"><div class="e"><span class="skel" style="width:90%;height:12px"></span><br><span class="skel" style="width:60%;height:10px;margin-top:6px"></span></div><div class="e"><span class="skel" style="width:80%;height:12px"></span><br><span class="skel" style="width:50%;height:10px;margin-top:6px"></span></div></div>
  </div>
 </div>
 <div class="col agent">
  <div class="card" id="agentcard" style="border-color:#38bdf8">
   <h2>Release agent</h2>
   <input id="goal" placeholder="e.g. raise checkout_v2 rollout to 20%" value="">
   <div style="display:flex;gap:10px;flex-wrap:wrap;margin:2px 0 4px">
   <button class="btn" onclick="plan()" id="planbtn">Analyze &amp; plan</button>
   <button class="btn ghost" onclick="rootCause()" id="rcbtn">Why are errors happening?</button>
   </div>
   <div id="rcout" style="display:none;margin-top:14px"></div>
   <div id="planout" style="display:none">
    <div class="lbl">Verified facts</div><ul class="plist fact" id="facts"></ul>
    <div class="lbl">Assumptions</div><ul class="plist assume" id="assumptions"></ul>
    <div class="lbl">Proposed action</div><div id="paction"></div>
    <div class="lbl">Reasoning</div><div class="reasoning" id="reasoning"></div>
    <div class="lbl" id="risklbl" style="display:none">Risks</div><ul class="plist risk" id="risks"></ul>
    <div style="margin-top:12px;display:flex;gap:10px;align-items:center;flex-wrap:wrap">
     <button class="btn" id="stagebtn" onclick="stagePlan()">Stage for approval</button>
     <span class="mut" id="llm"></span>
    </div>
    <div id="stageln"></div>
   </div>
  </div>
 </div>
</div>
<script>
let lastPlan = null, lastPct = null;
function esc(s){ const d = document.createElement('div'); d.textContent = String(s); return d.innerHTML; }
function tween(el, to, fmt){
  const from = parseFloat(el.dataset.v || '0'); el.dataset.v = String(to);
  if (from === to || window.matchMedia('(prefers-reduced-motion: reduce)').matches) { el.textContent = fmt(to); return; }
  const t0 = performance.now(), dur = 900;
  function step(now){
    const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3);
    el.textContent = fmt(Math.round(from + (to - from) * e));
    if (k < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}
const seen = new Set(); let firstLoad = true;
async function j(u, opt){
  opt = opt || {};
  let tm = null;
  if (!opt.signal) { const ctl = new AbortController(); opt.signal = ctl.signal; tm = setTimeout(() => ctl.abort(), 75000); }
  try { const r = await fetch(u, opt); return await r.json(); } finally { if (tm) clearTimeout(tm); }
}
const KIND_LABEL = {experiment_provisioned:'experiment provisioned', staged:'staged', approved:'approved', approve_failed:'approve failed', snapshot:'snapshot', intent:'intent', result:'applied', recovery:'recovery', refused:'refused', error:'error', conflict:'conflict', reconcile:'reconcile', worker_restart:'worker restart', worker_exit:'worker exit', worker_spawn_error:'worker error'};
function humanEv(e){
  const p = e.payload || {}, a = p.action || p.applied || {};
  const act = a.kind ? (a.kind === 'set_rollout_pct' ? 'rollout to ' + a.pct + '%' : a.kind) : '';
  switch (e.kind) {
    case 'staged': return 'Proposed ' + act + '. Waiting for a human to approve.';
    case 'approved': return 'A human approved the change.';
    case 'approve_failed': return 'Approval was not accepted (expired or already used).';
    case 'snapshot': return 'Saved the current Flagsmith config so it can be restored.';
    case 'intent': return 'Checked the config is unchanged, about to apply ' + act + '.';
    case 'result': return 'Applied ' + act + ' in Flagsmith and read it back to confirm.';
    case 'recovery': {
      const v = {RECOVERED:'Recovered', NOT_RECOVERED:'Not recovered', RECOVERY_UNKNOWN:'Not enough traffic to judge yet'}[p.verdict] || String(p.verdict || 'checked');
      const n = (p.v2_requests !== undefined) ? ' (' + p.v2_requests + ' v2 requests, ' + (p.v2_errors || 0) + ' errors)' : (p.fresh_events !== undefined ? ' (' + p.fresh_events + ' fresh events)' : '');
      return v + n + '.';
    }
    case 'refused': return 'Refused: ' + String(p.reason || 'policy').replace(/_/g, ' ').toLowerCase() + '.';
    case 'experiment_provisioned': return 'Provisioned a Flagsmith experiment by API: ' + (p.name || '') + ' (' + (p.status || '') + ').';
    case 'error': return 'Error: ' + String(p.note || p.reason || 'unknown').slice(0, 120);
    case 'worker_restart': return 'The executor restarted (' + (p.restarts || 0) + ' so far).';
    default: return Object.keys(p).length ? JSON.stringify(p).slice(0, 120) : '';
  }
}
function fmtTime(ts){ return new Date(ts*1000).toLocaleTimeString(); }
function connFail(bad, stale){ const c = document.getElementById('conn'); if (!c) return; c.style.display = (bad || stale) ? 'block' : 'none'; if (stale && !bad) c.textContent = 'Flagsmith is slow to respond, showing the last known values.'; else c.textContent = 'Reconnecting to the server. Free hosting can take up to a minute to wake up, this page will fill in on its own.'; }
async function refresh(){
  try {
    const s = await j('/api/dashboard-state');
    if (s.error) { connFail(true); return; }
    connFail(false, s.stale);
    const pct = s.current_pct;
    const pe = document.getElementById('pct'); pe.classList.remove('skel'); tween(pe, pct, v => v + '%');
    document.getElementById('barfill').style.width = pct + '%';
    if (s.cohort && s.cohort.enabled_count !== undefined) { const ce = document.getElementById('cohort'); ce.dataset.n = s.cohort.identities; tween(ce, s.cohort.enabled_count, v => 'cohort: ' + v + ' / ' + ce.dataset.n + ' identities'); }
    document.getElementById('hash').textContent = 'hash ' + s.config_hash.slice(0,10);
    document.getElementById('meta').textContent = s.flag + ' / ' + s.environment;
    const d = document.getElementById('delta');
    if (lastPct !== null && pct !== lastPct){
      d.textContent = (pct > lastPct ? '\u25B2 +' : '\u25BC ') + (pct - lastPct) + '%';
      d.className = 'delta show ' + (pct > lastPct ? 'up' : 'down');
      setTimeout(() => d.classList.remove('show'), 6000);
    }
    lastPct = pct;
    const w = document.getElementById('worker');
    w.textContent = s.worker.alive ? 'worker alive' : 'worker DEAD';
    w.className = 'pill ' + (s.worker.alive ? 'ok' : 'bad');
    document.getElementById('wmeta').textContent = s.worker.alive ? ('pid ' + s.worker.pid + ' \u00B7 restarts ' + s.worker.restarts) : '';
    document.getElementById('appr').innerHTML = s.pending_approvals.length
      ? s.pending_approvals.map(a => '<div class="appr"><div><b>' + esc(a.action.kind) + ' \u2192 ' + esc(String(a.action.pct)) + '%</b><div class="mut" style="margin:2px 0 0">expires in ' + Math.round(a.ttl) + 's</div></div><a class="lnkbtn" target="_blank" rel="noopener" href="/approve/' + encodeURIComponent(a.approval_id) + '">Review &amp; approve \u2192</a></div>').join('')
      : '<span class="mut">none</span>';
    document.getElementById('timeline').innerHTML = !s.journal.length ? '<div class="mut">No events yet. Run the agent above and every step (staged, approved, snapshot, applied, recovery) is recorded here.</div>' : s.journal.slice().reverse().map(e => { const key = e.incident_id + '|' + e.seq + '|' + e.kind; const fresh = !firstLoad && !seen.has(key); seen.add(key); return '<div class="e' + (fresh ? ' new' : '') + '"><span class="t">' + fmtTime(e.ts) + '</span><span class="k k-' + String(e.kind).replace(/[^a-z0-9_-]/gi, '') + '">' + esc(KIND_LABEL[e.kind] || e.kind) + '</span> ' + esc(e.incident_id) +
      '<div class="p" title="' + esc(JSON.stringify(e.payload)).slice(0, 600) + '">' + esc(humanEv(e)) + '</div></div>'; }).join('');
    firstLoad = false;
  } catch(e) { connFail(true); }
  refreshExp(false);
}
let expLastFetch = 0;
async function refreshExp(force){
  const now = Date.now();
  if (!force && now - expLastFetch < 15000) return;
  expLastFetch = now;
  const b = document.getElementById('exbody');
  if (!b) return;
  try {
    const x = await j('/api/experiment-status');
    if (!x || x.error) { b.innerHTML = '<span class="mut">experiment status unavailable right now</span>'; return; }
    document.getElementById('exflag').textContent = x.flag || 'checkout_layout';
    if (!x.experiment) { b.innerHTML = '<span class="mut">No experiment yet. Type a hypothesis and provision one: metric, rollout and start are all created through the Flagsmith Management API.</span>'; return; }
    const e = x.experiment;
    let html = '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><span class="pill ' + (e.status === 'running' ? 'ok' : '') + '" style="' + (e.status === 'running' ? '' : 'background:rgba(148,163,184,.14);color:#94a3b8') + '">' + esc(e.status) + '</span><b>' + esc(e.name) + '</b></div>';
    if (e.hypothesis) html += '<div class="mut" style="margin-top:6px">' + esc(e.hypothesis) + '</div>';
    if (x.results) html += '<details style="margin-top:8px"><summary class="mut" style="cursor:pointer">results</summary><pre class="mut" style="white-space:pre-wrap;font-size:11px">' + esc(JSON.stringify(x.results, null, 1).slice(0, 800)) + '</pre></details>';
    else html += '<div class="mut" style="margin-top:6px">Collecting data. Exposures and error events land as the demo app serves traffic.</div>';
    b.innerHTML = html;
  } catch(e){}
}
async function provisionExp(){
  const h = document.getElementById('exhyp');
  const btn = document.getElementById('exbtn');
  if (!h.value.trim()) { h.focus(); return; }
  btn.disabled = true; btn.textContent = 'Provisioning...';
  try {
    const r = await j('/api/provision-experiment', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({hypothesis: h.value.trim()})});
    if (r && r.error) alert(r.detail || r.error);
  } catch(e){}
  btn.disabled = false; btn.textContent = 'Provision via API';
  refreshExp(true);
}
let busyN = 0, runId = 0;
const LABELS = {planbtn:'Analyze & plan', rcbtn:'Why are errors happening?', stagebtn:'Stage for approval'};
function lockAll(on, activeId, text){
  document.querySelectorAll('#agentcard button').forEach(x => {
    x.disabled = on;
    x.classList.toggle('loading', on && x.id === activeId);
    if (x.id === activeId && on) { x.dataset.old = x.textContent; x.textContent = text; }
  });
  document.getElementById('goal').disabled = on;
}
function unlock(activeId){
  const x = document.getElementById(activeId);
  if (x && x.dataset.old) { x.textContent = x.dataset.old; delete x.dataset.old; }
  lockAll(false, null);
  const sb = document.getElementById('stagebtn');
  if (sb.classList.contains('done')) sb.disabled = true;
}
function clearPlan(){
  lastPlan = null;
  document.getElementById('planout').style.display = 'none';
  document.getElementById('stagebtn').style.display = 'none';
  document.getElementById('stagebtn').classList.remove('done');
  document.getElementById('stagebtn').textContent = LABELS.stagebtn;
  ['facts','assumptions','risks','paction','stageln','llm'].forEach(i => document.getElementById(i).innerHTML = '');
  document.getElementById('reasoning').textContent = '';
  document.getElementById('risklbl').style.display = 'none';
}
async function plan(){
  const goal = document.getElementById('goal').value.trim();
  if (!goal || document.getElementById('planbtn').disabled) return;
  const me = ++runId;
  clearPlan();
  document.getElementById('rcout').style.display = 'none';
  lockAll(true, 'planbtn', 'Analyzing\u2026');
  document.getElementById('planout').style.display = 'block';
  document.getElementById('facts').innerHTML = '<li>gathering live evidence from Flagsmith + the demo app\u2026</li>';
  let p = null;
  try { p = await j('/api/plan', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({goal})}); }
  catch(e) { p = null; }
  if (me !== runId) return;
  unlock('planbtn');
  if (!p || p.error) {
    document.getElementById('facts').innerHTML = '<li>' + esc((p && p.error) || 'could not reach the agent, try again') + '</li>';
    return;
  }
  lastPlan = p;
  document.getElementById('facts').innerHTML = (p.facts||[]).map(f => '<li>' + esc(f) + '</li>').join('') || '<li>none</li>';
  document.getElementById('assumptions').innerHTML = (p.assumptions||[]).map(f => '<li>' + esc(f) + '</li>').join('') || '<li>none</li>';
  const rk = (p.risks||[]);
  document.getElementById('risklbl').style.display = rk.length ? 'block' : 'none';
  document.getElementById('risks').innerHTML = rk.map(f => '<li>' + esc(f) + '</li>').join('');
  document.getElementById('paction').innerHTML = p.proposed_action
    ? '<span class="chip">' + esc(p.proposed_action.kind) + ' \u2192 ' + esc(p.proposed_action.pct) + '%</span>' : '<span class="mut">no action proposed</span>';
  document.getElementById('reasoning').textContent = p.reasoning || '';
  document.getElementById('llm').textContent = 'model: ' + (p.llm || '?');
  document.getElementById('stagebtn').style.display = p.proposed_action ? 'inline-block' : 'none';
}
async function rootCause(){
  const o = document.getElementById('rcout');
  if (document.getElementById('rcbtn').disabled) return;
  const me = ++runId;
  clearPlan(); o.style.display = 'none'; o.innerHTML = '';
  lockAll(true, 'rcbtn', 'Investigating\u2026');
  let r = null;
  try { r = await j('/api/root-cause', {method:'POST'}); } catch(e) { r = {error:'could not reach the agent, try again'}; }
  if (me !== runId) return;
  unlock('rcbtn');
  if (r.error) { o.innerHTML = '<div class="mut">' + esc(r.error) + '</div>'; }
  else {
    const ev = (r.error_evidence||[]).map(x => '<li>' + esc(x) + '</li>').join('') || '<li>none</li>';
    const sa = r.suggested_action ? '<span class="chip">' + esc(r.suggested_action.kind) + ' \u2192 ' + esc(r.suggested_action.pct) + '%</span>' : '<span class="mut">no action suggested</span>';
    o.innerHTML = '<div class="lbl">Root cause</div><div class="reasoning">' + esc(r.summary||'') + '</div>' +
      '<div class="lbl">Linked config</div><div class="reasoning">' + esc(JSON.stringify(r.linked_config)) + '</div>' +
      '<div class="lbl">Error evidence</div><ul class="plist fact">' + ev + '</ul>' +
      '<div class="lbl">Suggested action</div>' + sa + ' <span class="mut">model: ' + esc(r.llm||'?') + '</span>' +
      (r.suggested_action ? '<div style="margin-top:10px"><button class="btn" id="usebtn" onclick="useSuggestion()">Plan this rollback</button></div>' : '');
    window.lastRC = r;
  }
  o.style.display = 'block';
}
function useSuggestion(){
  const a = window.lastRC && window.lastRC.suggested_action; if (!a) return;
  document.getElementById('goal').value = 'set checkout_v2 rollout to ' + a.pct + '%';
  plan();
}
async function stagePlan(){
  const sb = document.getElementById('stagebtn');
  if (!lastPlan || sb.disabled) return;
  const me = ++runId, snap = lastPlan;
  lockAll(true, 'stagebtn', 'Staging\u2026');
  let r = null, uncertain = false;
  try {
    const ctl = new AbortController(); const tm = setTimeout(() => ctl.abort(), 60000);
    r = await j('/api/plan/stage', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({plan: snap}), signal: ctl.signal});
    clearTimeout(tm);
  } catch(e) { uncertain = true; }
  if (me !== runId) return;
  if (uncertain || (r && !r.staged && /timed out|stage failed/i.test(r.reason || ''))) {
    // The request may have succeeded server-side. Reconcile against live pending approvals before declaring failure.
    const want = snap.proposed_action || {};
    let found = null;
    for (let k = 0; k < 3 && !found; k++) {
      try {
        const st = await j('/api/dashboard-state');
        found = (st.pending_approvals || []).find(a => a.action && a.action.kind === want.kind && a.action.pct === want.pct) || null;
      } catch(e) {}
      if (!found) await new Promise(res => setTimeout(res, 1500));
    }
    if (found) { r = {staged:true, approval_url: location.origin + '/approve/' + encodeURIComponent(found.approval_id)}; }
    else if (uncertain) { r = {staged:false, reason:'the request timed out and no approval showed up. Nothing was created. Try again.'}; }
  }
  if (me !== runId) return;
  if (r.staged) {
    lastPlan = null;
    sb.classList.add('done');
    sb.dataset.old = '\u2713 Staged'; 
    unlock('stagebtn');
    sb.classList.add('done'); sb.disabled = true;
    document.getElementById('stageln').innerHTML = '<div class="staged"><span class="ok2">\u2713 Staged. Waiting for your approval.</span><a class="lnkbtn" target="_blank" rel="noopener" href="' + esc(r.approval_url) + '">Open approval page \u2192</a></div>';
  } else {
    unlock('stagebtn');
    document.getElementById('stageln').innerHTML = (/POLICY/.test(r.reason || '') ? 'Blocked by the safety policy, nothing was created: ' + esc(String(r.reason).replace(/^refused by control plane: POLICY: ?/, '')) : 'Not staged, nothing was created: ' + esc(r.reason || 'refused'));
  }
  refresh();
}
refresh(); setInterval(refresh, 3000);
</script></body></html>'''

ERR_PAGE = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>FlagPilot</title>
<style>body{font-family:-apple-system,system-ui,sans-serif;background:#0b1220;color:#e2e8f0;margin:0;min-height:100vh;display:grid;place-items:center;text-align:center;padding:24px}
.l{width:48px;height:48px;border-radius:14px;background:linear-gradient(135deg,#38bdf8,#818cf8);color:#0b1220;font-weight:900;display:grid;place-items:center;margin:0 auto 18px;font-size:22px}
h1{margin:0 0 8px;font-size:24px}p{color:#94a3b8;margin:0 0 22px}a{display:inline-block;padding:12px 22px;border-radius:12px;background:linear-gradient(135deg,#38bdf8,#818cf8);color:#0b1220;font-weight:800;text-decoration:none}</style></head>
<body><div><div class="l">F</div><h1>@@T@@</h1><p>@@M@@</p><a href="/dashboard">Open the dashboard</a></div></body></html>'''

@app.errorhandler(404)
def _nf(e):
    if 'text/html' in request.headers.get('Accept', ''):
        return ERR_PAGE.replace('@@T@@', 'Page not found').replace('@@M@@', 'That page does not exist on the control plane.'), 404
    return jsonify(error='not found'), 404

@app.errorhandler(413)
def _big(e):
    return jsonify(error='payload too large (max 64KB)'), 413

@app.route('/dashboard')
def dashboard():
    return DASH

_seg_cache = {'ts': 0, 'seg': None}
_seg_lock = threading.Lock()
def _segment_cached(max_age=2.0):
    """Shared short cache so N open dashboards do not each hit Flagsmith every 3s;
    on a Flagsmith failure return the last good value and mark it stale."""
    now = time.time()
    if _seg_cache['seg'] is not None and now - _seg_cache['ts'] < max_age:
        return _seg_cache['seg'], False
    with _seg_lock:
        now = time.time()
        if _seg_cache['seg'] is not None and now - _seg_cache['ts'] < max_age:
            return _seg_cache['seg'], False
        try:
            _seg_cache['seg'] = m.segment(); _seg_cache['ts'] = time.time()
            return _seg_cache['seg'], False
        except Exception:
            if _seg_cache['seg'] is not None:
                return _seg_cache['seg'], True
            raise

@app.route('/api/dashboard-state')
def dashboard_state():
    try:
        seg, stale = _segment_cached()
    except Exception as e:
        return jsonify(error='flagsmith unreachable', detail=str(e)[:120]), 503
    pend = []
    c = A._c()
    rows = c.execute('SELECT approval_id, action, expires_at FROM approvals WHERE approved=0 AND consumed=0 AND refused IS NULL AND expires_at>?', (time.time(),)).fetchall()
    c.close()
    for r in rows:
        pend.append({'approval_id': r[0], 'action': json.loads(r[1]), 'ttl': r[2] - time.time()})
    with _lock:
        w = {'alive': bool(_worker and _worker.poll() is None),
             'pid': _worker.pid if _worker else None, 'restarts': _restarts}
    return jsonify(flag=A_FLAG, environment='Development',
                   current_pct=m.current_pct(seg), config_hash=m.intent_hash(seg),
                   worker=w, pending_approvals=pend, journal=J.read()[-80:],
                   cohort=_cohort_cached(), stale=stale)

_cohort_cache = {'ts': 0, 'data': None}
def _cohort_cached():
    import urllib.request
    now = time.time()
    if now - _cohort_cache['ts'] < 8 and _cohort_cache['data'] is not None:
        return _cohort_cache['data']
    try:
        app_base = os.environ.get('APP_BASE', 'https://flagpilot-2dtm.onrender.com')
        with urllib.request.urlopen(f'{app_base}/cohort-probe', timeout=20) as r:
            _cohort_cache['data'] = json.load(r)
            _cohort_cache['ts'] = now
    except Exception:
        pass
    return _cohort_cache['data']

@app.route('/api/plan', methods=['POST'])
def api_plan():
    import agent as AG
    goal = (request.get_json(force=True) or {}).get('goal', '')
    if not isinstance(goal, str) or not goal.strip():
        return jsonify(error='goal required'), 400
    if len(goal) > 2000:
        return jsonify(error='goal too long (max 2000 chars)'), 400
    p = AG.plan(goal)
    try:
        import policy_engine as P
        n = _recent_unique_ids()
        need = P._rules()['normal']['min_unique_identities']
        if isinstance(p, dict) and p.get('proposed_action'):
            p.setdefault('facts', []).append(f'policy preflight: {n} unique identities with fresh telemetry in the last hour (policy needs {need})')
            if n < need:
                p.setdefault('risks', []).append(f'staging will be REFUSED right now: only {n} identities of fresh traffic, policy needs {need}. Generate traffic first, then stage.')
    except Exception:
        pass
    return jsonify(p)

@app.route('/api/root-cause', methods=['POST'])
def api_root_cause():
    import agent as AG
    try:
        return jsonify(AG.root_cause())
    except Exception as e:
        return jsonify(error=f'root-cause analysis unavailable: {str(e)[:120]}'), 502

@app.route('/api/plan/stage', methods=['POST'])
def api_plan_stage():
    import agent as AG
    p = (request.get_json(force=True) or {}).get('plan')
    if not p:
        return jsonify(error='plan required'), 400
    root = request.url_root.replace('http://', 'https://', 1)
    return jsonify(AG.stage(p, local=lambda d: _stage_core(d, root)))

@app.route('/approve/<aid>')
def page(aid):
    return PAGE

def _outcome(a):
    """What actually happened after approval, from the journal (not just the consumed flag)."""
    if not a['consumed']:
        return None
    try:
        evs = [e for e in J.read(a['incident_id']) if e['ts'] >= (a['approved_at'] or 0)]
    except Exception:
        return None
    for e in reversed(evs):
        if e['kind'] == 'result': return 'applied'
        if e['kind'] in ('error', 'conflict'): return 'failed'
    return 'applying'

@app.route('/api/approval/<aid>')
def status(aid):
    a = A.get(aid)
    if not a:
        return jsonify(error='unknown_approval'), 404
    return jsonify(approval_id=aid, incident_id=a['incident_id'], flag=a['flag'],
                   environment=a['environment'], action=json.loads(a['action']),
                   action_hash=a['action_hash'][:16],
                   expected_config_hash=a['expected_config_hash'][:16],
                   approved=bool(a['approved']), consumed=bool(a['consumed']),
                   refused=a['refused'], expired=a['expires_at'] < time.time(),
                   ttl=max(0, a['expires_at'] - time.time()), outcome=_outcome(a))

@app.route('/api/approval/<aid>/approve', methods=['POST'])
def do_approve(aid):
    a = A.get(aid)
    if not a:
        return jsonify(ok=False, error='unknown_approval'), 404
    ok = A.approve(aid)
    J.append(a['incident_id'], 'approved' if ok else 'approve_failed', {'approval_id': aid})
    if not ok:
        return jsonify(ok=False, error='not_approvable: expired, refused or already used'), 409
    return jsonify(ok=True)

_exp_cache = {'ts': 0, 'data': None}
@app.route('/api/experiment-status')
def experiment_status():
    """Current experiment on the multivariate flag + its results. Cached 15s so
    open dashboards do not hammer the Management API."""
    now = time.time()
    if _exp_cache['data'] is not None and now - _exp_cache['ts'] < 15:
        return jsonify(_exp_cache['data'])
    try:
        ex = X.current()
        data = {'flag': X.EXP_FLAG, 'experiment': None, 'results': None}
        if ex:
            data['experiment'] = {k: ex.get(k) for k in
                                  ('id', 'name', 'hypothesis', 'status', 'started_at', 'ended_at')}
            try:
                data['results'] = X.results(ex['id'])
            except Exception:
                data['results'] = None
        _exp_cache['ts'], _exp_cache['data'] = time.time(), data
        return jsonify(data)
    except Exception as e:
        return jsonify(error='experiment status unavailable', detail=str(e)[:120]), 503

@app.route('/api/provision-experiment', methods=['POST'])
def provision_experiment():
    d = request.get_json(force=True, silent=True) or {}
    hypothesis = (d.get('hypothesis') or '').strip()[:400]
    if not hypothesis:
        return jsonify(error='hypothesis is required'), 400
    try:
        out = X.provision(hypothesis)
    except Exception as e:
        J.append('experiments', 'error', {'note': f'experiment provisioning failed: {e}'})
        return jsonify(error='provisioning failed', detail=str(e)[:200]), 502
    ex = out['experiment']
    J.append('experiments', 'experiment_provisioned',
             {'id': ex.get('id'), 'name': ex.get('name'), 'status': ex.get('status'),
              'flag': X.EXP_FLAG, 'hypothesis': hypothesis, 'created': out['created']})
    _exp_cache['ts'] = 0
    return jsonify({'id': ex.get('id'), 'name': ex.get('name'), 'status': ex.get('status'),
                    'created': out['created']})

@app.route('/api/kill-worker', methods=['POST'])
def kill_worker():
    with _lock:
        if _worker and _worker.poll() is None:
            _worker.send_signal(signal.SIGKILL)
            return jsonify(killed=True)
    return jsonify(killed=False)

@app.route('/api/worker-status')
def ws():
    with _lock:
        alive = bool(_worker and _worker.poll() is None)
        pid = _worker.pid if _worker else None
    return jsonify(alive=alive, pid=pid, restarts=_restarts)

@app.route('/api/journal/<incident_id>')
def jrnl(incident_id):
    return jsonify(entries=J.read(incident_id))

if __name__ == '__main__':
    start_worker()
    threading.Thread(target=watchdog, daemon=True).start()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', '8200')), threaded=True)
