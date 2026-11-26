# FlagPilot demo app: checkout service behind the checkout_v2 Flagsmith flag.
# Server-side SDK, LOCAL evaluation. Each request evaluates once; the exact result
# is stamped on the telemetry event. Never evaluate twice per request.
import os, time, uuid, json, sqlite3, threading
from flask import Flask, request, jsonify, render_template_string
import flagsmith

DB = os.environ.get('FLAGPILOT_DB', 'flagpilot.db')
REFRESH = int(os.environ.get('FS_REFRESH_SECONDS', '10'))
fs = flagsmith.Flagsmith(environment_key=os.environ['FS_SERVER_KEY'],
                         enable_local_evaluation=True,
                         environment_refresh_interval_seconds=REFRESH)

LANDING = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FlagPilot</title>
<style>
  body { font-family: -apple-system, system-ui, sans-serif; margin: 0; background: #0f172a; color: #e2e8f0; }
  main { max-width: 640px; margin: 0 auto; padding: 32px 20px 48px; }
  h1 { font-size: 28px; margin: 0 0 4px; }
  .tag { color: #94a3b8; margin: 0 0 24px; }
  h2 { font-size: 17px; margin: 28px 0 8px; }
  p, li { font-size: 15px; line-height: 1.55; }
  a.card { display: block; background: #1e293b; border: 1px solid #334155; border-radius: 10px;
           padding: 14px 16px; margin: 10px 0; color: #e2e8f0; text-decoration: none; }
  a.card b { color: #38bdf8; }
  a.card small { display: block; color: #94a3b8; margin-top: 3px; }
  code { background: #1e293b; padding: 1px 6px; border-radius: 5px; font-size: 13px; }
</style>
</head>
<body>
<main>
  <h1>FlagPilot</h1>
  <p class="tag">Safe feature-flag rollouts with a human in the loop. Toggle Wars hackathon demo.</p>
  <p>This is the live demo service: a checkout API whose behavior is controlled by the
     <code>checkout_v2</code> feature flag in Flagsmith. FlagPilot watches the rollout,
     analyzes telemetry, and stages percentage changes that a human approves before they ship.</p>
  <h2>Live routes</h2>
  <a class="card" href="/checkout"><b>/checkout</b><small>One checkout request, evaluated against the flag as this instance sees it right now.</small></a>
  <a class="card" href="/events"><b>/events</b><small>Telemetry events recorded by this service (add ?since= to filter).</small></a>
  <a class="card" href="/cohort-probe"><b>/cohort-probe</b><small>Which of the 300 test identities are currently in the rollout cohort.</small></a>
  <a class="card" href="/health"><b>/health</b><small>Liveness check.</small></a>
  <h2>Control plane</h2>
  <p>The FlagPilot control plane (approval page, journal, policy engine) deploys as a
     separate service. Approvals are single-use, expiring links a human opens on their phone:
     nothing changes the flag without one.</p>
  <p><small>Built with Flagsmith. AI assistance (Instinct) disclosed; all code explained by the author.</small></p>
</main>
</body>
</html>
"""


CHECKOUT_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FlagPilot checkout</title>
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
</style>
</head>
<body>
<main>
  <div class="topbar">
    <h1>Checkout</h1>
    <span class="flag {{ 'on' if enabled else 'off' }}">checkout_v2: {{ 'ON' if enabled else 'OFF' }}</span>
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
    <p class="muted">Users outside the rollout cohort see this version. FlagPilot moves identities
       between the two by changing the flag percentage in Flagsmith, with human approval.</p>
  </div>
  <form method="get" action="/checkout">
    <input name="identity" placeholder="Try identity, e.g. user_042" value="{{ identity if identity != 'anonymous' else '' }}">
    <button type="submit">Check</button>
  </form>
  <p class="muted"><a href="/">&larr; FlagPilot home</a> &middot; <a href="/checkout?identity={{ identity }}&format=json">JSON</a></p>
</main>
</body>
</html>
"""

app = Flask(__name__)
_fault_on = False
_lock = threading.Lock()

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
    return LANDING

@app.route('/health')
def health():
    return jsonify(ok=True)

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
    c = db()
    c.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)',
              (rid, time.time(), identity, 'checkout', int(enabled), timeout_ms,
               round(lat, 2), status, err, json.dumps(payload)))
    c.commit(); c.close()
    body = {'request_id': rid, 'identity': identity, 'checkout_v2': enabled}
    if err: body['error'] = err
    if request.args.get('format') == 'json':
        return jsonify(body), status
    return render_template_string(CHECKOUT_PAGE, identity=identity, enabled=enabled,
                                  timeout_ms=timeout_ms, error=err, status=status,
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
    for i in range(1, n + 1):
        ident = f'user_{i:03d}'
        try:
            flags = fs.get_identity_flags(ident)
            if flags.is_feature_enabled('checkout_v2'):
                on.append(ident)
        except Exception as e:
            return jsonify(error=str(e)), 500
    return jsonify(identities=n, enabled_count=len(on), sample=on[:5])

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', '8100')), threaded=True)
