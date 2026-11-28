# Minimal streamable-HTTP MCP client for the hosted Flagsmith MCP server.
# Session is created lazily and reused. Read-only by caller discipline:
# agent_tools enforces the whitelist, this client is transport only.
import json, os, urllib.request, threading

URL = os.environ.get('FS_MCP_URL', 'https://mcp.flagsmith.com/mcp')
_KEY = os.environ.get('FS_MGMT_KEY')
_lock = threading.Lock()
_session = None
_next_id = 0

def _post(body, sess=None):
    headers = {'Content-Type': 'application/json',
               'Accept': 'application/json, text/event-stream',
               'Authorization': f'Api-Key {_KEY}'}
    if sess:
        headers['Mcp-Session-Id'] = sess
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers=headers)
    r = urllib.request.urlopen(req, timeout=30)
    s = r.headers.get('Mcp-Session-Id', sess)
    raw = r.read().decode()
    if not raw:
        return None, s
    if 'data: ' in raw[:200]:
        raw = [l[6:] for l in raw.splitlines() if l.startswith('data: ')][0]
    return json.loads(raw), s

def _ensure_session():
    global _session
    if _session:
        return _session
    init, s = _post({'jsonrpc': '2.0', 'id': 0, 'method': 'initialize',
                     'params': {'protocolVersion': '2025-03-26', 'capabilities': {},
                                'clientInfo': {'name': 'canarydoom', 'version': '0.1'}}})
    _session = s
    _post({'jsonrpc': '2.0', 'method': 'notifications/initialized'}, sess=s)
    return s

def call(tool, args=None):
    """Call an MCP tool; returns the decoded JSON content of the first text block."""
    global _next_id
    with _lock:
        s = _ensure_session()
        _next_id += 1
        resp, s = _post({'jsonrpc': '2.0', 'id': _next_id, 'method': 'tools/call',
                         'params': {'name': tool, 'arguments': args or {}}}, sess=s)
    if resp is None:
        raise RuntimeError('empty MCP response')
    if 'error' in resp:
        raise RuntimeError(f"MCP error: {resp['error']}")
    content = resp.get('result', {}).get('content', [])
    text = next((c.get('text', '') for c in content if c.get('type') == 'text'), '')
    try:
        return json.loads(text)
    except Exception:
        return {'raw_text': text}

def list_tools():
    with _lock:
        s = _ensure_session()
        resp, _ = _post({'jsonrpc': '2.0', 'id': 999, 'method': 'tools/list'}, sess=s)
    return [t['name'] for t in resp.get('result', {}).get('tools', [])]
