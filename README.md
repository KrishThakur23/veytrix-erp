# Veytrix ERP 2.0 — Intelligent Electricity Distribution Management Platform

**Veytrix** is a full-stack Mini ERP and smart-grid operations platform built for an electricity distribution utility serving residential, commercial, and industrial accounts (architected for **10,000+ households**).

It connects the entire utility lifecycle into one cohesive system—from **customer onboarding**, **connection provisioning**, **smart meter telemetry**, and **AI consumption anomaly detection** to **field work orders**, **automated tiered/TOU/demand billing**, **idempotent payments**, and a **customer self-service portal**.

---

## Architecture & Tech Stack

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Frontend** | React 19, Vite 6, Lucide Icons | Multi-role operations console + isolated Customer Self-Service Portal |
| **Backend API** | FastAPI, Pydantic v2, Python 3.11+ | REST APIs, JWT auth, RBAC enforcement, SSE streaming |
| **Database & ORM** | PostgreSQL 16, SQLAlchemy 2.0, Alembic | Relational ledger with partial unique indexes, migrations, and SQLite preview fallback |
| **Background Jobs** | Celery 5, Redis 7 | Asynchronous batch billing cycles with progress tracking & failed-record retries |
| **AI / Analytics** | Scikit-learn (`IsolationForest`), NumPy | Unsupervised ML + statistical baseline detection for unusual consumption drops/spikes |
| **Monitoring** | Prometheus (`prometheus-client`) | Request, billing, payment, telemetry, and anomaly metrics at `/metrics` |
| **Testing** | Pytest, FastAPI `TestClient` | Automated end-to-end workflow, RBAC, idempotency, ML, and async job tests |

---

## Core Capabilities

### 1. Foundation: Security, Auditability & Financial Integrity
- **Role-Based Access Control (RBAC)**:
  - `admin` — Complete system access plus user/role management
  - `billing_officer` — Tariffs, tariff versioning, billing adjustments, estimated bills, async billing cycles
  - `field_technician` — Meter installs, readings, smart telemetry ingestion, field work orders, photo evidence
  - `cashier` — Payment collection, printable receipts, daily reconciliation batches
  - `auditor` — Read-only access across all operational ledgers and immutable audit trails
  - `customer` — Tenant-isolated self-service portal scoped strictly to the customer's own account
- **Immutable Audit Trail (`AuditLog`)**: Every important mutation (meter readings, disconnections/reconnections, tariff edits, bill adjustments, payment reversals, work orders) records actor, role, timestamp, summary, and JSON before/after state diffs.
- **Transaction Integrity**:
  - `Idempotency-Key` support on `POST /api/v1/payments` prevents duplicate charges on network retries.
  - Payment reversals/refunds reopen settled invoices cleanly and adjust account credits.
  - Daily/date-range reconciliation reports and closed reconciliation batches.

### 2. Utility & Smart-Grid Modules
- **Customer & Connection Management**: Unique `CUST-XXXXXX` and `CONN-XXXXXX` IDs, `residential` / `commercial` / `industrial` supply types, substation/feeder zone tracking, disconnect/reconnect/close lifecycles, queued reconnection fees, and a `ConnectionEvent` audit log.
- **Meter Management & Smart Telemetry**: Hardware inventory (`in_stock`, `active`, `faulty`, `retired`), CT multipliers, meter replacement history, rollback protection, timestamped IoT interval ingestion (`/api/v1/smart-meters/ingest`), missing-reading detection, hourly/daily/monthly consumption charts, monthly billing rollups, and a built-in IoT simulator (`scripts/simulate_smart_meters.py`).
- **AI Consumption Anomaly Detection**: `IsolationForest` + statistical baseline scan flags abnormal consumption drops/spikes as investigation signals (e.g., faulty meter, read error, occupancy shift, or potential tampering) and dispatches inspection work orders in one click.
- **Field Operations**: Service request & work order tracking (`open` → `assigned` → `in_progress` → `completed`), technician assignment, inspection notes, and photo uploads.
- **Advanced Billing Engine**: Progressive tiered slabs, Time-of-Use (peak/off-peak) rates, kW peak demand charges, seasonal multipliers, lifeline government subsidies, estimated bills for missing reads, credit/debit adjustments, and immutable tariff versioning (`v1`, `v2`, ...).
- **Customer Self-Service Portal**: View hourly/daily/monthly usage, download/print itemized bills, pay online with idempotency protection, download payment receipts, and submit/track inspection requests.

---

## Project Structure

