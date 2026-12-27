"""Isolate receivables for non-owner PostgreSQL application roles."""
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

DIRECT = (
    "buyers", "invoices", "documents", "payments", "payment_allocations",
    "payment_allocation_reversals", "recovery_cases", "jobs", "events",
    "ap_portal_connections", "ap_workflows", "buyer_mail", "buyer_portal_updates",
    "buyer_payment_settings", "buyer_payment_requests", "collections_policies",
    "collections_communications", "collections_promises", "collections_cases",
    "collections_tasks", "collections_sandbox_delivery", "recovery_disputes", "voice_sessions",
)
CHILDREN = {
    "invoice_items": ("invoices", "invoice_id"),
    "outbox_deliveries": ("events", "event_id"),
    "processed_events": ("events", "event_id"),
    "ap_agent_runs": ("ap_workflows", "workflow_id"),
    "ap_approvals": ("ap_workflows", "workflow_id"),
    "ap_operations": ("ap_approvals", "approval_id"),
    "ap_test_submissions": ("ap_workflows", "workflow_id"),
    "ap_disputes": ("ap_workflows", "workflow_id"),
    "buyer_portal_replies": ("buyer_mail", "message_id"),
    "buyer_payment_evidence": ("buyer_payment_requests", "request_id"),
    **{name: ("recovery_disputes", "case_id") for name in (
        "recovery_dispute_sources", "recovery_evidence", "recovery_evidence_requests",
        "recovery_runs", "recovery_approvals", "recovery_dispute_events",
    )},
}


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    rules = dict.fromkeys(DIRECT, "organization_id = current_setting('payrecover.workspace', true)")
    for table, (parent, foreign_key) in CHILDREN.items():
        rules[table] = f"EXISTS (SELECT 1 FROM {parent} p WHERE p.id = {table}.{foreign_key})"
    for table in ("checkpoints", "checkpoint_writes", "checkpoint_blobs"):
        rules[table] = "split_part(thread_id, ':', 1) = NULLIF(current_setting('payrecover.workspace', true), '')"
    for table, rule in rules.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY workspace_boundary ON {table} USING ({rule}) WITH CHECK ({rule})")
    op.execute("""CREATE POLICY buyer_account_list ON buyers FOR SELECT USING (
        EXISTS (SELECT 1 FROM buyer_portal_access a WHERE a.buyer_id = buyers.id
                AND a.user_id = current_setting('payrecover.portal_user', true)))""")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP POLICY buyer_account_list ON buyers")
    for table in (*DIRECT, *CHILDREN, "checkpoints", "checkpoint_writes", "checkpoint_blobs"):
        op.execute(f"DROP POLICY workspace_boundary ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
