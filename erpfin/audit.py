import json
from datetime import datetime, timezone

from . import auth


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record(conn, user: str, action: str, entity: str, entity_id: int, detail: dict) -> None:
    # No transaction of its own: it runs inside the caller's transaction,
    # so the change and its audit record are saved or rolled back together.
    conn.execute(
        "INSERT INTO audit_log (ts, user, action, entity, entity_id, detail)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (utc_now(), user, action, entity, entity_id,
         json.dumps(detail, ensure_ascii=False, sort_keys=True)),
    )


def list_log(conn, user: str, entity: str | None = None, entity_id: int | None = None) -> list:
    auth.require(conn, user, "audit.view")
    conditions, params = [], []
    if entity is not None:
        conditions.append("entity = ?")
        params.append(entity)
    if entity_id is not None:
        conditions.append("entity_id = ?")
        params.append(entity_id)
    sql = "SELECT * FROM audit_log"
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    return conn.execute(sql + " ORDER BY id", params).fetchall()