```text
veytrix-erp/
├── .github/workflows/ci.yml      # CI: backend tests + migration check, frontend build
├── docker-compose.yml            # PostgreSQL 16, Redis 7, optional Prometheus
├── .env.example                  # Sample environment variables
├── prometheus/prometheus.yml     # Prometheus scrape config
├── backend/
│   ├── alembic/                  # Alembic migration scripts
│   ├── app/
│   │   ├── main.py               # FastAPI app, lifespan seeding, /health, /metrics
│   │   ├── db_config.py          # Online vs. local database resolution and SQLite fallback
│   │   ├── models.py             # SQLAlchemy 2.0 ORM schema
│   │   ├── schemas.py            # Pydantic v2 request/response contracts
│   │   ├── celery_app.py         # Celery + Redis configuration
│   │   ├── tasks.py              # Async batch billing job execution + SSE events
│   │   ├── seed.py               # Demo dataset seeder (users, tariffs, 20 accounts, telemetry, anomalies)
│   │   ├── routers/              # REST API endpoints (auth, customers, connections, meters, smart_meters, anomalies, field_ops, billing, payments, jobs, audit, dashboard, system, sap_isu)
│   │   └── services/             # Auth/RBAC, audit, billing engine, ML anomaly detector, smart meter service, metrics, sap_isu/ (SAP IS-U connector + outbox), plausibility, dunning, move-in/out
│   ├── scripts/
│   │   ├── seed_scale.py         # Bulk 10,000-household simulator
│   │   └── simulate_smart_meters.py
│   └── tests/                    # Pytest test suite
└── frontend/
    └── src/
        ├── App.jsx               # Role-aware shell + SSE listener
        ├── components/           # Login switcher, charts, printable invoice & receipt, workflow wizard
        └── pages/                # Operations dashboard, CRM, connections, meters, smart IoT, ML anomalies, field ops, billing, payments, audit, RBAC, customer portal
```

---

## How to Run on Your Own PC (Linux & Windows)

### Prerequisites
- **Python 3.11+** (tested on Python 3.11 – 3.14)
- **Node.js 20+** and **npm**
- **Docker & Docker Compose** *(optional—required only for PostgreSQL + Redis; you can also run immediately using the built-in SQLite zero-Docker mode)*

---

### Option A: Linux Setup (Ubuntu / Debian / Arch)

#### 1. Clone the repository & configure environment
```bash
git clone <your-repo-url> veytrix-erp
cd veytrix-erp
cp .env.example .env
```

#### 2A. With PostgreSQL + Redis via Docker (Recommended)
```bash
docker compose up -d db redis
```
*(If Docker gives `permission denied` on `/var/run/docker.sock`, run `sudo systemctl enable --now docker && sudo usermod -aG docker "$USER" && newgrp docker` once.)*

#### 2B. Or Without Docker (Quick SQLite Preview)
Edit `.env` to use SQLite instead of PostgreSQL:
```bash
sed -i 's|^DATABASE_URL=.*|# &|' .env
sed -i 's|^# DATABASE_URL=sqlite:///./electricity_erp.db|DATABASE_URL=sqlite:///./electricity_erp.db|' .env
```

#### 3. Setup and run the Backend (Terminal 1)
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

#### 4. Setup and run the Frontend (Terminal 2)
```bash
cd frontend
npm install
npm run dev
```

Open **`http://localhost:5173`** in your browser.

---

### Option B: Windows Setup (PowerShell)

#### 1. Clone the repository & configure environment
```powershell
git clone <your-repo-url> veytrix-erp
cd veytrix-erp
Copy-Item .env.example .env
```

#### 2A. With PostgreSQL + Redis via Docker Desktop (Recommended)
Make sure **Docker Desktop for Windows** is running, then run:
```powershell
docker compose up -d db redis
```

#### 2B. Or Without Docker (Quick SQLite Preview)
Open `.env` in Notepad or VS Code, comment out the `postgresql+psycopg://...` line with `#`, and uncomment:
```env
DATABASE_URL=sqlite:///./electricity_erp.db
```

#### 3. Setup and run the Backend (PowerShell Terminal 1)
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```
*(Using `.\.venv\Scripts\...` directly avoids PowerShell script-execution policy errors.)*

#### 4. Setup and run the Frontend (PowerShell Terminal 2)
```powershell
cd frontend
npm install
npm run dev
```

Open **`http://localhost:5173`** in your browser.

---

### Optional: Dedicated Celery Worker (Background Queue Mode)
By default, `CELERY_ALWAYS_EAGER=true` in `.env` executes async billing jobs cleanly inside the backend process so everything works even without a separate worker. To route jobs through **Redis + Celery** in production:
1. Ensure Redis is running (`docker compose up -d redis`).
2. Set `CELERY_ALWAYS_EAGER=false` in `.env`.
3. Start the worker:
   - **Linux**: `cd backend && .venv/bin/celery -A app.celery_app worker --loglevel=info`
   - **Windows**: `cd backend && .\.venv\Scripts\celery.exe -A app.celery_app worker --loglevel=info --pool=solo`

---

## Local vs. Online Database

