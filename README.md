# CanaryDoom

An AI release agent for Flagsmith that never ships a change without a human tap.

Describe a goal in plain words ("checkout errors are spiking, make it stop").
CanaryDoom gathers live evidence, proposes a concrete flag change, and waits.
A human reviews the plan on their phone and approves or rejects it.
Only then does the executor touch Flagsmith, and it proves the change landed
before it calls the job done.

Built for **Toggle Wars** (WeMakeDevs x Flagsmith hackathon, Track 2, AI agents).

**Live demo**

- Demo checkout app: https://canarydoom.onrender.com
- Control-plane dashboard: https://canarydoom-control.onrender.com/dashboard

Both run on free Render instances, so the first request can take up to a
minute while they wake up.

## How Flagsmith is used

Flagsmith is the system being controlled, the source of truth, and the agent's
eyes, all at once:

1. **Feature flags gate the demo app.** `demo_app.py` is a checkout service
   behind the `checkout_v2` flag. It uses the Flagsmith **server-side Python
   SDK with local evaluation**. Each HTTP request evaluates the flag exactly
   once and stamps the result on the telemetry event, so analytics always know
   which variant actually served the user. Rollout percentage changes split
   real traffic between the old and new checkout.
2. **The Management API is the only writer.** `mgmt_api.py` is the single
   module holding a management key. Every write follows the same pattern:
   read the live config, canonical-hash it, apply the minimal mutation,
   write, read back, compare. Segment PUTs can replace more than intended, so
   the exact rule tree that was read is re-sent with only the one condition
   value changed.
3. **The hosted Flagsmith MCP server is the agent's read-only tool surface.**
   `agent_tools.py` whitelists read-only MCP tools (list environments, list
   segments, get feature states, and similar). The LLM never sees the
   management key and has no write path at all. Every number in a proposed
   plan comes from a tool call, never from the model.
4. **Segments carry the rollout policy.** The `checkout_v2_rollout` segment
   holds the percentage split; CanaryDoom proposes changes to that one value,
   nothing else. The policy engine refuses identity overrides and shadowing
   segment overrides on managed flags.
5. **Experiments are provisioned by API, not by clicking.** The demo app also
   serves a multivariate flag, `checkout_layout` (control/treatment variants).
   From the dashboard, CanaryDoom creates the metric, the experiment, its
   50/50 rollout, and starts it, all through the Management API
   (`experiments.py`). The demo app stamps the variant on every telemetry
   event and posts error events to the Flagsmith events endpoint, and the
   dashboard reads the experiment's results back.

## Architecture

```
                 +----------------------+
   plain words   |  supervisor.py       |  control plane (Flask)
  -------------->|  - phone approval UI |<---------- human tap (approve/reject)
                 |  - dashboard         |
                 |  - spawns worker     |
                 +----------+-----------+
                            | stage() only
                            v
                 +----------------------+
                 |  agent.py            |  Gemini investigates, proposes.
                 |  agent_tools.py      |  Read-only tools, no credentials.
                 |  policy_engine.py    |  Pure code. Max jump, min bake,
                 |  approvals.py        |  min sample, bound one-use approvals.
                 +----------+-----------+
                            | approved action hash + expected config hash
                            v
                 +----------------------+
                 |  worker.py           |  The ONLY writer process.
                 |  journal.py          |  Append-only journal + pre-flight
                 |  mgmt_api.py         |  snapshots. Reconciles interrupted
                 |  recovery_verifier   |  work before doing new work.
                 +----------+-----------+
                            | Management API (write, read-back)
                            v
                 +----------------------+        +---------------------+
                 |  Flagsmith           |------->|  demo_app.py        |
                 |  flag + segment      |  SDK   |  checkout service   |
                 |  (local evaluation)  |        |  + traffic.py       |
                 +----------------------+        +---------------------+
```

Design rules that make it crash-safe:

- **The agent has no write credential path.** Its only way to change anything
  is `stage()`, which creates an approval bound to an exact action hash and
  the expected current config hash. Approvals are single-use and expire.
- **Everything is journaled before it matters.** `journal.py` keeps an
  append-only journal and pre-flight snapshots in SQLite (WAL). On startup
  the worker reconciles any interrupted incident before doing new work.
- **The worker is a real separate process.** The supervisor respawns it after
  SIGKILL. Killing it mid-write is the demo: the journal brings it back and
  the interrupted change is finished or safely rolled forward.
- **Recovery is verified, not claimed.** After a rollback, fresh telemetry
  recorded after the change decides between RECOVERED, NOT_RECOVERED, and
  RECOVERY_UNKNOWN. Three verdicts, no vibes.
- **The policy engine is pure code.** No LLM. Max jump per step, minimum bake
  time, minimum sample sizes, `canarydoom:managed` tag required, stricter
  rules for critical flags.

## Setup

Requirements: Python 3.10+, a free Flagsmith account, and a Gemini API key.

```bash
git clone https://github.com/doomsage/canarydoom.git
cd canarydoom
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
```

In Flagsmith, create a project with a multivariate-free boolean flag named
`checkout_v2` and a segment named `checkout_v2_rollout` with a percentage
split rule, and tag the flag `canarydoom:managed`. Then export:

```bash
export FS_SERVER_KEY=<server-side environment key>   # demo app SDK
export FS_MGMT_KEY=<Flagsmith management API key>    # the only write credential
export FS_PROJECT_ID=<your Flagsmith project id>
export GEMINI_API_KEY=<Gemini API key>
export CANARYDOOM_FLAG=checkout_v2
export CANARYDOOM_SEGMENT=checkout_v2_rollout
```

Run the three pieces:

```bash
python demo_app.py      # checkout service on :8100
python supervisor.py    # control plane on :8200, spawns worker.py
python traffic.py       # optional: synthetic load from ~300 identities
```

Open `http://localhost:8200/dashboard`, describe a goal, and approve the plan
from the phone approval page.

## AI disclosure

Built with AI assistance: the code, this README, and parts of the design were
developed with ChatGPT/Gemini sessions and my Instinct assistant, and the
agent itself calls Gemini at runtime. The architecture, the policy rules, and
every line of code are mine, and I can explain all of them.
