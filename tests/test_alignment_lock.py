# -*- coding: utf-8 -*-
"""打洞运行锁（PUN-RUN）与对齐粒度冻结闸门。

覆盖失败面：
- 失败测甲：活跑中粒度边值改写被拒（含热修通道与重启后仍生效）
- 失败测乙：活跑中日志「已提交」假绿被拒，进度卡片不跟跳口径
- 争用失败测：两名值班员同版本争抢改粒度，后者必败
- 账实一致：影子/越界粒度改写被对账拒绝，正式粒度才是唯一口径
"""
import pytest

from services import alignment_svc
from services.journals_svc import commit_card, create_item as create_journal
from services.punches_svc import list_items as list_punches, update_status
from services.extents_svc import create_item as create_extent


@pytest.fixture()
def seeded(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARSEMAP_DATA", str(tmp_path))
    from db import connect, ensure_db
    from seed import seed_data

    ensure_db()
    seed_data()
    return connect


def _any_punch_id(status=None):
    rows = list_punches()
    for row in rows:
        if status is None or str(row.get("status")) == status:
            return int(row["id"])
    raise AssertionError("no matching punch")


def _start_run():
    pid = _any_punch_id()
    update_status(pid, "运行中", "admin")
    return pid


def test_policy_row_seeded_at_default_grain(seeded):
    grains = alignment_svc.current_grains()
    assert grains == {"extent_grain": 8, "punch_grain": 8}
    state = alignment_svc.lock_state()
    assert state["locked"] is False
    assert state["run_code"] == ""


def test_fail_a_running_punch_freezes_grain_change(seeded):
    """失败测甲：粒度边改写时打洞仍 PUN-RUN，必须失败。"""
    pid = _start_run()
    state = alignment_svc.lock_state()
    assert state["locked"] is True
    assert state["run_code"] == "PUN-RUN"
    rev = state["revision"]
    with pytest.raises(alignment_svc.LockError) as ei:
        alignment_svc.change_policy(
            {"extent_grain": 16, "punch_grain": 16, "revision": rev}, "admin"
        )
    assert ei.value.code == "run_locked"
    # 正式边值原封不动
    assert alignment_svc.current_grains() == {"extent_grain": 8, "punch_grain": 8}
    # 闭洞后才能改
    update_status(pid, "已打洞", "admin")
    assert alignment_svc.lock_state()["locked"] is False


def test_fail_a2_lock_survives_restart(seeded):
    """停机改参不予认账：锁态落库，新进程读库仍拒绝。"""
    _start_run()
    # 重新导入服务模拟新进程，状态全部来自 SQLite
    import importlib

    importlib.reload(alignment_svc)
    state = alignment_svc.lock_state()
    assert state["locked"] is True
    with pytest.raises(alignment_svc.LockError) as ei:
        alignment_svc.change_policy(
            {"extent_grain": 4, "punch_grain": 4, "revision": state["revision"]}, "restart"
        )
    assert ei.value.code == "run_locked"


def test_fail_b_journal_commit_fake_green_blocked(seeded):
    """失败测乙：活跑中日志提交刷假绿必须失败，草稿不受影响。"""
    _start_run()
    payload = {
        "jrn_code": "JRN-RUN-BAD",
        "vol_code": "VOL-A",
        "op_kind": "alloc",
        "payload_line": "alloc 0 16",
        "status": "已提交",
        "note": "",
    }
    with pytest.raises(alignment_svc.LockError) as ei:
        create_journal(payload, "admin")
    assert ei.value.code == "run_locked"
    # 卡片是拒绝态而非可提交绿灯
    card = commit_card()
    assert card["light"] == "blocked"
    assert card["can_commit"] is False
    # 草稿仍然可写
    draft = create_journal(dict(payload, jrn_code="JRN-RUN-DRAFT", status="草稿"), "admin")
    assert draft["status"] == "草稿"
    # update_status 路径同样挡假绿
    jid = int(draft["id"])
    from services.journals_svc import update_status as jrn_status

    with pytest.raises(alignment_svc.LockError):
        jrn_status(jid, "已提交", "admin")


def test_commit_card_green_only_after_close(seeded):
    """闭洞后才留可推进绿灯，运行徽与收口徽不并写。"""
    pid = _start_run()
    card = commit_card()
    assert card["locked"] is True and card["light"] == "blocked"
    update_status(pid, "已打洞", "admin")
    card2 = commit_card()
    assert card2["locked"] is False
    assert card2["light"] == "go" and card2["can_commit"] is True
    # 闭洞后日志可正常提交
    ok = create_journal(
        {
            "jrn_code": "JRN-AFTER-CLOSE",
            "vol_code": "VOL-A",
            "op_kind": "alloc",
            "payload_line": "alloc 0 16",
            "status": "已提交",
            "note": "",
        },
        "admin",
    )
    assert ok["status"] == "已提交"


def test_contention_two_seats_same_revision(seeded):
    """争用失败测：同单两席争抢改粒度，先到成功，后到版本冲突失败。"""
    base = alignment_svc.policy_bundle()
    assert base["revision"] == 0
    # 席一先改成功
    first = alignment_svc.change_policy(
        {"extent_grain": 4, "punch_grain": 4, "revision": 0}, "seat-a"
    )
    assert first["revision"] == 1
    # 席二拿着过期 rev=0 改，必败，正式边值不被覆盖
    with pytest.raises(alignment_svc.LockError) as ei:
        alignment_svc.change_policy(
            {"extent_grain": 32, "punch_grain": 32, "revision": 0}, "seat-b"
        )
    assert ei.value.code == "revision_conflict"
    assert alignment_svc.current_grains() == {"extent_grain": 4, "punch_grain": 4}
    # 席二刷新到 rev=1 后可再改（2 是 4 的真因数，不会让既有合格行失配）
    again = alignment_svc.change_policy(
        {"extent_grain": 2, "punch_grain": 2, "revision": 1}, "seat-b"
    )
    assert again["revision"] == 2


def test_blind_change_without_revision_rejected(seeded):
    with pytest.raises(ValueError):
        alignment_svc.change_policy({"extent_grain": 8, "punch_grain": 8}, "admin")


def test_history_mismatch_rejects_shadow_grain(seeded):
    """账实一致：新粒度让旧刻度下合格的行失配时拒绝，影子粒度当不成正式。

    种子 EXT-A1 起点 0、长度 4096，在默认 8 粒度下合格；
    24 粒度下 4096 不能被 24 整除（4096=24*170+16），构成回归。
    而 EXT-C1（起点 100）本就是 8 粒度下未对齐的脏行，按回归语义不阻断。
    """
    with pytest.raises(alignment_svc.LockError) as ei:
        alignment_svc.change_policy(
            {"extent_grain": 24, "punch_grain": 24, "revision": 0}, "admin"
        )
    assert ei.value.code == "unaligned_history"
    assert alignment_svc.current_grains() == {"extent_grain": 8, "punch_grain": 8}
    # 反过来缩小到真因数 4，所有合格行仍对齐，允许改写
    ok = alignment_svc.change_policy(
        {"extent_grain": 4, "punch_grain": 4, "revision": 0}, "admin"
    )
    assert ok["extent_grain"] == 4


def test_official_grain_drives_domain_guards(seeded):
    """打洞主行与对齐边账实一致：正式粒度改了，写口按新刻度校验。"""
    bundle = alignment_svc.change_policy(
        {"extent_grain": 4, "punch_grain": 4, "revision": 0}, "admin"
    )
    assert bundle["extent_grain"] == 4
    # 4 粒度下长度 4 合法（8 粒度下会失败）
    row = create_extent(
        {
            "ext_code": "EXT-G4",
            "vol_code": "VOL-A",
            "start_lba": 16384,
            "length_sec": 4,
            "status": "草稿",
            "note": "",
        },
        "admin",
    )
    assert int(row["length_sec"]) == 4
    with pytest.raises(ValueError) as ei:
        create_extent(
            {
                "ext_code": "EXT-G4-BAD",
                "vol_code": "VOL-A",
                "start_lba": 16386,
                "length_sec": 4,
                "status": "草稿",
                "note": "",
            },
            "admin",
        )
    assert "对齐" in str(ei.value)


def test_running_uses_official_punch_grain(seeded):
    """日志解析跟随正式打洞粒度，活改抽屉里的影子值不会被采信。"""
    alignment_svc.change_policy(
        {"extent_grain": 4, "punch_grain": 4, "revision": 0}, "admin"
    )
    # 4 粒度下 punch 8 4 合格
    jrn = create_journal(
        {
            "jrn_code": "JRN-G4",
            "vol_code": "VOL-A",
            "op_kind": "punch",
            "payload_line": "punch 8 4",
            "status": "草稿",
            "note": "",
        },
        "admin",
    )
    assert jrn["op_kind"] == "punch"
    # 进一步收到更细的 2 粒度（只会更宽松，不会让合格行失配，合法链路）
    alignment_svc.change_policy(
        {"extent_grain": 2, "punch_grain": 2, "revision": 1}, "admin"
    )
    fine = create_journal(
        {
            "jrn_code": "JRN-G2",
            "vol_code": "VOL-A",
            "op_kind": "punch",
            "payload_line": "punch 2 2",
            "status": "草稿",
            "note": "",
        },
        "admin",
    )
    assert fine["op_kind"] == "punch"
    # 影子粒度（前端抽屉里偷填但未提交的值）不被采信：库里正式值是 2，
    # 直接按未提交的 8 刻度期望解析没有入口；正式口径唯一，以库为准
    assert alignment_svc.current_grains() == {"extent_grain": 2, "punch_grain": 2}


def test_duplicate_run_placement_rejected(seeded):
    pid = _start_run()
    with pytest.raises(ValueError):
        update_status(pid, "运行中", "admin")


def test_parallel_runs_keep_lock_until_all_closed(seeded):
    p1 = _any_punch_id()
    rows = list_punches()
    p2 = int(rows[1]["id"])
    update_status(p1, "运行中", "admin")
    update_status(p2, "运行中", "admin")
    assert alignment_svc.lock_state()["running_count"] == 2
    update_status(p1, "已打洞", "admin")
    # 还有一条在跑，锁不解除
    assert alignment_svc.lock_state()["locked"] is True
    update_status(p2, "已打洞", "admin")
    assert alignment_svc.lock_state()["locked"] is False