The API picks its database at startup, in this order:

1. **`ONLINE_DATABASE_URL`** — a full connection string from a hosted provider (Supabase, Neon, Amazon RDS, Azure Database for PostgreSQL, ...). `postgres://` and `postgresql://` URLs are accepted and mapped to the installed `psycopg` driver.
2. **`DB_HOST` + `DB_USER` + `DB_PASSWORD` + `DB_NAME`** (plus optional `DB_PORT`, `DB_ENGINE`) — handy when the password has special characters, since nothing needs escaping. Setting only some of the four is treated as a configuration error.
3. Otherwise the **local `DATABASE_URL`** (the docker-compose PostgreSQL, or SQLite), exactly as before.

For online PostgreSQL the API adds `sslmode=require` (change with `DB_SSLMODE`, add a CA with `DB_SSL_ROOT_CERT`) and a `DB_CONNECT_TIMEOUT`, unless the URL already sets them, and uses a connection pool with `pool_pre_ping` and `DB_POOL_RECYCLE` (default 1800 s) so connections dropped by the provider are replaced. See the "Online database (optional)" section of `.env.example` for examples.

To move to an online database:
```bash
# in .env
ONLINE_DATABASE_URL=postgresql://<user>:<password>@<host>:5432/<dbname>
# create the schema there, then restart the API
cd backend && alembic upgrade head
```
Alembic uses the same resolved database as the app. With `AUTO_SEED_DEMO=true` the demo data is also seeded into the online database on first start, so turn it off for real data. MySQL is supported in the URL handling (`DB_ENGINE=mysql` or `mysql://`), but its driver is optional: `pip install PyMySQL` first. With Supabase, use the direct or **session pooler** connection string (port 5432); the transaction pooler (port 6543) can fail with prepared-statement errors under psycopg.

**Fallback rules**
- **Online credentials set but unreachable** → the API refuses to start with a clear error (password masked). It never falls back to a local database in this case, because writing to a local file would silently split your data.
- **No online credentials and the local server is unreachable** → in development (`LOCAL_DB_FALLBACK=true`, the default) the API logs a warning and uses the SQLite file `backend/local_veytrix.db`, so it runs out of the box without Docker. In production (`ENVIRONMENT=production`) the fallback is always off and the API fails instead.

The startup log shows which database is in use, e.g. `Database: mode=online backend=postgresql url=postgresql+psycopg://app:***@db.example.com:5432/erp`. Admins can see the same (mode, masked URL, server version, migration status, pool) at `GET /api/v1/system/database` (auditors read-only), and check credentials for another database with `POST /api/v1/system/database/test`. That test only opens one connection and runs `SELECT 1`: it never saves the credentials or switches the running app, and it is audit-logged without them.

---

## Demo Accounts (Password: `Veytrix2026!`)

In local development (`npm run dev`) the login screen also shows **1-click role switcher buttons** for instant testing. Production builds hide them unless you build with `VITE_DEMO_MODE=true`.

| Role | Email | Access Scope |
| :--- | :--- | :--- |
| `admin` | `admin@veytrix.local` | Complete system access + User/RBAC management |
| `billing_officer` | `billing@veytrix.local` | Tariffs, versioning, adjustments, estimated bills, async jobs |
| `field_technician` | `tech@veytrix.local` | Meters, readings, IoT telemetry, simulator, field work orders |
| `cashier` | `cashier@veytrix.local` | Payment recording, printable receipts, daily reconciliation |
| `auditor` | `auditor@veytrix.local` | Read-only view across all ledgers + immutable audit logs |
| `customer` | `elena.rostova@example.com` | Customer Self-Service Portal |

---

## SAP IS-U Integration

Veytrix can push its master and transaction data to **SAP IS-U / S/4HANA Utilities**. The
integration is **off by default** and, until real credentials are configured, runs a
deterministic **mock connector** that never touches the network.

**Enable it** in `.env` (all settings are documented in `.env.example`):

```bash
SAP_ISU_ENABLED=true
SAP_ISU_MODE=mock          # safe demo mode; switch to odata for a real system
# For SAP_ISU_MODE=odata also set:
SAP_ISU_BASE_URL=https://sap-gw.example.com:44300
SAP_ISU_CLIENT=100
SAP_ISU_USERNAME=...
SAP_ISU_PASSWORD=...
SAP_ISU_COMPANY_CODE=1000
SAP_ISU_DIVISION=01
```

If `odata` is selected but the URL or credentials are missing, the app falls back to the
mock connector and reports the reason at `GET /api/v1/sap-isu/status`. The password is
never returned by any endpoint; the status shows only the SAP host and whether
credentials are configured.

