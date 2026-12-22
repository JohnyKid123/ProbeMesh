# ProbeMesh

ProbeMesh is a production-grade **async synthetic monitoring, SLO error-budget burn-rate, and incident alerting engine**. It runs HTTP, TCP, and TLS probes on a schedule, evaluates availability against per-service SLOs, opens deduplicated incidents with flapping suppression, and delivers HMAC-signed webhooks with retry.

Built with **Python 3.12**, **FastAPI**, **Pydantic v2**, **SQLAlchemy 2.0 async**, **httpx**, and **asyncio**. SQLite is the zero-config default; PostgreSQL is supported through `asyncpg`.

## Architecture

```mermaid
flowchart LR
    subgraph Control["Control plane"]
        API["FastAPI OpenAPI"]
        Status["GET /api/status"]
        Metrics["GET /metrics"]
    end

    subgraph Runtime["Async runtime"]
        Scheduler["Probe scheduler"]
        Runner["Probe runner"]
        HTTP["HTTP probe"]
        TCP["TCP probe"]
        TLS["TLS probe"]
    end

    subgraph Intelligence["Reliability engines"]
        SLO["SLO / burn-rate engine"]
        SM["Incident state machine"]
        Flap["Cooldown + flapping suppression"]
        Alerts["HMAC webhook dispatcher"]
    end

    DB[("SQLite / PostgreSQL")]
    Targets["Synthetic targets"]
    Hooks["Alert webhooks"]

    API --> DB
    Scheduler --> Runner
    Runner --> HTTP
    Runner --> TCP
    Runner --> TLS
    HTTP --> Targets
    TCP --> Targets
    TLS --> Targets
    Runner --> DB
    Runner --> SLO
    Runner --> SM
    SM --> Flap
    SM --> Alerts
    Alerts --> Hooks
    SLO --> Status
    SM --> Status
    Runner --> Metrics
```

Probe results are the source of truth. The scheduler selects due monitors, the runner executes the matching protocol probe, and the service layer persists the sample, updates consecutive success/failure counters, evaluates the incident state machine, recomputes SLO windows, and emits Prometheus metrics.

## Core capabilities

### Multi-protocol synthetic probes

| Probe | Checks |
| --- | --- |
| `http` | Status code, latency threshold, response-body regex, JSONPath/key equality assertions |
| `tcp` | Socket connect success and connect latency |
| `tls` | Handshake success and certificate days-until-expiry against a warning threshold |

Each monitor has its own interval, timeout, consecutive-failure confirmation threshold, and consecutive-success recovery threshold.

JSON assertions use a compact JSONPath subset: `$.status`, `$.data.count`, `$.data.items[0].id`.

### SLO and error-budget burn rates

For an SLO target \(S\) (for example `0.999`) over a rolling 7-day or 30-day window:

\[
\text{error budget } E = 1 - S
\]

\[
\text{availability } A = \frac{\text{successful probes}}{\text{total probes}}
\]

\[
\text{error rate } = 1 - A
\]

\[
\text{burn rate } B = \frac{1 - A}{E}
\]

A burn rate of `1.0` consumes the budget at the exact pace that exhausts it at the end of the SLO window. Remaining budget ratio is:

\[
\max\left(0,\ 1 - \frac{1 - A}{E}\right)
\]

ProbeMesh also computes **multi-window burn rates**:

- **Fast window (1h)** pages conceptually at **14.4x**, the Google SRE threshold that burns 2% of a 30-day budget in one hour.
- **Slow window (6h)** uses **6x**, the companion threshold that burns 5% of a 30-day budget in six hours.

`GET /api/monitors/{id}/slo` returns availability, remaining budget, both burn rates, a boolean `alerting` flag when **both** windows exceed their thresholds, and `p50` / `p95` / `p99` latency percentiles from probe samples.

### Incident state machine and flapping suppression

Incidents are deduplicated per monitor (`fingerprint = monitor:{id}`):

```text
open  -->  acknowledged  -->  resolved
```

- An incident opens only after `failure_threshold` consecutive failures.
- An incident resolves only after `recovery_threshold` consecutive successes.
- A second failure stream updates the existing open/acknowledged incident instead of creating another.
- After resolve, `cooldown_seconds` blocks immediate reopen so a recovering endpoint cannot flap the pager.
- If open/resolve transitions inside `flap_window_seconds` reach `flap_threshold`, ProbeMesh still records the incident and **suppresses webhook delivery**.

### Alert routing and webhook escalation

`POST /api/channels` registers webhook destinations. On `open`, `escalate`, and `resolve`, ProbeMesh:

1. Canonicalizes the JSON payload.
2. Signs it with **HMAC-SHA256** using the channel secret.
3. Sends `X-ProbeMesh-Signature: sha256=<hex>`, `X-ProbeMesh-Event`, and `X-ProbeMesh-Timestamp`.
4. Retries failures with exponential backoff and writes every attempt to the delivery log (`GET /api/deliveries`).

