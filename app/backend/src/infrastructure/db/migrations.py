"""시작할 때 기존 테이블에 빠진 열을 추가한다 (create_all은 이미 있는 테이블의 열을 추가하지 않는다).

Alembic을 쓰기 전까지의 간단한 방식이다. 열 추가만 하고, 바꾸거나 지우지는 않는다.
"""

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

# 테이블 -> [(열 이름, MySQL 열 정의)]
ADDED_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "robot_stop": [
        ("reset_pending", "BOOLEAN NOT NULL DEFAULT 0"),
        ("active_slot", "SMALLINT GENERATED ALWAYS AS (CASE WHEN status IN ('requested','confirmed','failed') THEN 1 END) VIRTUAL UNIQUE"),
    ],
    "alert": [
        ("active_line", "SMALLINT GENERATED ALWAYS AS (CASE WHEN status IN ('open','acknowledged') THEN line_num END) VIRTUAL UNIQUE"),
    ],
    "robot_action": [
        ("dispensed_amount", "INT NULL COMMENT '모의 주유 금액(원)'"),
        ("dispensed_liters", "FLOAT NULL COMMENT '모의 주유량(L)'"),
    ],
}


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
    return added
