# Supervisor + control-plane web: spawns the worker as a REAL separate process,
# restarts it after SIGKILL, serves the phone approval page and status JSON.
import os, time, json, signal, subprocess, sys, threading
from flask import Flask, request, jsonify, abort
import approvals as A
import journal as J
import mgmt_api as m
A_FLAG = os.environ.get('FLAGPILOT_FLAG', 'checkout_v2')

app = Flask(__name__)
_worker = None
_restarts = 0
_lock = threading.Lock()

def start_worker():
    global _worker
    with _lock:
        if _worker and _worker.poll() is None:
            return
        _worker = subprocess.Popen([sys.executable, 'worker.py'],
                                   stdout=open('worker.log', 'a'), stderr=subprocess.STDOUT)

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

PAGE = '''<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
<title>FlagPilot approval</title>
<body style="font-family:system-ui;margin:24px;max-width:520px">
<h2>FlagPilot approval</h2>
<div id=s>loading...</div>
<pre id=d style="background:#f4f4f4;padding:12px;white-space:pre-wrap"></pre>
<button id=b style="font-size:20px;padding:14px 28px;display:none" onclick="approve()">APPROVE</button>
<script>
const aid = location.pathname.split('/').pop();
async function tick(){
  const r = await fetch('/api/approval/'+aid); const a = await r.json();
  document.getElementById('d').textContent = JSON.stringify(a, null, 1);
  const s = document.getElementById('s'); const b = document.getElementById('b');
  if(a.refused){ s.textContent = 'REFUSED: '+a.refused; b.style.display='none'; }
  else if(a.consumed){ s.textContent = 'EXECUTED (single use consumed)'; b.style.display='none'; }
  else if(a.approved){ s.textContent = 'Approved, executor picking it up...'; b.style.display='none'; }
  else if(a.expired){ s.textContent = 'EXPIRED'; b.style.display='none'; }
  else { s.textContent = 'Awaiting your approval (expires in '+Math.round(a.ttl)+'s)'; b.style.display='block'; }
}
async function approve(){ await fetch('/api/approval/'+aid+'/approve', {method:'POST'}); tick(); }
tick(); setInterval(tick, 2000);
</script>'''


@app.route('/')
def home():
    return ('<meta name=viewport content="width=device-width,initial-scale=1">'
            '<title>FlagPilot control plane</title>'
            '<body style="font-family:system-ui;margin:24px;max-width:520px">'
            '<h2>FlagPilot control plane</h2>'
            '<p>Stages flag changes, issues single-use expiring approval links, '
            'and executes only after a human approves. The worker process is the only writer.</p>'
            '<ul><li><a href="/api/worker-status">/api/worker-status</a></li></ul>')

@app.route('/api/stage', methods=['POST'])
def stage():
    """Create an approval for an intended change. The caller must have read the
    live config and computed expected_config_hash; the worker re-verifies it
    before writing. Human approval is still required to execute."""
    d = request.get_json(force=True)
    need = ('incident_id', 'flag', 'environment', 'action', 'expected_config_hash')
    missing = [k for k in need if k not in d]
    if missing:
        return jsonify(error=f'missing: {missing}'), 400
    aid = A.create(d['incident_id'], d['flag'], d['environment'],
                   d['action'], d['expected_config_hash'],
                   ttl_seconds=int(d.get('ttl_seconds', 900)))
    J.append(d['incident_id'], 'staged', {'approval_id': aid, 'action': d['action']})
    root = request.url_root.replace('http://', 'https://', 1)
    return jsonify(approval_id=aid, url=f'{root}approve/{aid}')