Escalation fires when an open incident's failure count reaches `escalate_after_failures`.

## Quickstart

### Local (SQLite, zero-config)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn probemesh.main:app --reload --port 8000
```

OpenAPI docs: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

### Docker Compose (PostgreSQL + API)

```bash
docker compose up --build
```

The API listens on port `8000`. Compose sets:

```text
DATABASE_URL=postgresql+asyncpg://probemesh:probemesh@db:5432/probemesh
```

### Quality gate

```bash
ruff check .
mypy src
pytest -v
```

## curl walkthrough

Create an HTTP monitor that asserts status, latency, and JSON body:

```bash
curl -sS -X POST http://127.0.0.1:8000/api/monitors \
  -H 'content-type: application/json' \
  -d '{
    "name": "checkout-http",
    "service": "checkout",
    "probe_type": "http",
    "target": "https://example.com/health",
    "interval_seconds": 30,
    "timeout_seconds": 5,
    "failure_threshold": 3,
    "recovery_threshold": 2,
    "expected_status": 200,
    "latency_threshold_ms": 800,
    "json_assertions": [{"path": "$.status", "equals": "ok"}],
    "slo_target": 0.999,
    "slo_window_days": 30
  }'
```

Create TCP and TLS monitors:

```bash
curl -sS -X POST http://127.0.0.1:8000/api/monitors \
  -H 'content-type: application/json' \
  -d '{"name":"postgres-tcp","service":"payments","probe_type":"tcp","target":"127.0.0.1:5432"}'

curl -sS -X POST http://127.0.0.1:8000/api/monitors \
  -H 'content-type: application/json' \
  -d '{"name":"edge-tls","service":"edge","probe_type":"tls","target":"example.com:443","tls_expiry_warning_days":21}'
```

Run a probe on demand, then read the live SLO report:

```bash
MONITOR_ID=<id from create>
curl -sS -X POST http://127.0.0.1:8000/api/monitors/$MONITOR_ID/run
curl -sS http://127.0.0.1:8000/api/monitors/$MONITOR_ID/slo
```

Register a signed webhook and inspect incidents:

```bash
curl -sS -X POST http://127.0.0.1:8000/api/channels \
  -H 'content-type: application/json' \
  -d '{"name":"pager","url":"https://hooks.example.com/probemesh","secret":"replace-me"}'

curl -sS http://127.0.0.1:8000/api/incidents
curl -sS -X POST http://127.0.0.1:8000/api/incidents/$INCIDENT_ID/ack
```

Public status page, liveness, and Prometheus metrics:

```bash
curl -sS http://127.0.0.1:8000/api/status
curl -sS http://127.0.0.1:8000/health
curl -sS http://127.0.0.1:8000/metrics
```

Verify a webhook signature in Python:

```python
import hmac, hashlib

def verify(secret: str, body: bytes, header: str) -> bool:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={digest}", header)
```

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/monitors` | Create a monitor |
| `GET` | `/api/monitors` | List monitors |
| `GET` | `/api/monitors/{id}` | Fetch one monitor |
| `PATCH` | `/api/monitors/{id}` | Update a monitor |
| `DELETE` | `/api/monitors/{id}` | Delete a monitor |
| `POST` | `/api/monitors/{id}/run` | Run a probe immediately |
| `GET` | `/api/monitors/{id}/slo` | Live SLO, burn rates, latency percentiles |
| `GET` | `/api/incidents` | List incidents (`?status=open`) |
| `POST` | `/api/incidents/{id}/ack` | Acknowledge an incident |
| `POST` | `/api/channels` | Create a webhook channel |
| `GET` | `/api/channels` | List channels (secrets redacted) |
| `GET` | `/api/deliveries` | Webhook delivery log |
| `GET` | `/api/status` | Public status-page summary |
| `GET` | `/health` | Liveness |
| `GET` | `/metrics` | Prometheus text exposition |
| `GET` | `/docs` | Swagger UI |

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite+aiosqlite:///./probemesh.db` | Async SQLAlchemy URL |
| `PROBEMESH_SCHEDULER_ENABLED` | `true` | Background probe loop |
| `PROBEMESH_SCHEDULER_TICK_SECONDS` | `1.0` | Due-monitor poll interval |
| `PROBEMESH_WEBHOOK_MAX_ATTEMPTS` | `4` | Webhook retry budget |
| `PROBEMESH_WEBHOOK_RETRY_BASE_SECONDS` | `0.25` | Exponential backoff base |

## Layout

```text
src/probemesh/
  api.py          FastAPI routes
  alerts.py       HMAC signing and webhook retry
  incidents.py    Confirmation, cooldown, flapping
  slo.py          Availability, burn rate, percentiles
  probes/         HTTP, TCP, TLS runners
  service.py      Persistence and orchestration
  scheduler.py    Async interval scheduler
  metrics.py      Prometheus registry
tests/            Deterministic offline pytest suite
```

## License

MIT
