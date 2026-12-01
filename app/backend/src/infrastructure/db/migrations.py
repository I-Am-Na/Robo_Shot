"""시작할 때 기존 테이블에 빠진 열을 추가한다 (create_all은 이미 있는 테이블의 열을 추가하지 않는다).

Alembic을 쓰기 전까지의 간단한 방식이다. 열 추가만 하고, 바꾸거나 지우지는 않는다.
"""

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

# 테이블 -> [(열 이름, MySQL 열 정의)]
ADDED_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "robot_stop": [
        ("reset_at", "DATETIME NULL COMMENT '해제 후 로봇 reset 확인 일시'"),
    ],
    "robot_action": [
        ("dispensed_amount", "INT NULL COMMENT '모의 주유 금액(원)'"),
        ("dispensed_liters", "FLOAT NULL COMMENT '모의 주유량(L)'"),
    ],
}


def _ensure_active_lock(
    conn: Connection, table: str, active_where: str, partition: str | None, lock_value: str, comment: str, index: str
) -> list[str]:
    """table.active_lock 열과 UNIQUE 인덱스를 보장한다 (예전에 만들어진 테이블용).

    인덱스를 만들기 전에 값을 맞춘다: 진행 중 기록이 (partition 별로) 여러 건이면 가장 최근 1건만 남기고
    나머지는 끝난 것으로 정리한다 (예전 코드의 동시 요청으로 생긴 중복 → 남겨 두면 풀 수 없다).
    """
    insp = inspect(conn)
    if not insp.has_table(table):
        return []
    done: list[str] = []
    if "active_lock" not in {c["name"] for c in insp.get_columns(table)}:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN active_lock SMALLINT NULL COMMENT '{comment}'"))
        done.append(f"{table}.active_lock")
    insp = inspect(conn)
    has_unique = any(ix.get("unique") and ix.get("column_names") == ["active_lock"] for ix in insp.get_indexes(table)) or any(
        uc.get("column_names") == ["active_lock"] for uc in insp.get_unique_constraints(table)
    )
    if has_unique:
        return done
    group = f"GROUP BY {partition}" if partition else ""
    keep = [r[0] for r in conn.execute(text(f"SELECT MAX(id) FROM {table} WHERE {active_where} {group}"))]
    keep = [k for k in keep if k is not None]
    close = "status = 'released', released_at = NOW()" if table == "robot_stop" else "status = 'resolved', resolved_at = NOW()"
    if keep:
        ids = ",".join(str(int(k)) for k in keep)
        conn.execute(text(f"UPDATE {table} SET {close} WHERE {active_where} AND id NOT IN ({ids})"))
    conn.execute(text(f"UPDATE {table} SET active_lock = NULL"))
    if keep:
        conn.execute(text(f"UPDATE {table} SET active_lock = {lock_value} WHERE id IN ({ids})"))
    conn.execute(text(f"CREATE UNIQUE INDEX {index} ON {table} (active_lock)"))
    done.append(f"{table}.{index}")
    return done


def ensure_active_locks(conn: Connection) -> list[str]:
    """해제 전 긴급 정지 최대 1건, 라인마다 진행 중 관리자 호출 1건을 DB 가 보장하게 한다."""
    return _ensure_active_lock(
        conn, "robot_stop", "status IN ('requested', 'confirmed', 'failed')", None, "1",
        "해제 전이면 1, 해제되면 NULL (해제 전 정지 최대 1건 보장)", "uq_robot_stop_active_lock",
    ) + _ensure_active_lock(
        conn, "alert", "status IN ('open', 'acknowledged')", "line_num", "line_num",
        "진행 중이면 line_num, 끝나면 NULL (라인마다 진행 중 1건 보장)", "uq_alert_active_lock",
    )


def add_missing_columns(conn: Connection) -> list[str]:
    """빠진 열을 추가하고, 추가한 열 이름 목록을 돌려준다."""
    insp = inspect(conn)
    added: list[str] = []
    for table, columns in ADDED_COLUMNS.items():
        if not insp.has_table(table):
            continue
        existing = {c["name"] for c in insp.get_columns(table)}
        for name, ddl in columns:
            if name not in existing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                added.append(f"{table}.{name}")
                if (table, name) == ("robot_stop", "reset_at"):
                    # 이 열이 생기기 전에 해제된 정지는 이미 reset 된 것으로 본다 (새로 배포한 브리지가 옛 기록으로 reset 하지 않게)
                    conn.execute(text("UPDATE robot_stop SET reset_at = released_at WHERE status = 'released'"))
    return added
