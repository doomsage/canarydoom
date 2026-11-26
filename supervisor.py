# Supervisor + control-plane web: spawns the worker as a REAL separate process,
# restarts it after SIGKILL, serves the phone approval page and status JSON.
import os, time, json, signal, subprocess, sys, threading
from flask import Flask, request, jsonify, abort
import approvals as A
import journal as J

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
