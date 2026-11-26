# FlagPilot demo app: checkout service behind the checkout_v2 Flagsmith flag.
# Server-side SDK, LOCAL evaluation. Each request evaluates once; the exact result
# is stamped on the telemetry event. Never evaluate twice per request.
import os, time, uuid, json, sqlite3, threading
from flask import Flask, request, jsonify
import flagsmith

DB = os.environ.get('FLAGPILOT_DB', 'flagpilot.db')
REFRESH = int(os.environ.get('FS_REFRESH_SECONDS', '60'))
fs = flagsmith.Flagsmith(environment_key=os.environ['FS_SERVER_KEY'],
                         enable_local_evaluation=True,
                         environment_refresh_interval_seconds=REFRESH)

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

@app.route('/health')
def health():
    return jsonify(ok=True)

@app.route('/fault/<state>')
def fault(state):
    global _fault_on
    with _lock:
        _fault_on = (state == 'on')
    return jsonify(fault_on=_fault_on)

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
    return jsonify(body), status


@app.route('/events')
def events():
    since = float(request.args.get('since', '0'))
    c = db()
    rows = c.execute('SELECT request_id,ts,identity,endpoint,flag_enabled,timeout_ms,latency_ms,status,error FROM events WHERE ts>? ORDER BY ts LIMIT 5000', (since,)).fetchall()
    c.close()
    cols = ['request_id','ts','identity','endpoint','flag_enabled','timeout_ms','latency_ms','status','error']
    return jsonify(events=[dict(zip(cols, r)) for r in rows])


@app.route('/cohort-probe')
def cohort_probe():
    # What does THIS instance currently see? Evaluate the synthetic identity set.
    n = int(request.args.get('n', '300'))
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
