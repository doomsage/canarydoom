# Fresh-telemetry recovery verifier. After a rollback/change executes, recovery
# claims must be proven with events the demo app recorded AFTER the change,
# pulled over HTTP from the live instance (its SQLite stays on its own host).
# Three verdicts only: RECOVERED, NOT_RECOVERED, RECOVERY_UNKNOWN.
import json, os, time, urllib.request

APP_BASE = os.environ.get('APP_BASE', 'https://flagpilot-2dtm.onrender.com')
MIN_REQ = int(os.environ.get('GATE_MIN_REQ', '40'))
MIN_IDS = int(os.environ.get('GATE_MIN_IDS', '20'))
ERR_ABS = float(os.environ.get('ERR_ABS', '0.02'))   # post-recovery error rate must be <= 2%

def fetch_events(since):
    with urllib.request.urlopen(f'{APP_BASE}/events?since={since}', timeout=30) as r:
        return json.load(r).get('events', [])

def verify(change_ts, max_wait_s=180, poll_s=15):
    """Wait for enough FRESH telemetry after change_ts, then judge.
    Only events with ts > change_ts count. Returns a verdict dict."""
    deadline = time.time() + max_wait_s
    while True:
        events = fetch_events(change_ts)
        v2 = [e for e in events if e['flag_enabled'] == 1]
        all_ids = {e['identity'] for e in events}
        if len(events) >= MIN_REQ and len(all_ids) >= MIN_IDS:
            errs = sum(1 for e in events if (e.get('status') or 200) >= 500)
            err_rate = errs / len(events)
            v2_errs = sum(1 for e in v2 if (e.get('status') or 200) >= 500)
            verdict = 'RECOVERED' if err_rate <= ERR_ABS else 'NOT_RECOVERED'
            return {'verdict': verdict, 'fresh_events': len(events),
                    'unique_identities': len(all_ids), 'error_rate': round(err_rate, 4),
                    'v2_requests': len(v2), 'v2_errors': v2_errs,
                    'change_ts': change_ts, 'measured_at': time.time()}
        if time.time() > deadline:
            return {'verdict': 'RECOVERY_UNKNOWN', 'fresh_events': len(events),
                    'unique_identities': len(all_ids),
                    'reason': f'insufficient fresh telemetry after {max_wait_s}s '
                              f'(need {MIN_REQ} requests / {MIN_IDS} identities)',
                    'change_ts': change_ts, 'measured_at': time.time()}
        time.sleep(poll_s)

if __name__ == '__main__':
    import sys
    ts = float(sys.argv[1]) if len(sys.argv) > 1 else time.time() - 300
    print(json.dumps(verify(ts, max_wait_s=30, poll_s=5), indent=1))
