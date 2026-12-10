# -*- coding: utf-8 -*-
"""经 http_core.handle 的端到端闸门：登录、409 语义、只读拦截、页包口径。"""
import json

import pytest

from http_core import handle
from services.punches_svc import list_items as list_punches, update_status


def _call(method, path, body=None, token=None):
    cookies = {"sparsemap_session": token} if token else {}
    headers = {}
    st, raw, _ct, set_c, _del, redir = handle(method, path, body, cookies, headers)
    data = json.loads(raw.decode("utf-8")) if raw else {}
    return st, data, set_c, redir


def _login(username="admin", password="admin123"):
    st, data, set_c, _ = _call("POST", "/api/login", {"username": username, "password": password})
    assert st == 200 and data.get("ok")
    return set_c[1]


@pytest.fixture()
def token(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARSEMAP_DATA", str(tmp_path))
    from db import ensure_db
    from seed import seed_data

    ensure_db()
    seed_data()
    return _login()


def _start_run(actor="admin"):
    pid = int(list_punches()[0]["id"])
    update_status(pid, "运行中", actor)
    return pid


def test_policy_endpoint_and_defaults(token):
    st, data, _, _ = _call("GET", "/api/alignment/policy", token=token)
    assert st == 200
    assert data["extent_grain"] == 8 and data["punch_grain"] == 8
    assert data["revision"] == 0
    assert data["can_change"] is True
    assert data["run_lock"]["locked"] is False


def test_change_requires_login():
    st, data, _, _ = _call("POST", "/api/alignment/change",
                           {"extent_grain": 4, "punch_grain": 4, "revision": 0})
    assert st == 401


def test_change_blocked_for_observer(token):
    obs = _login("observer", "admin123")
    st, data, _, _ = _call("POST", "/api/alignment/change",
                           {"extent_grain": 4, "punch_grain": 4, "revision": 0}, token=obs)
    assert st == 403


def test_fail_a_http_409_while_running(token):
    """失败测甲走真实 API：活跑中改参 409，正式边值不动。"""
    _start_run()
    st, data, _, _ = _call("POST", "/api/alignment/change",
                           {"extent_grain": 16, "punch_grain": 16, "revision": 0}, token=token)
    assert st == 409
    assert data["code"] == "run_locked"
    st2, pol, _, _ = _call("GET", "/api/alignment/policy", token=token)
    assert pol["extent_grain"] == 8 and pol["can_change"] is False


def test_fail_b_http_journal_fake_green_409(token):
    """失败测乙走真实 API：活跑中日志已提交 409，不会出现假绿。"""
    _start_run()
    payload = {
        "jrn_code": "JRN-HTTP-BAD", "vol_code": "VOL-A", "op_kind": "alloc",
        "payload_line": "alloc 0 16", "status": "已提交", "note": "",
    }
    st, data, _, _ = _call("POST", "/api/journals", payload, token=token)
    assert st == 409 and data["code"] == "run_locked"
    # 草稿仍 200
    payload["jrn_code"] = "JRN-HTTP-DRAFT"
    payload["status"] = "草稿"
    st2, data2, _, _ = _call("POST", "/api/journals", payload, token=token)
    assert st2 == 200 and data2["item"]["status"] == "草稿"


def test_contention_http_409(token):
    """争用失败测走真实 API：两席同版本，后席 409。"""
    st1, d1, _, _ = _call("POST", "/api/alignment/change",
                          {"extent_grain": 4, "punch_grain": 4, "revision": 0}, token=token)
    assert st1 == 200 and d1["policy"]["revision"] == 1
    st2, d2, _, _ = _call("POST", "/api/alignment/change",
                          {"extent_grain": 2, "punch_grain": 2, "revision": 0}, token=token)
    assert st2 == 409 and d2["code"] == "revision_conflict"


def test_history_guard_http_409(token):
    st, data, _, _ = _call("POST", "/api/alignment/change",
                           {"extent_grain": 24, "punch_grain": 24, "revision": 0}, token=token)
    assert st == 409 and data["code"] == "unaligned_history"


def test_run_lock_endpoint_tracks_lifecycle(token):
    pid = _start_run()
    st, data, _, _ = _call("GET", "/api/alignment/run-lock", token=token)
    assert st == 200 and data["locked"] is True and data["run_code"] == "PUN-RUN"
    assert data["running_count"] == 1
    # 收口
    update_status(pid, "已打洞", "admin")
    st2, data2, _, _ = _call("GET", "/api/alignment/run-lock", token=token)
    assert st2 == 200 and data2["locked"] is False


def test_punch_status_http_and_duplicate_run(token):
    pid = int(list_punches()[0]["id"])
    st, data, _, _ = _call("POST", "/api/punches/" + str(pid) + "/status",
                           {"status": "运行中"}, token=token)
    assert st == 200 and data["item"]["status"] == "运行中"
    # 重复置运行位被拒
    st2, data2, _, _ = _call("POST", "/api/punches/" + str(pid) + "/status",
                             {"status": "运行中"}, token=token)
    assert st2 == 400 and "重复" in data2["error"]


def test_journal_page_card_reflects_lock(token):
    """日志页进度卡片：活跑 blocked，闭洞 go，两态互斥。"""
    pid = _start_run()
    st, data, _, _ = _call("GET", "/api/journals/page", token=token)
    card = data["commit_card"]
    assert st == 200 and card["light"] == "blocked" and card["can_commit"] is False
    assert data["run_lock"]["locked"] is True
    update_status(pid, "已打洞", "admin")
    st2, data2, _, _ = _call("GET", "/api/journals/page", token=token)
    card2 = data2["commit_card"]
    assert card2["light"] == "go" and card2["can_commit"] is True


def test_extents_page_carries_policy_drawer(token):
    st, data, _, _ = _call("GET", "/api/extents/page", token=token)
    assert st == 200
    pol = data["alignment_policy"]
    assert pol["extent_grain"] == 8 and "run_lock" in pol
    # 活跑后抽屉转冻结
    _start_run()
    st2, data2, _, _ = _call("GET", "/api/extents/page", token=token)
    assert data2["alignment_policy"]["can_change"] is False
    assert data2["alignment_policy"]["run_lock"]["locked"] is True


def test_punches_page_carries_run_lock(token):
    _start_run()
    st, data, _, _ = _call("GET", "/api/punches/page", token=token)
    assert st == 200
    assert data["run_lock"]["locked"] is True
    assert data["run_lock"]["frozen_punch_grain"] == 8