**How it works.** Creating a customer, connection, meter, meter reading, bill or payment
queues a job in an outbox (`sap_isu_sync_jobs`); a failure there never breaks the
original request. `POST /api/v1/sap-isu/sync-jobs/process` (or the Celery task
`veytrix.process_sap_isu_outbox`) pushes due jobs parent-first, retries failures with
exponential backoff (`pending` → `failed` → `dead` after `SAP_ISU_MAX_ATTEMPTS`), and
records the SAP keys in `sap_isu_object_links`. A job whose parent object does not exist
in SAP yet waits until it does. The OData connector uses basic auth, the `sap-client`
parameter and the X-CSRF-Token fetch-then-modify flow.

| Veytrix record | SAP IS-U objects |
| --- | --- |
| Customer | Business Partner (person/organisation) + Contract Account |
| Connection | Connection Object, Premise, Installation (rate category from the tariff), Contract (move-in/move-out dates) |
| Meter | Device with serial number and kWh register |
| Meter reading | Meter reading result (reason periodic / move-in / move-out / interim) |
| Bill | Billing / print document with line items |
| Payment | FI-CA payment document clearing the bill(s) |

> **Caveat:** field names follow common IS-U terms, but the exact OData services, entity
> sets and properties differ by SAP release and by what each customer exposes. Before
> going live, match them to the target system's `$metadata` (`SAP_ISU_SERVICE_PATH`,
> `SAP_ISU_ENTITY_SET_OVERRIDES`) and agree whether SAP or Veytrix is the billing master,
> so customers are not billed twice.

**IS-U style processes** (work whether SAP is on or off), under `/api/v1/sap-isu`:

- **Meter reading plausibility**: every new reading is compared with the expected
  consumption (average daily use x days since the last reading, tolerances
  `MR_PLAUSIBILITY_*`). Implausible readings are flagged, never blocked, listed at
  `GET /plausibility/implausible`, and approved or corrected with
  `POST /plausibility/{reading_id}/resolve`. They are held back from SAP until resolved.
- **Dunning**: `POST /dunning/run` assigns dunning levels to overdue bills (1 reminder,
  2 final notice, 3 disconnection request; thresholds `DUNNING_LEVEL*_DAYS`), writes one
  notice per bill and level, and at level 3 opens a disconnection work order unless one
  is already open. Notices of paid bills are marked cleared. List with `GET /dunning/notices`.
- **Move-in / move-out**: `POST /move-in` creates the new contract (connection) for a
  premise, installs a meter and records a move-in reading; `POST /move-out` records the
  final reading, creates the final bill (or marks it for final billing) and closes the
  connection. A vacated premise can be reused with `premise_connection_id`.

The **SAP IS-U** page (`frontend/src/pages/SapIsuPage.jsx`; add it to the navigation in `App.jsx`) shows the integration status,
queue, object links, dunning, plausibility review and move-in/move-out forms. Admins and
billing officers can act; auditors can view.

---

## Deploying to Production (Checklist)

Set `ENVIRONMENT=production` in `.env`. The API then **refuses to start** until these are safe:

- `JWT_SECRET_KEY` is a random value of 32+ characters (generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`). Anyone who knows the default dev secret can sign an admin token.
- `AUTO_SEED_DEMO=false`. The demo seed creates an account for every role with the published password above.
- `ALLOWED_ORIGINS` lists your real frontend origin(s).

Also recommended:
- Run the schema through Alembic (`alembic upgrade head`) rather than relying on the startup `create_all`.
- For a hosted database, set `ONLINE_DATABASE_URL` (or the `DB_*` fields) and keep `DB_SSLMODE=require` or stricter; see [Local vs. Online Database](#local-vs-online-database). The SQLite fallback is always off in production.
- Put the API behind a reverse proxy with TLS and a shared rate limiter (the built-in login throttle is per process).
- Restrict who can reach `/metrics` (it is unauthenticated by design for Prometheus scraping).
- Connect a real payment gateway before letting customers pay in the portal: today a portal payment is recorded as completed without any gateway confirmation.

---

## Testing & Scale Scripts

Run the automated backend test suite:
- **Linux**: `cd backend && .venv/bin/pytest -v`
- **Windows**: `cd backend && .\.venv\Scripts\pytest.exe -v`

Simulate 10,000 households & batch billing:
- **Linux**: `cd backend && .venv/bin/python scripts/seed_scale.py --count 10000 --generate-bills`
- **Windows**: `cd backend && .\.venv\Scripts\python.exe scripts\seed_scale.py --count 10000 --generate-bills`

Simulate live smart meter telemetry intervals + ML anomaly scan:
- **Linux**: `cd backend && .venv/bin/python scripts/simulate_smart_meters.py --hours 24 --inject-anomaly --scan-anomalies`
- **Windows**: `cd backend && .\.venv\Scripts\python.exe scripts\simulate_smart_meters.py --hours 24 --inject-anomaly --scan-anomalies`
