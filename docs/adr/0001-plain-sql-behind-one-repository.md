# 1. Plain SQL behind one repository module

Date: 2026-12-28. Status: accepted.

## Context

The engine's correctness depends on which rows are locked, in what order, and what each statement sees. A reader must be able to check that from the code.

## Options considered

1. **SQLAlchemy ORM.** Less SQL. But the session caches objects, so a row read again after waiting for a lock can come back stale unless every read asks for a refresh, and the moment of each flush is implicit.
2. **SQLAlchemy Core expressions.** Explicit, but range operators, locking clauses and exclusion constraints read worse than the SQL they produce.
3. **SQL text over SQLAlchemy's async engine**, in one module.

## Decision

Option 3. `repository.py` holds the SQL and is the only module that may write `appointments`, which `check_architecture.py` enforces. Migrations are plain SQL too. SQLAlchemy still provides the pool, transactions and parameter binding.

## Consequences

- mypy cannot check the SQL. The tests run every statement against a real PostgreSQL.
- The one-writer check reads string literals. SQL assembled from pieces could get past it; the constraint would still hold.
