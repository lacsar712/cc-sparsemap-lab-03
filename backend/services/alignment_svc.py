# -*- coding: utf-8 -*-
"""对齐粒度策略与打洞运行锁（PUN-RUN）。

粒度策略是全台唯一的正式口径，落库不缓存：
- 任一打洞记录处于「运行中」即构成运行锁，锁态随 SQLite 持久化，
  不停服热修或进程重启后闸门依旧有效（停机改参不予认账）。
- 运行锁期间正式粒度只读：改参请求一律拒绝，前端冻结输入只是表象，
  真正的闸门在这一层。
- 改参带版本号做乐观并发控制：两名值班员在不同终端同时改粒度时，
  后提交的一方因版本落后而失败，正式边值不会被互相覆盖。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from db import audit, connect, now_iso
from services.map_core import EXTENT_GRAIN as DEFAULT_EXTENT_GRAIN
from services.map_core import PUNCH_GRAIN as DEFAULT_PUNCH_GRAIN
from services.policy import GRAIN_MAX, GRAIN_MIN, PUNCH_RUNNING, validate_status


class LockError(ValueError):
    """运行锁/版本冲突等被闸门拒绝的写操作。HTTP 层映射为 409。"""

    def __init__(self, reason: str, code: str = "locked"):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def _grain(value: Any, name: str) -> int:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        raise ValueError(name + "不能为空")
    if isinstance(value, bool):
        raise ValueError(name + "不是整数")
    try:
        if isinstance(value, float):
            if not value.is_integer():
                raise ValueError(name + "须为整数扇区")
            n = int(value)
        else:
            n = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(name + "无法解析")
    if n < GRAIN_MIN or n > GRAIN_MAX:
        raise ValueError(name + "须在" + str(GRAIN_MIN) + "到" + str(GRAIN_MAX) + "扇区之间")
    return n


def ensure_policy_row(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT id FROM alignment_policy WHERE id=1").fetchone()
    if row:
        return
    ts = now_iso()
    conn.execute(
        "INSERT INTO alignment_policy(id, extent_grain, punch_grain, revision, locked_by, "
        "updated_at, updated_by, created_at) VALUES (1,?,?,?,?,?,?,?)",
        (
            DEFAULT_EXTENT_GRAIN,
            DEFAULT_PUNCH_GRAIN,
            0,
            None,
            ts,
            "seeder",
            ts,
        ),
    )


def _read_row(conn: sqlite3.Connection) -> sqlite3.Row:
    ensure_policy_row(conn)
    row = conn.execute("SELECT * FROM alignment_policy WHERE id=1").fetchone()
    if not row:  # pragma: no cover - ensure_policy_row 已保证
        raise LockError("对齐策略不存在")
    return row


def current_grains() -> dict[str, int]:
    """正式对齐粒度。每次实时读库，热修通道下改完立即生效。"""
    with connect() as conn:
        row = _read_row(conn)
    return {"extent_grain": int(row["extent_grain"]), "punch_grain": int(row["punch_grain"])}


def extent_grain() -> int:
    return current_grains()["extent_grain"]


def punch_grain() -> int:
    return current_grains()["punch_grain"]


def running_punches(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, punch_code, ext_code, hole_lba, hole_len, status, actor, updated_at "
        "FROM punch_hole WHERE status=? ORDER BY id",
        (PUNCH_RUNNING,),
    ).fetchall()
    return [dict(r) for r in rows]


def lock_state() -> dict[str, Any]:
    """运行锁状态与打洞流水进度。锁态来自库表，重启不丢。"""
    with connect() as conn:
        running = running_punches(conn)
        total = conn.execute("SELECT COUNT(*) AS c FROM punch_hole").fetchone()["c"]
        row = _read_row(conn)
    done = max(0, int(total) - len(running))
    pct = 0 if not total else round(done * 100 / int(total), 2)
    locked = bool(running)
    return {
        "locked": locked,
        "run_code": "PUN-RUN" if locked else "",
        "status": PUNCH_RUNNING if locked else "未运行",
        "running_count": len(running),
        "running": running,
        "total_punches": int(total),
        "closed_punches": done,
        "progress_pct": pct,
        "frozen_extent_grain": int(row["extent_grain"]),
        "frozen_punch_grain": int(row["punch_grain"]),
        "revision": int(row["revision"]),
        "locked_by": row["locked_by"],
        "lock_reason": ("打洞回收流水 PUN-RUN 仍在推进，对齐粒度已冻结，闭洞前禁止改参" if locked else ""),
    }


def policy_bundle() -> dict[str, Any]:
    with connect() as conn:
        row = _read_row(conn)
    state = lock_state()
    return {
        "extent_grain": int(row["extent_grain"]),
        "punch_grain": int(row["punch_grain"]),
        "revision": int(row["revision"]),
        "updated_at": row["updated_at"],
        "updated_by": row["updated_by"],
        "grain_min": GRAIN_MIN,
        "grain_max": GRAIN_MAX,
        "run_lock": state,
        "can_change": not state["locked"],
        "change_reject_reason": state["lock_reason"],
    }


def _existing_rows_align(
    conn: sqlite3.Connection, old_ext: int, old_pun: int, new_ext: int, new_pun: int
) -> str:
    """改刻度前先对账：旧粒度下合格的行在新粒度下必须仍对齐，
    活改影子粒度不得当正式，账实对不齐即拒绝。
    旧粒度下本就未对齐的脏行（如已标记「未对齐」的历史行）不算回归，
    它们在升正闸门里本就被挡住。"""
    for r in conn.execute("SELECT ext_code, start_lba, length_sec FROM extent_alloc").fetchall():
        start, length = int(r["start_lba"]), int(r["length_sec"])
        was_ok = start % old_ext == 0 and length % old_ext == 0
        now_ok = start % new_ext == 0 and length % new_ext == 0
        if was_ok and not now_ok:
            return "既有区段 " + str(r["ext_code"]) + " 在新粒度下不再对齐，正式边值不得改写"
    for r in conn.execute("SELECT punch_code, hole_lba, hole_len FROM punch_hole").fetchall():
        start, length = int(r["hole_lba"]), int(r["hole_len"])
        was_ok = start % old_pun == 0 and length % old_pun == 0
        now_ok = start % new_pun == 0 and length % new_pun == 0
        if was_ok and not now_ok:
            return "既有打洞 " + str(r["punch_code"]) + " 在新粒度下不再对齐，正式边值不得改写"
    return ""


def change_policy(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """改写正式对齐粒度。

    闸门顺序：运行锁 → 版本号（争用）→ 数值合法性 → 账实对账。
    """
    state = lock_state()
    if state["locked"]:
        audit("alignment_policy", 1, "reject", "运行中改参拒绝:" + state["lock_reason"], actor)
        raise LockError(state["lock_reason"], code="run_locked")

    ext_g = _grain(payload.get("extent_grain"), "区段对齐粒度")
    pun_g = _grain(payload.get("punch_grain"), "打洞对齐粒度")

    expected_rev_raw = payload.get("revision")
    if expected_rev_raw is None or (isinstance(expected_rev_raw, str) and expected_rev_raw.strip() == ""):
        raise ValueError("缺少策略版本号，拒绝盲写覆盖正式边值")
    try:
        expected_rev = int(expected_rev_raw)
    except (TypeError, ValueError):
        raise ValueError("策略版本号无法解析")

    try:
        with connect() as conn:
            row = _read_row(conn)
            current_rev = int(row["revision"])
            if expected_rev != current_rev:
                detail = (
                    "粒度策略版本冲突：本地版本 " + str(expected_rev)
                    + " 已过期，正式版本为 " + str(current_rev) + "，请刷新后按最新边值重试"
                )
                raise LockError(detail, code="revision_conflict")
            mismatch = _existing_rows_align(
                conn, int(row["extent_grain"]), int(row["punch_grain"]), ext_g, pun_g
            )
            if mismatch:
                raise LockError(mismatch, code="unaligned_history")
            ts = now_iso()
            prev_ext, prev_pun = int(row["extent_grain"]), int(row["punch_grain"])
            conn.execute(
                "UPDATE alignment_policy SET extent_grain=?, punch_grain=?, revision=?, "
                "locked_by=NULL, updated_at=?, updated_by=? WHERE id=1",
                (ext_g, pun_g, current_rev + 1, ts, actor or "system"),
            )
    except LockError as exc:
        # 事务已回滚关闭，再单独开连接留痕，避免 SQLite 写锁互撞
        audit("alignment_policy", 1, "reject", str(exc), actor)
        raise
    audit(
        "alignment_policy",
        1,
        "granularity",
        "粒度 " + str(prev_ext) + "/" + str(prev_pun)
        + " -> " + str(ext_g) + "/" + str(pun_g) + "，rev " + str(current_rev) + " -> " + str(current_rev + 1),
        actor,
    )
    return policy_bundle()


def punch_run_view() -> dict[str, Any]:
    """打洞回收详情页的运行锁视图。"""
    state = lock_state()
    state["grain_note"] = (
        "当前正式打洞粒度 " + str(state["frozen_punch_grain"])
        + " 扇区、区段粒度 " + str(state["frozen_extent_grain"])
        + " 扇区；" + ("运行中冻结，禁止改参" if state["locked"] else "未运行，可按流程申请改参")
    )
    return state


def assert_not_running(action_zh: str) -> None:
    """供写口调用的硬闸门：活跑期间直接拒绝。"""
    state = lock_state()
    if state["locked"]:
        raise LockError(
            "打洞流水 PUN-RUN 运行中（" + str(state["running_count"]) + " 条未闭洞），"
            + action_zh + "被运行锁拒绝：" + state["lock_reason"],
            code="run_locked",
        )


def validate_punch_status_transition(old_status: str, new_status: str) -> None:
    validate_status("punch_hole", new_status)
    # 进入/离开运行态都走合法状态集合，上面的 validate_status 已兜底；
    # 这里集中表达语义，避免别处散落硬编码。
    if old_status == PUNCH_RUNNING and new_status == PUNCH_RUNNING:
        raise ValueError("打洞已在运行中，禁止重复置位")


def touch_lock_holder(actor: str) -> None:
    """打洞状态翻转后同步持锁人标签。锁本身仍以 punch_hole 运行行为准，
    这里只是便于值班页读出席次信息。"""
    with connect() as conn:
        running = running_punches(conn)
        ensure_policy_row(conn)
        if running:
            holder = actor or str(running[0].get("actor") or "") or "system"
            conn.execute(
                "UPDATE alignment_policy SET locked_by=?, updated_at=? WHERE id=1",
                (holder, now_iso()),
            )
        else:
            conn.execute(
                "UPDATE alignment_policy SET locked_by=NULL, updated_at=? WHERE id=1",
                (now_iso(),),
            )
