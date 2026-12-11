# VIMAS Troubleshooting Guide

> A living document for tracking problems encountered during VIMAS development
> and deployment, along with their root causes and fixes.
>
> **To add a new entry:** copy the [template](#template-for-new-entries) at the
> bottom of this file and fill in the details.

---

## Table of Contents

| # | Error | Category | Date |
|---|-------|----------|------|
| 1 | [`ModuleNotFoundError: No module named 'alembic'`](#1-modulenotfounderror-no-module-named-alembic) | Python / venv | 2026-11-26 |

---

## Resolved Issues

### 1. `ModuleNotFoundError: No module named 'alembic'`

| Field | Detail |
|-------|--------|
| **Date** | 2026-11-26 |
| **Category** | Python / Virtual Environment |
| **Script** | `scripts/start_linux.sh` |
| **Severity** | Blocking — application cannot start |

#### Symptom

Running `./scripts/start_linux.sh` fails immediately with:

```
Traceback (most recent call last):
  File "/home/sadickgalole/VIMAS/.venv/bin/alembic", line 3, in <module>
    from alembic.config import main
ModuleNotFoundError: No module named 'alembic'
```

#### Root Cause

**Two compounding issues were found:**

1. **Python version upgrade broke the virtual environment.**
   The `.venv` was originally created with **Python 3.14** (`pyvenv.cfg` showed
   `executable = /usr/bin/python3.14`). After a Fedora system update, the system
   `python3` symlink changed to **Python 3.15.2**, but `python3.14` was removed.
   The venv's `bin/python3 -> /usr/bin/python3` symlink now pointed to the wrong
   interpreter, so Python 3.15 could not find packages installed under
   `lib/python3.14/site-packages/`.

2. **Stale pip version could not resolve dependencies for Python 3.15.**
   The default `pip` bundled with the new Python 3.15 venv (pip 26.1.2) could not
   find compatible wheels for some packages (e.g., SQLAlchemy). Upgrading pip to
   26.3+ was required before installing dependencies.

3. **SQLAlchemy version constraint too restrictive.**
   `requirements.txt` specified `sqlalchemy>=2.0,<2.1`, but no SQLAlchemy 2.0.x
   release had a wheel compiled for Python 3.15. The constraint needed to be
   widened to `sqlalchemy>=2.0,<3` to allow SQLAlchemy 2.1.x (e.g. `2.1.9`, which
   supports Python 3.15).

4. **PyPI network timeouts during installation.**
   On slower connections, `pip` with its default 15s timeout can fail mid-install
   with `No matching distribution found ... (from versions: none)` or
   `incomplete-download`, leaving `.venv` without `alembic` (causing
   `./start_linux.sh: line 7: alembic: command not found`). Passing
   `--timeout 60 --retries 15` avoids this.

#### Fix Applied

**Step 1 — Widen the SQLAlchemy version constraint:**

In [`backend/requirements.txt`](../backend/requirements.txt) (line 3):
```diff
- sqlalchemy>=2.0,<2.1
+ sqlalchemy>=2.0,<3
```

In [`backend/pyproject.toml`](../backend/pyproject.toml) (line 11):
```diff
- "sqlalchemy>=2.0,<2.1"
+ "sqlalchemy>=2.0,<3"
```

**Step 2 — Recreate the virtual environment and install dependencies:**

```bash
cd ~/VIMAS
rm -rf .venv
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install --timeout 60 --retries 15 -r backend/requirements.txt
```

**Step 3 — Verify:**

```bash
.venv/bin/python -c "import alembic, fastapi, uvicorn, sqlalchemy, pydantic; print('ALL OK')"
.venv/bin/alembic --version
```

#### Prevention

- After any **system Python upgrade** (e.g., `dnf upgrade`), always recreate the
  venv:
  ```bash
  rm -rf .venv && python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r backend/requirements.txt
  ```
- **Always upgrade pip** immediately after creating a new venv before installing
  packages.
- Keep version upper bounds **reasonably wide** (e.g., `<3` instead of `<2.1`)
  so that minor releases with new Python support are not excluded.
- Consider pinning exact versions in a `requirements.lock` file for
  reproducibility, generated from the loose constraints.

#### Related Files

- [`scripts/start_linux.sh`](../scripts/start_linux.sh)
- [`scripts/setup_linux.sh`](../scripts/setup_linux.sh)
- [`backend/requirements.txt`](../backend/requirements.txt)
- [`backend/pyproject.toml`](../backend/pyproject.toml)

---

<!-- ============================================================ -->
<!-- ADD NEW ISSUES ABOVE THIS LINE, BELOW THE LAST RESOLVED ISSUE -->
<!-- ============================================================ -->

## Template for New Entries

> Copy everything between the `---` lines below, paste it **above** this
> template section, increment the issue number, and fill in the placeholders.

---

<!--
### N. `<Short error message or title>`

| Field | Detail |
|-------|--------|
| **Date** | YYYY-MM-DD |
| **Category** | e.g., Python / Docker / Database / Frontend / Networking |
| **Script** | e.g., `scripts/start_linux.sh` |
| **Severity** | Blocking / Major / Minor / Cosmetic |

#### Symptom

Describe what the user sees (error message, unexpected behavior, etc.).

```
Paste the full error traceback or log snippet here.
```

#### Root Cause

Explain **why** the error happens. Be specific — mention versions, paths,
configuration values, etc.

#### Fix Applied

Show the exact commands and/or file changes that resolved the issue.

```bash
# Commands
```

```diff
- old line
+ new line
```

#### Prevention

How to avoid this problem in the future.

#### Related Files

- [`path/to/file`](../path/to/file)
-->

---

## Quick Diagnostic Commands

Useful one-liners for debugging common VIMAS issues:

```bash
# Check which Python the venv is using
.venv/bin/python --version
cat .venv/pyvenv.cfg

# Check if all required packages are installed
.venv/bin/pip list

# Verify core imports
.venv/bin/python -c "import alembic, fastapi, uvicorn, sqlalchemy, pydantic, psycopg, cv2, psutil; print('ALL OK')"

# Check alembic CLI
.venv/bin/alembic --version

# Check if the venv Python matches the system Python
python3 --version && .venv/bin/python --version

# Check database connectivity (requires .env to be configured)
cd backend && ../.venv/bin/python -c "from app.core.config import settings; print(settings.DATABASE_URL)"

# Full environment check
.venv/bin/python scripts/check_environment.py
```
