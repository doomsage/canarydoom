# Execution controller: the ONLY writer. Re-read, hash-compare, consume
# atomically, journal intent, write, read back, journal result.
# On startup: reconcile any interrupted incident BEFORE doing new work.
import os, sys, time, json, signal, threading
import mgmt_api as m
import approvals as A
import journal as J
import recovery_verifier as RV

VERIFY_RECOVERY = os.environ.get('VERIFY_RECOVERY', '1') == '1'
RECOVERY_WAIT_S = int(os.environ.get('RECOVERY_WAIT_S', '150'))

def _verify_recovery_async(incident_id, change_ts):
    if not VERIFY_RECOVERY:
        return
    def run():
        try:
            v = RV.verify(change_ts, max_wait_s=RECOVERY_WAIT_S)
            log(incident_id, 'recovery', **v)
        except Exception as e:
            log(incident_id, 'recovery', verdict='RECOVERY_UNKNOWN', reason=f'verifier error: {e}')
    threading.Thread(target=run, daemon=True).start()

POLL = float(os.environ.get('WORKER_POLL_SECONDS', '2'))
SLOW = int(os.environ.get('WORKER_SLOW_MS', '0'))  # test hook: widen crash windows

def log(incident, kind, **payload):
    J.append(incident, kind, payload)
    print(f'[worker] {incident} {kind} {json.dumps(payload, default=str)[:200]}', flush=True)

def reconcile_incident(incident_id):
    entries = J.read(incident_id)
    intent = next((e for e in reversed(entries) if e['kind'] == 'intent'), None)
    if not intent:
        return
    p = intent['payload']
    try:
        seg = m.segment()
        remote_hash = m.intent_hash(seg)
    except Exception as e:
        log(incident_id, 'reconcile', verdict='UNKNOWN', reason=f'cannot read remote: {e}')
        return
    if remote_hash == p['intended_hash']:
        log(incident_id, 'result', applied=p['action'], note='reconciled: write had landed before crash')
    elif remote_hash == p['preflight_hash']:
        log(incident_id, 'reconcile', verdict='RETRY', note='mutation not observed, safe to retry')
        _execute_write(incident_id, p)
    else:
        log(incident_id, 'conflict', note='remote matches neither preflight nor intended; human required',
            remote_hash=remote_hash[:16])

def _execute_write(incident_id, p):
    action = p['action']
    pct = action['pct']
    if SLOW: time.sleep(SLOW / 1000)  # crash window: after intent, before write
    applied, read_back_hash = m.set_pct(pct, expect_hash=p['preflight_hash'])
    if SLOW: time.sleep(SLOW / 1000)  # crash window: after write, before journal
    log(incident_id, 'result', applied=action, read_back_hash=read_back_hash[:16])

_last_err = {}

def execute(approval):
    incident_id = approval['incident_id']
    action = json.loads(approval['action'])
    # second gate: never write an action that could not have passed stage validation
    pct = action.get('pct')
    if (action.get('kind') != 'set_rollout_pct' or isinstance(pct, bool)
            or not isinstance(pct, int) or not (0 <= pct <= 100)):
        A.refuse(approval['approval_id'], 'INVALID_ACTION')
        log(incident_id, 'refused', reason='INVALID_ACTION', action=action)
        return
    try:
        seg = m.segment()
        h = m.intent_hash(seg)
    except Exception as e:
        now = time.time()
        if now - _last_err.get(approval['approval_id'], 0) > 30:  # do not flood the journal while Flagsmith is down
            _last_err[approval['approval_id']] = now
            log(incident_id, 'error', note=f'pre-read failed, will retry: {e}')
        return
    if h != approval['expected_config_hash']:
        A.refuse(approval['approval_id'], 'CONFIG_HASH_MISMATCH')
        log(incident_id, 'refused', reason='CONFIG_HASH_MISMATCH',
            expected=approval['expected_config_hash'][:16], live=h[:16])
        return
    J.append(incident_id, 'snapshot', {'segment': seg})
    intended = m.intended_pct_hash(seg, pct)
    if not A.consume(approval['approval_id']):
        log(incident_id, 'skip', note='approval already consumed')
        return
    p = {'approval_id': approval['approval_id'], 'action': action,
         'action_hash': approval['action_hash'], 'preflight_hash': h, 'intended_hash': intended}
    log(incident_id, 'intent', **p)
    try:
        _execute_write(incident_id, p)
        _verify_recovery_async(incident_id, time.time())
    except Exception as e:
        log(incident_id, 'error', note=f'write failed before confirmation: {e}')
        try:
            reconcile_incident(incident_id)  # did it land anyway? retry once if not, else flag a conflict
        except Exception as e2:
            log(incident_id, 'error', note=f'reconcile after failed write also failed: {e2}')

def pending():
    c = A._c()  # ensures the approvals table exists
    rows = c.execute('''SELECT approval_id FROM approvals
                        WHERE approved=1 AND consumed=0 AND refused IS NULL AND expires_at>?''',
                     (time.time(),)).fetchall()
    c.close()
    return [r[0] for r in rows]

def main():
    print('[worker] start, reconciling', flush=True)
    for inc in J.find_interrupted():
        reconcile_incident(inc)
    while True:
        for aid in pending():
            a = A.get(aid)
            if a: execute(a)
        time.sleep(POLL)

if __name__ == '__main__':
    main()
