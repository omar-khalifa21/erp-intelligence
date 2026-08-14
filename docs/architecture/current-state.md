# Current-system audit

Date: 2026-08-14

## Supplied assets

The workspace contained only `AGENTS.md`. It had no Git history, Flutter or
Dart files, FastAPI/Python source, TypeScript administration UI, dependency
lockfiles, PostgreSQL/SQLite schemas, Alembic migrations, deployment manifests,
branch workflow documentation, tests, fixtures, credentials, or backups.

No current table, API, offline behavior, role mapping, report, or deployment
can be validated from the supplied materials. The kitchen/two-shop context is
treated as the requested target, not as a verified description of a live
system.

## Local development baseline

The host provides Python 3.13.12 and Pydantic 2.10.4. SQLite is available via
the standard library. The repository will use isolated temporary SQLite files
and synthetic identifiers. It will not connect to or migrate any external
database.

## Compatibility boundary

Future integration must occur through adapters:

- a POS command adapter that calls the existing transaction boundary;
- an outbox migration added to the existing branch database;
- a central ingestion adapter behind the existing authentication layer;
- shadow projections that do not replace current authoritative reports;
- a status/reconciliation surface added to an existing administration UI when
  one is supplied.

No current application will be rewritten based on assumptions.

