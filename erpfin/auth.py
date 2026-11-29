from .errors import PermissionDenied

EVERYONE = {"buyer", "accountant", "finance_head", "auditor"}
FINANCE = {"accountant", "finance_head", "auditor"}

# Must match the permission table in docs/design.md 2.1.
PERMISSIONS = {
    "account.view": EVERYONE,
    "po.view": EVERYONE,
    "po.create": {"buyer"},
    "po.invoice": {"accountant"},
    "po.attest": {"buyer"},
    "po.propose": {"accountant"},
    "po.approve": {"finance_head"},
    "entry.add": {"accountant"},
    "entry.view": FINANCE,
    "report.view": FINANCE,
    "audit.view": {"auditor"},
}


def require(conn, user: str, action: str) -> None:
    row = conn.execute("SELECT role FROM users WHERE name = ?", (user,)).fetchone()
    if row is None:
        raise PermissionDenied(f"Unknown user: {user!r}")
    if row["role"] not in PERMISSIONS[action]:
        raise PermissionDenied(f"Role {row['role']!r} may not do {action!r}")
