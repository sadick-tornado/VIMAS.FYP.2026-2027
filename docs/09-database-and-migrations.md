# Database and migrations

PostgreSQL is the default primary database via `DATABASE_URL`. Compose supplies a local PostgreSQL container; Docker is optional if native PostgreSQL is installed. SQLAlchemy 2.x entities are in `backend/app/database/models.py`: users, sites, cameras, models, rules, zones, events, settings, and audit records. Media binaries stay in `data/`; SQL stores file references and metadata.

Alembic is the schema authority. From `backend/`, run `alembic upgrade head`, inspect with `alembic current`, and create future revisions using `alembic revision --autogenerate -m "describe change"`, then review generated operations before applying. Never rewrite a revision already applied to shared data. The first revision should be a full initial schema migration. Tests may set `DATABASE_URL=sqlite:///...` for isolated API/unit runs; this does not change the configured PostgreSQL default.

Back up database and media together for a consistent recovery point:

```bash
pg_dump --format=custom --file=vimas-backup.dump vimas
pg_restore --dbname=vimas --clean vimas-backup.dump
```

Update database name/user as needed. Keep backups encrypted and access-controlled because event metadata and video evidence may contain sensitive information. Do a restore test before relying on backups.
