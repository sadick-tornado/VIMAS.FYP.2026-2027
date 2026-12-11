# Backup and maintenance

A recoverable system backup consists of a PostgreSQL dump plus the relevant `data/recordings`, `data/snapshots`, `data/uploads` (if needed), and model weights. Keep `.env` separately in a secure secret manager; do not put credentials in an unprotected archive. Schedule coordinated backups while monitoring is stopped or use a snapshot strategy that preserves matching DB/filesystem state.

Example PostgreSQL backup/restore:

```bash
pg_dump --format=custom --file=vimas-backup.dump vimas
pg_restore --dbname=vimas --clean vimas-backup.dump
```

After restoring, run Alembic `upgrade head` if appropriate, verify model paths, and test evidence references. Restore to a separate database first when possible. The application currently stores analysis-job state in memory and those transient jobs do not survive restart.

`RETENTION_DAYS` is a configuration field, but automatic retention cleanup is not implemented in this version. Do not assume expired evidence is automatically removed; manage storage according to organizational policy and verify backups before deleting files. Monitor free disk space, database connectivity, camera disconnects, model load failures, and logs under `data/logs/`. Before upgrades, back up database and evidence, review migrations, and run unit/frontend tests.
