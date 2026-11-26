# Traffic generator: real HTTP requests from ~300 synthetic identities.
# Each identity has a stable request rate; identity is sent as a query param so the
# app's single flag evaluation decides cohort membership.
import os, time, random, threading, requests, sys
BASE = os.environ.get('APP_BASE', 'http://127.0.0.1:8100')
N = int(os.environ.get('TRAFFIC_IDENTITIES', '300'))
DUR = int(os.environ.get('TRAFFIC_SECONDS', '60'))
IDS = [f'user_{i:03d}' for i in range(1, N + 1)]
stop = time.time() + DUR
counts = {'ok': 0, 'err': 0}
def worker(ids):
    while time.time() < stop:
        for i in ids:
            if time.time() >= stop: break
            try:
                r = requests.get(f'{BASE}/checkout', params={'identity': i, 'format': 'json'}, timeout=5)
                counts['ok' if r.status_code == 200 else 'err'] += 1
            except Exception:
                counts['err'] += 1
            time.sleep(random.uniform(0.05, 0.3))
random.shuffle(IDS)
threads = [threading.Thread(target=worker, args=(IDS[k::4],)) for k in range(4)]
[t.start() for t in threads]; [t.join() for t in threads]
print('traffic done:', counts)
