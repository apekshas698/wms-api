# Warehouse Management System — API

Django REST Framework backend for the 5×5 warehouse (A1 = transfer point, 24 storage locations).
The main project documentation (overview, design decisions, AI usage, test results) lives in the
**UI repository**: `README.md`, `DESIGN.md`, `AI_USAGE.md`.

- UI repository: `https://github.com/apekshas698/wms-ui`
- Hosted API: `https://wms-api-eh76.onrender.com` (health: `https://wms-api-eh76.onrender.com/health/`)

## Runtime

| | Version |
|---|---|
| Python | **3.9 – 3.12** (developed and tested on 3.9.6; Django 4.2 LTS supports 3.8–3.12) |
| Django / DRF | 4.2 LTS / 3.15 |
| Database | SQLite locally (`SQLITE_PATH`), PostgreSQL when `DATABASE_URL` is set |

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Demo account credentials (choose your own disposable values; 12+ chars, no spaces)
export EVAL_ADMIN_USERNAME=demo_admin        EVAL_ADMIN_PASSWORD='<pick-one>'
export EVAL_AUDITOR_USERNAME=demo_auditor    EVAL_AUDITOR_PASSWORD='<pick-one>'
export EVAL_TECHNICIAN_USERNAME=demo_technician EVAL_TECHNICIAN_PASSWORD='<pick-one>'
export SQLITE_PATH=./db.sqlite3              # optional, this is the default

python manage.py migrate --noinput
python manage.py seed_demo                   # idempotent - safe to run repeatedly
python manage.py runserver 127.0.0.1:8000 --noreload
```

Or copy `.env.example` to `.env`, fill it in and run `set -a; source .env; set +a`.

`evaluation.json` tells the evaluator to run `python manage.py seed_demo` after migrations and to
wait for `GET /health/` (no authentication; returns 200 once the database is reachable).

### What `seed_demo` does

Runs in one transaction and never deletes anything.

1. Creates the 25 locations (A1–E5) and shuttle `SH-01` if missing.
2. For each role, creates **or updates** the account named by `EVAL_<ROLE>_USERNAME`
   (default `demo_<role>`): sets the role, re-activates it and sets the password from
   `EVAL_<ROLE>_PASSWORD`. If a password variable is missing, an existing account keeps its
   password and a new account is **not** created — there is no default password.
3. Generates 7 days of reproducible sample history **only if the pallet table is empty**, so it
   never mixes with real data. Fixed random seed → same layout on every fresh database.
   Day values (end of day, oldest first): 12, 15, 13, 17, 19, 15; today starts at 15.

There is no destructive reset command. To start over locally, point `SQLITE_PATH` at a new file
(or delete your own local SQLite file) and run `migrate` + `seed_demo` again.

## Tests

```bash
python manage.py test        # 12 tests: operations, conflicts, permissions, seed idempotency, history
```

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `SQLITE_PATH` | `./db.sqlite3` | SQLite file (used when `DATABASE_URL` is unset) |
| `DATABASE_URL` | — | Postgres URL for hosting (takes precedence over SQLite) |
| `DJANGO_DEBUG` | `true` | Must be `false` when hosted |
| `DJANGO_SECRET_KEY` | dev key when debug | **Required** when `DJANGO_DEBUG=false` |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Comma-separated |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | UI origin(s), comma-separated |
| `WAREHOUSE_TIME_ZONE` | `Asia/Kolkata` | Defines calendar days for the history chart |
| `EVAL_{ADMIN,AUDITOR,TECHNICIAN}_{USERNAME,PASSWORD}` | — | Demo accounts for `seed_demo` |

## API overview

All endpoints except login and health need `Authorization: Token <token>`.
Errors are always JSON: `{"detail": "...", "code": "...", "errors"?: {field: [..]}}`.

| Method & path | Roles | Notes |
|---|---|---|
| `GET /health/` | public | readiness probe |
| `POST /api/auth/login/` | public | `{username, password}` → `{token, user}` |
| `POST /api/auth/logout/` | any | revokes the token |
| `GET /api/auth/me/` | any | current user |
| `GET /api/warehouse/map/` | any | all 25 cells + summary (polled by the UI) |
| `GET /api/pallets/?status=in_stock\|unloaded\|all&search=` | any | |
| `GET /api/pallets/<id>/` | any | includes movement history |
| `GET /api/movements/?limit=` | any | latest stock movements |
| `GET /api/shuttle/` | any | identifier, status, battery |
| `POST /api/operations/load/` | technician, admin | `{pallet_number, barcode, product_name, quantity, location}` |
| `POST /api/operations/unload/` | technician, admin | `{location, pallet_id?}` |
| `GET /api/dashboard/` | auditor, admin | counts, 7-day history, breakdowns |
| `GET/POST /api/users/` | admin | list / create auditor or technician |
| `PATCH /api/users/<id>/` | admin | `{role?, is_active?}` |
| `POST /api/users/<id>/set-password/` | admin | `{password}` |

Conflict codes (HTTP 409): `location_occupied`, `location_empty`, `duplicate_pallet_number`,
`duplicate_barcode`, `pallet_changed`, `shuttle_unavailable`, `concurrent_update`.

## Local vs hosted differences

| | Local / evaluation | Hosted |
|---|---|---|
| Database | SQLite file at `SQLITE_PATH` | Neon PostgreSQL (`DATABASE_URL`), persistent |
| Server | `runserver` | gunicorn on Render free tier (sleeps after ~15 min idle; first request can take ~30–60 s) |
| Debug | on | off; `DJANGO_SECRET_KEY` required; secure cookies |
| Locking | SQLite database write lock | Postgres row lock on the shuttle row |
| Seeding | evaluator runs `seed_demo` | `seed_demo` runs in the Render build with hosted passwords from Render secrets |

## Deployment (Render + Neon, free)

1. Create a free Neon Postgres database; copy its connection string.
2. On Render, create a Web Service from this repo (or use `render.yaml`). Set the secret env vars:
   `DATABASE_URL`, `DJANGO_ALLOWED_HOSTS=<service>.onrender.com`,
   `CORS_ALLOWED_ORIGINS=https://<ui>.vercel.app`, and the three `EVAL_*_PASSWORD` values.
3. The build runs `migrate` and `seed_demo`, so the hosted demo accounts exist after the first deploy.
