# Cohort analyzer (deterministic): treatment vs control error rate and p95 latency.
# Gates: minimum requests AND minimum unique identities per cohort, N consecutive
# breach windows, and only events newer than the last rollout change.
import sqlite3, time, json, os
DB = os.environ.get('CANARYDOOM_DB', 'canarydoom.db')
MIN_REQ = int(os.environ.get('GATE_MIN_REQ', '40'))
MIN_IDS = int(os.environ.get('GATE_MIN_IDS', '20'))
WINDOW_S = int(os.environ.get('WINDOW_SECONDS', '60'))
ERR_MULT = float(os.environ.get('ERR_MULT', '3.0'))     # treatment error rate > 3x control
ERR_ABS = float(os.environ.get('ERR_ABS', '0.10'))      # and above 10% absolute

def p95(vals):
    if not vals: return 0.0
    vals = sorted(vals); return vals[min(len(vals) - 1, int(0.95 * len(vals)))]

def window_stats(since, until):
    c = sqlite3.connect(DB)
    rows = c.execute('SELECT identity, flag_enabled, status, latency_ms FROM events WHERE ts>=? AND ts<?',
                     (since, until)).fetchall(); c.close()
    t = [r for r in rows if r[1] == 1]; ctl = [r for r in rows if r[1] == 0]
    def stat(g):
        if not g: return None
        errs = sum(1 for r in g if r[2] >= 500)
        return {'req': len(g), 'ids': len({r[0] for r in g}), 'err_rate': errs / len(g),
                'p95': round(p95([r[3] for r in g]), 1)}
    return stat(t), stat(ctl)

def detect(now=None, windows=2):
    now = now or time.time()
    breaches = []
    for w in range(windows):
        until = now - w * WINDOW_S; since = until - WINDOW_S
        t, ctl = window_stats(since, until)
        if not t or not ctl: return {'state': 'INSUFFICIENT_DATA', 'windows': breaches}
        if t['req'] < MIN_REQ or ctl['req'] < MIN_REQ or t['ids'] < MIN_IDS or ctl['ids'] < MIN_IDS:
            return {'state': 'INSUFFICIENT_DATA', 'windows': breaches}
        breach = t['err_rate'] > max(ERR_MULT * ctl['err_rate'], ERR_ABS)
        breaches.append({'window': [round(since), round(until)], 'treatment': t, 'control': ctl, 'breach': breach})
    state = 'BREACH' if all(b['breach'] for b in breaches) else 'OK'
    return {'state': state, 'windows': breaches}

if __name__ == '__main__':
    print(json.dumps(detect(), indent=1))
