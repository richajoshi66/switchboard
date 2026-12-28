"""Calls: who is on the line, what they have proved, and what was said and done.

Revision ID: 0002
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

UPGRADE = (
    """
    CREATE TABLE calls (
      id                    uuid PRIMARY KEY,
      tenant_id             uuid NOT NULL REFERENCES tenants (id),
      language              text NOT NULL CHECK (language IN ('en', 'hi')),
      started_at            timestamptz NOT NULL,
      ended_at              timestamptz,
      outcome               text,
      identity_attempts     integer NOT NULL DEFAULT 0,
      verified_customer_id  uuid,
      UNIQUE (tenant_id, id),
      FOREIGN KEY (tenant_id, verified_customer_id) REFERENCES customers (tenant_id, id)
    )
    """,
    "ALTER TABLE appointments ADD COLUMN call_id uuid",
    """
    ALTER TABLE appointments ADD FOREIGN KEY (tenant_id, call_id)
      REFERENCES calls (tenant_id, id)
    """,
    """
    CREATE TABLE call_events (
      id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      tenant_id  uuid NOT NULL,
      call_id    uuid NOT NULL,
      kind       text NOT NULL CHECK (kind IN ('caller', 'agent', 'tool', 'timing')),
      body       jsonb NOT NULL,
      at         timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, call_id) REFERENCES calls (tenant_id, id)
    )
    """,
    "CREATE INDEX ON call_events (tenant_id, call_id, id)",
    """
    CREATE TABLE handoffs (
      id         uuid PRIMARY KEY,
      tenant_id  uuid NOT NULL,
      call_id    uuid NOT NULL UNIQUE,
      reason     text NOT NULL CHECK (reason IN
                   ('asked', 'emergency', 'identity', 'repeated_failure', 'other')),
      summary    text NOT NULL,
      at         timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, call_id) REFERENCES calls (tenant_id, id)
    )
    """,
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE handoffs")
    op.execute("DROP TABLE call_events")
    op.execute("ALTER TABLE appointments DROP COLUMN call_id")
    op.execute("DROP TABLE calls")
