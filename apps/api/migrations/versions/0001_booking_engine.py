"""The booking engine's tables, with the constraint that forbids double-booking.

Revision ID: 0001
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TABLES = (
    "audit_log",
    "booking_requests",
    "appointments",
    "customers",
    "availability_exceptions",
    "availability_rules",
    "provider_services",
    "services",
    "providers",
    "tenants",
)

# Every foreign key carries tenant_id, so a row cannot point into another tenant.
UPGRADE = (
    "CREATE EXTENSION IF NOT EXISTS btree_gist",
    """
    CREATE TABLE tenants (
      id         uuid PRIMARY KEY,
      name       text NOT NULL,
      time_zone  text NOT NULL,
      languages  text[] NOT NULL DEFAULT '{en}'
    )
    """,
    """
    CREATE TABLE providers (
      id         uuid PRIMARY KEY,
      tenant_id  uuid NOT NULL REFERENCES tenants (id),
      name       text NOT NULL,
      UNIQUE (tenant_id, id)
    )
    """,
    """
    CREATE TABLE services (
      id                uuid PRIMARY KEY,
      tenant_id         uuid NOT NULL REFERENCES tenants (id),
      name              text NOT NULL,
      duration_minutes  integer NOT NULL CHECK (duration_minutes > 0),
      buffer_minutes    integer NOT NULL DEFAULT 0 CHECK (buffer_minutes >= 0),
      step_minutes      integer NOT NULL DEFAULT 15 CHECK (step_minutes > 0),
      UNIQUE (tenant_id, id)
    )
    """,
    """
    CREATE TABLE provider_services (
      tenant_id    uuid NOT NULL,
      provider_id  uuid NOT NULL,
      service_id   uuid NOT NULL,
      PRIMARY KEY (tenant_id, provider_id, service_id),
      FOREIGN KEY (tenant_id, provider_id) REFERENCES providers (tenant_id, id),
      FOREIGN KEY (tenant_id, service_id) REFERENCES services (tenant_id, id)
    )
    """,
    """
    CREATE TABLE availability_rules (
      id           uuid PRIMARY KEY,
      tenant_id    uuid NOT NULL,
      provider_id  uuid NOT NULL,
      rrule        text NOT NULL,
      first_day    date NOT NULL,
      last_day     date,
      opens        time NOT NULL,
      closes       time NOT NULL,
      CHECK (opens < closes),
      CHECK (last_day >= first_day),
      FOREIGN KEY (tenant_id, provider_id) REFERENCES providers (tenant_id, id)
    )
    """,
    "CREATE INDEX ON availability_rules (tenant_id, provider_id)",
    """
    CREATE TABLE availability_exceptions (
      id           uuid PRIMARY KEY,
      tenant_id    uuid NOT NULL,
      provider_id  uuid NOT NULL,
      day          date NOT NULL,
      kind         text NOT NULL CHECK (kind IN ('closed', 'open')),
      starts       time,
      ends         time,
      CHECK ((starts IS NULL) = (ends IS NULL)),
      CHECK (starts < ends),
      CHECK (kind = 'closed' OR starts IS NOT NULL),
      FOREIGN KEY (tenant_id, provider_id) REFERENCES providers (tenant_id, id)
    )
    """,
    "CREATE INDEX ON availability_exceptions (tenant_id, provider_id, day)",
    """
    CREATE TABLE customers (
      id             uuid PRIMARY KEY,
      tenant_id      uuid NOT NULL REFERENCES tenants (id),
      name           text NOT NULL,
      phone          text NOT NULL,
      date_of_birth  date,
      UNIQUE (tenant_id, id)
    )
    """,
    # during:  what the customer is told.
    # blocked: during plus the service's buffer. This is what may not overlap.
    """
    CREATE TABLE appointments (
      id               uuid PRIMARY KEY,
      tenant_id        uuid NOT NULL REFERENCES tenants (id),
      provider_id      uuid NOT NULL,
      service_id       uuid NOT NULL,
      customer_id      uuid,
      during           tstzrange NOT NULL,
      blocked          tstzrange NOT NULL,
      status           text NOT NULL CHECK (status IN
                         ('held', 'confirmed', 'cancelled', 'expired', 'completed', 'no_show')),
      hold_expires_at  timestamptz,
      created_via      text NOT NULL CHECK (created_via IN ('voice', 'staff', 'api')),
      created_at       timestamptz NOT NULL DEFAULT now(),
      UNIQUE (tenant_id, id),
      FOREIGN KEY (tenant_id, provider_id, service_id)
        REFERENCES provider_services (tenant_id, provider_id, service_id),
      FOREIGN KEY (tenant_id, customer_id) REFERENCES customers (tenant_id, id),
      CONSTRAINT a_hold_has_an_expiry CHECK ((status = 'held') = (hold_expires_at IS NOT NULL)),
      CONSTRAINT a_booking_has_a_customer
        CHECK (status NOT IN ('confirmed', 'completed', 'no_show') OR customer_id IS NOT NULL),
      CONSTRAINT spans_are_half_open CHECK (
        NOT isempty(during) AND lower_inc(during) AND NOT upper_inc(during)
        AND lower_inc(blocked) AND NOT upper_inc(blocked)
        AND NOT lower_inf(during) AND NOT upper_inf(blocked)
        AND lower(during) = lower(blocked) AND upper(during) <= upper(blocked)
      ),
      CONSTRAINT no_double_booking EXCLUDE USING gist (
        provider_id WITH =,
        blocked     WITH &&
      ) WHERE (status IN ('held', 'confirmed'))
    )
    """,
    "CREATE INDEX ON appointments (tenant_id, customer_id)",
    # One row per request that changed something. The foreign key waits for commit,
    # because the key is claimed before the appointment exists.
    """
    CREATE TABLE booking_requests (
      tenant_id        uuid NOT NULL REFERENCES tenants (id),
      idempotency_key  text NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 200),
      fingerprint      text NOT NULL,
      appointment_id   uuid NOT NULL,
      created_at       timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (tenant_id, idempotency_key),
      FOREIGN KEY (tenant_id, appointment_id) REFERENCES appointments (tenant_id, id)
        DEFERRABLE INITIALLY DEFERRED
    )
    """,
    """
    CREATE TABLE audit_log (
      id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      tenant_id       uuid NOT NULL,
      appointment_id  uuid NOT NULL,
      action          text NOT NULL CHECK (action IN
                        ('held', 'confirmed', 'rescheduled', 'cancelled', 'expired')),
      provider_id     uuid NOT NULL,
      during          tstzrange NOT NULL,
      at              timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, appointment_id) REFERENCES appointments (tenant_id, id)
    )
    """,
    "CREATE INDEX ON audit_log (tenant_id, appointment_id, id)",
    """
    CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
    END
    $$
    """,
    """
    CREATE TRIGGER audit_log_is_append_only BEFORE UPDATE OR DELETE ON audit_log
      FOR EACH ROW EXECUTE FUNCTION refuse_change()
    """,
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION refuse_change()")
    # btree_gist stays: another schema in the same database may use it.