DASH = '''<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>FlagPilot dashboard</title>
<style>
 body { font-family: -apple-system, system-ui, sans-serif; margin: 0; background: #0f172a; color: #e2e8f0; }
 .wrap { display: flex; flex-wrap: wrap; gap: 16px; padding: 20px; }
 .col { flex: 1 1 340px; min-width: 320px; }
 .card { background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; }
 h1 { font-size: 20px; margin: 16px 20px 0; }
 h2 { font-size: 15px; margin: 0 0 8px; color: #38bdf8; }
 .big { font-size: 34px; font-weight: 700; }
 pre { background: #0b1220; padding: 10px; border-radius: 8px; overflow-x: auto; font-size: 12px; max-height: 260px; overflow-y: auto; }
 input, button { font-size: 15px; padding: 10px 12px; border-radius: 8px; border: 1px solid #475569; }
 input { width: 70%; background: #0b1220; color: #e2e8f0; }
 button { background: #38bdf8; color: #0f172a; border: 0; font-weight: 600; cursor: pointer; }
 .tl { font-size: 13px; }
 .tl div { padding: 5px 0; border-bottom: 1px solid #334155; }
 .k { color: #38bdf8; font-weight: 600; }
 .mut { color: #94a3b8; }
 a { color: #38bdf8; }
</style></head><body>
<h1>FlagPilot control plane</h1>
<div class="wrap">
 <div class="col">
  <div class="card"><h2>Rollout</h2><div class="big" id="pct">-</div><div class="mut" id="flagmeta"></div></div>
  <div class="card"><h2>Worker</h2><div id="worker" class="tl">-</div></div>
  <div class="card"><h2>Ask the agent</h2>
   <input id="goal" placeholder="e.g. raise checkout_v2 to 20%"> <button onclick="plan()">Plan</button>
   <pre id="planout">plan appears here</pre>
   <button id="stagebtn" style="display:none" onclick="stagePlan()">Stage for approval</button>
   <div id="stageln" class="tl"></div>
  </div>
  <div class="card"><h2>Pending approvals</h2><div id="appr" class="tl">-</div></div>
 </div>
 <div class="col">
  <div class="card"><h2>Audit timeline</h2><div id="timeline" class="tl">loading...</div></div>
 </div>
</div>
<script>
let lastPlan = null;
async function j(u, opt){ const r = await fetch(u, opt); return r.json(); }
async function refresh(){
  try {
    const s = await j('/api/dashboard-state');
    document.getElementById('pct').textContent = s.current_pct + '%';
    document.getElementById('flagmeta').textContent = s.flag + ' / ' + s.environment + ' / hash ' + s.config_hash.slice(0,12);
    document.getElementById('worker').textContent = s.worker.alive ? ('alive, pid ' + s.worker.pid + ', restarts ' + s.worker.restarts) : 'DEAD';
    document.getElementById('appr').innerHTML = s.pending_approvals.length
      ? s.pending_approvals.map(a => '<div><a href="/approve/'+a.approval_id+'">'+a.approval_id.slice(0,8)+'</a> '+JSON.stringify(a.action)+' ttl '+Math.round(a.ttl)+'s</div>').join('')
      : '<span class="mut">none</span>';
    document.getElementById('timeline').innerHTML = s.journal.map(e =>
      '<div><span class="mut">'+new Date(e.ts*1000).toLocaleTimeString()+'</span> <span class="k">'+e.kind+'</span> '+e.incident_id+' <span class="mut">'+JSON.stringify(e.payload).slice(0,140)+'</span></div>'
    ).reverse().join('');
  } catch(e) { console.log(e); }
}
async function plan(){
  const goal = document.getElementById('goal').value;
  document.getElementById('planout').textContent = 'thinking...';
  lastPlan = await j('/api/plan', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({goal})});
  const p = Object.assign({}, lastPlan); delete p.evidence;
  document.getElementById('planout').textContent = JSON.stringify(p, null, 1);
  document.getElementById('stagebtn').style.display = lastPlan.proposed_action ? 'inline-block' : 'none';
}
async function stagePlan(){
  if(!lastPlan) return;
  const r = await j('/api/plan/stage', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({plan: lastPlan})});
  document.getElementById('stageln').innerHTML = r.staged ? ('staged: <a href="'+r.approval_url+'">'+r.approval_url+'</a>') : ('not staged: '+r.reason);
  refresh();
}
refresh(); setInterval(refresh, 5000);
</script></body></html>'''

@app.route('/dashboard')
def dashboard():
    return DASH

@app.route('/api/dashboard-state')
def dashboard_state():
    seg = m.segment()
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
                   worker=w, pending_approvals=pend, journal=J.read()[-80:])

@app.route('/api/plan', methods=['POST'])
def api_plan():
    import agent as AG
    goal = (request.get_json(force=True) or {}).get('goal', '')
    if not goal:
        return jsonify(error='goal required'), 400
    p = AG.plan(goal)
    return jsonify(p)

@app.route('/api/plan/stage', methods=['POST'])
def api_plan_stage():
    import agent as AG
    p = (request.get_json(force=True) or {}).get('plan')
    if not p:
        return jsonify(error='plan required'), 400
    return jsonify(AG.stage(p))

@app.route('/approve/<aid>')
def page(aid):
    return PAGE

@app.route('/api/approval/<aid>')
def status(aid):
    a = A.get(aid)
    if not a: abort(404)
    return jsonify(approval_id=aid, incident_id=a['incident_id'], flag=a['flag'],
                   environment=a['environment'], action=json.loads(a['action']),
                   action_hash=a['action_hash'][:16],
                   expected_config_hash=a['expected_config_hash'][:16],
                   approved=bool(a['approved']), consumed=bool(a['consumed']),
                   refused=a['refused'], expired=a['expires_at'] < time.time(),
                   ttl=max(0, a['expires_at'] - time.time()))

@app.route('/api/approval/<aid>/approve', methods=['POST'])
def do_approve(aid):
    ok = A.approve(aid)
    J.append(A.get(aid)['incident_id'], 'approved' if ok else 'approve_failed', {'approval_id': aid})
    return jsonify(ok=ok)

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
