# Read-only tool surface for the CanaryDoom LLM agent.
# HARD RULE: only names in READ_ONLY_MCP reach the Flagsmith MCP server.
# The LLM never sees the management key and has no write path; changes ship
# only through POST /api/stage on the control plane, which needs human approval.
import json, os, time, urllib.request
import mcp_client
import journal as J

APP_BASE = os.environ.get('APP_BASE', 'https://canarydoom.onrender.com')
CONTROL_BASE = os.environ.get('CONTROL_BASE', 'https://canarydoom-control.onrender.com')
PROJECT_ID = int(os.environ.get('FS_PROJECT_ID', '56415'))
FLAG_NAME = os.environ.get('CANARYDOOM_FLAG', 'checkout_v2')
SEGMENT_NAME = os.environ.get('CANARYDOOM_SEGMENT', 'checkout_v2_rollout')

READ_ONLY_MCP = frozenset({
    'get_feature_flag', 'get_feature_evaluation_data', 'get_project_segment',
    'list_project_segments', 'list_feature_segments', 'list_environments',
    'list_project_features', 'get_project', 'get_feature_health_events',
    'list_environment_change_requests', 'get_feature_lifecycle_counts',
})

# tool name -> (implementation, one-line description for the prompt)
def inspect_flag():
    feats = mcp_client.call('list_project_features', {'project_pk': PROJECT_ID, 'search': FLAG_NAME})
    items = feats if isinstance(feats, list) else feats.get('results', feats)
    return {'flag': FLAG_NAME, 'features_listing': items}

def inspect_segment():
    segs = mcp_client.call('list_project_segments', {'project_pk': PROJECT_ID, 'q': SEGMENT_NAME})
    return {'segment': SEGMENT_NAME, 'segments_listing': segs}

def feature_evaluation():
    envs = mcp_client.call('list_environments', {'project': PROJECT_ID})
    try:
        envs = [{k: v for k, v in e.items() if k not in ('api_key', 'secret_key')} for e in envs] if isinstance(envs, list) else envs
    except Exception:
        pass
    return {'environments': envs}

def cohort_stats():
    with urllib.request.urlopen(f'{APP_BASE}/cohort-probe', timeout=30) as r:
        return json.load(r)

def sample_error_payloads(limit=50):
    with urllib.request.urlopen(f'{APP_BASE}/events', timeout=30) as r:
        events = json.load(r).get('events', [])[-limit:]
    errs = [e for e in events if e.get('status', 200) >= 500 or e.get('error')]
    return {'total_events': len(events), 'error_events': len(errs), 'sample': errs[:10]}

def recent_changes(limit=200):
    entries = J.read()[-limit:]
    return {'journal_entries': entries}

def health_events():
    return mcp_client.call('get_feature_health_events', {'project_pk': PROJECT_ID})

TOOLS = {
    'inspect_flag': inspect_flag,
    'inspect_segment': inspect_segment,
    'feature_evaluation': feature_evaluation,
    'cohort_stats': cohort_stats,
    'sample_error_payloads': sample_error_payloads,
    'recent_changes': recent_changes,
    'health_events': health_events,
}

def call_tool(name):
    if name not in TOOLS:
        raise ValueError(f'unknown tool: {name}')
    return TOOLS[name]()

def mcp_guard(name):
    """Raise unless an MCP tool name is on the read-only whitelist."""
    if name not in READ_ONLY_MCP:
        raise PermissionError(f'MCP tool not read-only whitelisted: {name}')
