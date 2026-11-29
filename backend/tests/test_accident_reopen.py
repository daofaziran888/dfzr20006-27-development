"""事故重开 / 整改复开回执的业务场景测试。

覆盖：已撤回→复核中、带理由回执、同事故冲突办理、重试幂等、
已核验不回退、新材料单独形成责任、重开与结案并发、退回复核及续办、
隐患整改核对回执与验收并回写事故待办。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "backend"))

import pytest

from app import business_rules as br
from app.services import accident_reopen as ar
from app.store import store


@pytest.fixture(autouse=True)
def fresh_store():
    """每个用例从种子数据开始，避免内存仓库互相污染。"""
    import importlib

    import app.seed
    importlib.reload(app.seed)
    store._tables = {
        name: [dict(row) for row in rows]
        for name, rows in app.seed.SEED_ROWS.items()
    }
    yield


def _status(accident_id: int) -> str:
    return store.find("accident_log", accident_id)["status"]


class TestReopenFromWithdrawn:
    """已撤回事故可以办理重开并出具带理由的整改复开回执。"""

    def test_withdrawn_accident_moves_to_review(self):
        result = ar.reopen_accident(4, reason="新材料证明是独立事故", operator="值班员甲")
        assert result["ok"] is True
        assert result["current_status"] == ar.REVIEW
        assert _status(4) == "复核中"
        assert result["receipt"]["status"] == "复核中"
        assert result["receipt"]["reason"] == "新材料证明是独立事故"

    def test_receipt_requires_reason(self):
        result = ar.reopen_accident(4, reason="   ")
        assert result["ok"] is False
        assert "理由" in result["message"]
        assert _status(4) == "已撤回"

    def test_reopen_keeps_same_accident_identity(self):
        before = store.find("accident_log", 4)
        before_snapshot = dict(before)
        result = ar.reopen_accident(4, reason="新材料证明是独立事故")
        assert result["ok"] is True
        after = store.find("accident_log", 4)
        # 同一笔记录，不复制事故、登记编号不变。
        assert after is before
        assert after["登记编号"] == before_snapshot["登记编号"]
        assert after["事故类型"] == before_snapshot["事故类型"]
        assert after["发生时间"] == before_snapshot["发生时间"]
        assert len([r for r in store.rows("accident_log") if r["id"] == 4]) == 1

    def test_retry_with_same_request_does_not_duplicate(self):
        first = ar.reopen_accident(
            4, reason="新材料证明是独立事故",
            request_id="REQ-1", new_reasons=["检修挂牌上锁制度缺失"])
        second = ar.reopen_accident(
            4, reason="新材料证明是独立事故",
            request_id="REQ-1", new_reasons=["检修挂牌上锁制度缺失"])
        assert first["ok"] is True and second["ok"] is True
        assert second["reused"] is True
        assert len(store.rows(ar.RECEIPT_MODULE)) == 1
        assert len(store.rows(ar.ITEM_MODULE)) == 2  # 旧排查 + 新原因各一条
        assert len(store.rows(ar.ITEM_MODULE)) == len(first["items"])

    def test_retry_with_same_reason_is_idempotent(self):
        ar.reopen_accident(4, reason="新材料证明是独立事故")
        again = ar.reopen_accident(4, reason="新材料证明是独立事故")
        assert again["reused"] is True
        assert len(store.rows(ar.RECEIPT_MODULE)) == 1
        items = store.rows(ar.ITEM_MODULE)
        assert len([row for row in items if row["reason_fingerprint"] ==
                    ar._fingerprint("新材料证明是独立事故")]) <= 1

    def test_reopen_after_close_is_blocked(self):
        ar.reopen_accident(4, reason="新材料证明是独立事故")
        ar.approve_reopen(4)
        for row in store.rows(ar.ITEM_MODULE):
            ar.verify_item(4, item_id=row["id"])
        closed = ar.close_accident(4)
        assert closed["ok"] is True
        blocked = ar.reopen_accident(4, reason="再次重开")
        assert blocked["ok"] is False
        assert "已结案" in blocked["message"]
        assert "查看重开回执" in blocked["allowed_actions"]

    def test_withdrawn_accident_with_running_check_cannot_close_directly(self):
        result = ar.close_accident(4, reason="直接结案")
        assert result["ok"] is False
        assert "旧排查" in result["message"]
        assert _status(4) == "已撤回"
        # 旧排查仍在执行时只提示重开，不再误导为可直接结案。
        assert result["resume"]["actions"] == ["事故重开"]


class TestConflictAndConcurrency:
    """同一事故两笔办理冲突时只留一个可执行状态，失败方从实际状态续办。"""

    def test_close_during_review_does_not_overwrite(self):
        ar.reopen_accident(4, reason="新材料证明是独立事故")
        result = ar.close_accident(4, reason="误以为可结案")
        assert result["ok"] is False
        assert result["current_status"] == "复核中"
        assert _status(4) == "复核中"
        assert "已重开" in result["allowed_actions"] or "复核通过" in result["allowed_actions"]
        assert result["resume"]["current_status"] == "复核中"

    def test_approve_after_close_is_conflict_with_resume(self):
        ar.reopen_accident(4, reason="新材料证明是独立事故")
        ar.approve_reopen(4)
        for row in store.rows(ar.ITEM_MODULE):
            ar.verify_item(4, item_id=row["id"])
        ar.close_accident(4)
        result = ar.approve_reopen(4)
        assert result["ok"] is False
        assert result["current_status"] == "已结案"
        assert result["resume"]["actions"] == ["查看重开回执"]

    def test_reopen_twice_only_one_state(self):
        ar.reopen_accident(4, reason="新材料 A")
        second = ar.reopen_accident(4, reason="新材料 B")
        # 复核中再次重开被当作补报，不额外切状态。
        assert second["supplementary"] is True
        assert _status(4) == "复核中"
        assert len(store.rows(ar.RECEIPT_MODULE)) == 2

    def test_retry_does_not_issue_second_pending_item(self):
        ar.reopen_accident(4, reason="新材料 A", new_reasons=["遗漏原因 X"])
        ar.reopen_accident(4, reason="新材料 A", new_reasons=["遗漏原因 X"])
        reasons = [row["reason"] for row in store.rows(ar.ITEM_MODULE)]
        assert reasons.count("遗漏原因 X") == 1


class TestVerifiedNotBackslid:
    """已核验的排查不会被重开或新材料改回未办。"""

    def test_verified_old_item_stays_verified_after_reopen(self):
        hazard = store.find("hazard_rectify", 5)
        # 旧排查先完成验收。
        result = ar.reopen_accident(4, reason="新材料证明是独立事故")
        item = next(row for row in result["items"] if row["source"] == ar.SOURCE_OLD)
        ar.verify_item(4, item_id=item["id"], conclusion="旧排查验收合格")
        # 复核中补报新材料原因，不能把已核验项改回未办。
        ar.reopen_accident(4, reason="补报新材料", new_reasons=["新增遗漏原因"])
        refreshed = store.find(ar.ITEM_MODULE, item["id"])
        assert refreshed["status"] == ar.ITEM_VERIFIED
        assert hazard.get("隐患描述") == item["reason"]

    def test_progress_on_verified_item_is_rejected_without_change(self):
        result = ar.reopen_accident(4, reason="新材料证明是独立事故")
        item = next(row for row in result["items"] if row["source"] == ar.SOURCE_OLD)
        ar.verify_item(4, item_id=item["id"])
        progressed = ar.progress_item(4, item_id=item["id"])
        assert progressed["ok"] is False
        assert "已核验" in progressed["message"]
        assert store.find(ar.ITEM_MODULE, item["id"])["status"] == ar.ITEM_VERIFIED

    def test_verification_submitted_while_withdrawn_is_reused_on_reopen(self):
        # 班组在撤回窗口先提交旧排查验收。
        early = ar.verify_item(
            4, reason="3#皮带巷滚筒防护罩缺失，检修卷入伤人风险",
            conclusion="旧排查验收合格", operator="安监班组A")
        assert early["ok"] is True
        reopened = ar.reopen_accident(4, reason="新材料证明是独立事故",
                                      new_reasons=["遗漏原因"])
        old = next(row for row in reopened["items"] if row["source"] == ar.SOURCE_OLD)
        assert old["status"] == ar.ITEM_VERIFIED
        assert len([row for row in store.rows(ar.ITEM_MODULE)
                    if row["source"] == ar.SOURCE_OLD]) == 1


class TestNewMaterialResponsibility:
    """新材料带来的遗漏原因单独形成复开责任。"""

    def test_new_reason_creates_separate_open_item(self):
        result = ar.reopen_accident(
            4, reason="新材料证明是独立事故",
            new_reasons=["检修挂牌上锁制度缺失"])
        sources = {row["source"] for row in result["items"]}
        assert sources == {ar.SOURCE_OLD, ar.SOURCE_NEW}
        new_item = next(row for row in result["items"] if row["source"] == ar.SOURCE_NEW)
        assert new_item["status"] == ar.ITEM_PENDING
        assert new_item["receipt_id"] == result["receipt"]["id"]

    def test_old_and_new_reasons_tracked_separately(self):
        result = ar.reopen_accident(4, reason="新材料", new_reasons=["遗漏原因"])
        old = next(row for row in result["items"] if row["source"] == ar.SOURCE_OLD)
        new = next(row for row in result["items"] if row["source"] == ar.SOURCE_NEW)
        assert old["hazard_id"] == 5
        assert new["hazard_id"] is None
        assert old["status"] == ar.ITEM_DOING
        assert new["status"] == ar.ITEM_PENDING


class TestReturnAndResume:
    """退回后必须能回到原复核环节，退回者能从实际状态续办。"""

    def test_return_keeps_accident_in_review(self):
        ar.reopen_accident(4, reason="新材料证明是独立事故")
        result = ar.return_reopen(4, reason="新材料不足以证明非重复", operator="值班员乙")
        assert result["ok"] is True
        assert result["current_status"] == "复核中"
        assert _status(4) == "复核中"
        assert result["receipt"]["status"] == "已退回"
        assert result["receipt"]["return_reason"] == "新材料不足以证明非重复"
        assert "补报新原因" in result["allowed_actions"]

    def test_returner_can_resume_from_actual_status(self):
        ar.reopen_accident(4, reason="新材料证明是独立事故")
        ar.return_reopen(4, reason="证据不足")
        resume = ar.resume(4)
        assert resume["current_status"] == "复核中"
        assert "补报新原因" in resume["actions"]
        resubmitted = ar.reopen_accident(4, reason="补充照片和维修记录",
                                         new_reasons=["未执行检修审批"])
        assert resubmitted["ok"] is True
        assert resubmitted["current_status"] == "复核中"
        approved = ar.approve_reopen(4)
        assert approved["ok"] is True
        assert approved["current_status"] == "已重开"
        # 最新回执生效，退回的那份保持已退回，不被改成已生效。
        statuses = {row["receipt_no"]: row["status"] for row in store.rows(ar.RECEIPT_MODULE)}
        assert list(statuses.values()).count("已生效") == 1

    def test_return_without_review_is_conflict(self):
        result = ar.return_reopen(4, reason="无回执可退")
        assert result["ok"] is False
        assert "复核" in result["message"]


class TestReconcileAndWriteback:
    """隐患整改核对复开回执与验收，复开结论回写到事故待办。"""

    def _confirm_verification(self, hazard_id: int, verify_id: int) -> None:
        store.rows("rectify_verify").append({
            "id": verify_id,
            "status": "已确认",
            "pending": False,
            "abnormal": False,
            "对应隐患": "HAZA-A4",
            "验收日期": "2026-11-29",
            "验收结论": "整改合格",
            "复查意见": "防护罩已加装",
            "登记编号": f"RECT-H{hazard_id}",
            "hazard_id": hazard_id,
            "负责人": "李安监",
            "生效版本": "v1.0",
            "备注说明": "",
        })

    def test_reconcile_writes_conclusion_and_reason_status(self):
        ar.reopen_accident(4, reason="新材料证明是独立事故",
                           new_reasons=["遗漏原因"])
        ar.approve_reopen(4, conclusion="同意重开，继续排查遗漏原因")
        self._confirm_verification(5, 99)
        result = ar.reconcile(4)
        assert result["ok"] is True
        assert result["reopened"] is True
        assert result["receipt_status"] == "已生效"
        assert result["conclusion"] == "同意重开，继续排查遗漏原因"
        accident = store.find("accident_log", 4)
        assert accident["复开结论"] == "同意重开，继续排查遗漏原因"
        assert accident["复开回执"] == result["receipt"]["receipt_no"]
        assert accident["待排查原因"] == "遗漏原因"
        # 旧排查已由验收确认，被核对为已核验，且原因不回退。
        assert "遗漏原因" in result["pending_reasons"]
        assert result["all_verified"] is False

    def test_hazard_view_returns_receipt_and_verification(self):
        ar.reopen_accident(4, reason="新材料证明是独立事故")
        ar.approve_reopen(4)
        self._confirm_verification(5, 100)
        view = ar.receipts_for_hazard(5)
        assert view["ok"] is True
        assert view["accident_id"] == 4
        assert view["receipt"]["receipt_no"] == "ARCP-0004-01"
        assert view["verification"]["status"] == "已确认"
        assert any(item["status"] == "已核验" for item in view["items"])

    def test_reconcile_reports_reopen_not_effective_while_review(self):
        ar.reopen_accident(4, reason="新材料证明是独立事故")
        result = ar.reconcile(4)
        assert result["reopened"] is False
        assert any("复核中" in issue for issue in result["issues"])


class TestSceneEndToEnd:
    """撤回后一边补报新原因一边提交原排查验收，随后办理未核验的一项。"""

    def test_scene(self):
        # 1) 撤回窗口：班组提交旧排查验收。
        ar.verify_item(4, reason="3#皮带巷滚筒防护罩缺失，检修卷入伤人风险",
                       conclusion="旧排查验收合格", operator="安监班组A")
        # 2) 值班员拿新材料办理重开，补报遗漏原因。
        opened = ar.reopen_accident(
            4, reason="新材料显示防护罩缺失属独立事故",
            operator="值班员甲",
            new_reasons=["检修作业审批记录缺失"])
        assert opened["ok"] is True
        assert opened["current_status"] == "复核中"
        # 3) 重试不重复下发同原因待办。
        retried = ar.reopen_accident(
            4, reason="新材料显示防护罩缺失属独立事故",
            operator="值班员甲",
            new_reasons=["检修作业审批记录缺失"])
        assert retried["reused"] is True
        assert len([r for r in store.rows(ar.ITEM_MODULE)
                    if r["reason"] == "检修作业审批记录缺失"]) == 1
        # 4) 复核通过并核对：事故成功重开，旧排查已核验，新原因仍待排查。
        ar.approve_reopen(4, conclusion="同意重开")
        reconciled = ar.reconcile(4)
        assert reconciled["reopened"] is True
        assert reconciled["verified_reasons"] == ["3#皮带巷滚筒防护罩缺失，检修卷入伤人风险"]
        assert reconciled["pending_reasons"] == ["检修作业审批记录缺失"]
        # 5) 班组从待排查原因着手，再办理仍未核验的一项。
        pending_item = reconciled["unverified_items"][0]
        progressed = ar.progress_item(4, item_id=pending_item["id"], operator="安监班组A")
        assert progressed["ok"] is True
        assert progressed["item"]["status"] == "排查中"
        verified = ar.verify_item(4, item_id=pending_item["id"], conclusion="审批制度已补齐")
        assert verified["ok"] is True
        assert verified["all_verified"] is True
        # 6) 全部核验后可结案。
        closed = ar.close_accident(4, reason="排查完成")
        assert closed["ok"] is True
        assert _status(4) == "已结案"


class TestApiEndpoints:
    """HTTP 层契约：通用动作路由和三开专用路由都能驱动同一套状态流转。"""

    @pytest.fixture()
    def client(self):
        from fastapi.testclient import TestClient

        from app.main import app
        return TestClient(app)

    def test_generic_action_route_reports_reopen(self, client):
        response = client.post("/api/accident_log/4/actions", json={
            "action": "事故重开",
            "reason": "新材料显示独立事故",
            "new_reasons": ["遗漏原因"],
        })
        assert response.status_code == 200
        payload = response.json()
        assert payload["ok"] is True
        assert payload["entry"]["status"] == "复核中"
        assert store.find("accident_log", 4)["复开回执"] == "ARCP-0004-01"

    def test_generic_action_requires_reason(self, client):
        response = client.post("/api/accident_log/4/actions", json={"action": "事故重开"})
        payload = response.json()
        assert payload["ok"] is False
        assert "理由" in payload["message"]

    def test_specialized_reopen_routes(self, client):
        opened = client.post("/api/cross/accident-reopen/4", json={
            "reason": "新材料显示独立事故",
            "new_reasons": ["遗漏原因"],
        }).json()
        assert opened["ok"] is True
        assert opened["current_status"] == "复核中"

        retried = client.post("/api/cross/accident-reopen/4", json={
            "reason": "新材料显示独立事故",
            "new_reasons": ["遗漏原因"],
        }).json()
        assert retried["reused"] is True
        assert len(store.rows(ar.RECEIPT_MODULE)) == 1

        conflict = client.post("/api/cross/accident-reopen/4/close", json={}).json()
        assert conflict["ok"] is False
        assert conflict["resume"]["current_status"] == "复核中"

        approved = client.post("/api/cross/accident-reopen/4/approve", json={
            "conclusion": "同意重开",
        }).json()
        assert approved["current_status"] == "已重开"

        snapshot = client.get("/api/cross/accident-reopen/4").json()
        assert snapshot["reopened"] is True
        assert "遗漏原因" in snapshot["pending_reasons"]

        reconciled = client.get("/api/cross/accident-reopen/4/reconcile").json()
        assert reconciled["conclusion"] == "同意重开"
        assert store.find("accident_log", 4)["复开结论"] == "同意重开"

        receipts = client.get("/api/cross/accident-reopen-receipts").json()
        assert receipts["total"] == 1
        assert receipts["items"][0]["receipt_no"] == "ARCP-0004-01"

    def test_progress_and_verify_items(self, client):
        client.post("/api/cross/accident-reopen/4", json={
            "reason": "新材料显示独立事故",
            "new_reasons": ["遗漏原因"],
        })
        client.post("/api/cross/accident-reopen/4/approve", json={})
        snapshot = client.get("/api/cross/accident-reopen/4").json()
        item = next(row for row in snapshot["unverified_items"] if row["source"] == "新材料")
        progress = client.post("/api/cross/accident-reopen/4/items/progress", json={
            "item_id": item["id"], "operator": "安监班组A",
        }).json()
        assert progress["ok"] is True
        assert progress["item"]["status"] == "排查中"
        for row in snapshot["unverified_items"]:
            client.post("/api/cross/accident-reopen/4/items/verify", json={
                "item_id": row["id"], "conclusion": "完成",
            })
        verify = client.get("/api/cross/accident-reopen/4").json()
        assert verify["all_verified"] is True


class TestSeedScenario:
    """种子数据准备的是“疑似重复被撤但班组仍在排查”的同一真实事故。"""

    def test_seed_accident_is_withdrawn_with_running_old_check(self):
        accident = store.find("accident_log", 4)
        assert accident["status"] == "已撤回"
        assert "重复" in accident["撤回原因"]
        hazards = [row for row in store.rows("hazard_rectify")
                   if row.get("source_accident_id") == 4]
        assert len(hazards) == 1
        assert hazards[0]["status"] == "已确认"

    def test_reopen_reuses_running_hazard_without_duplicate(self):
        result = ar.reopen_accident(4, reason="新材料显示独立事故")
        assert result["ok"] is True
        # 旧排查接管的是同一张隐患单，不复制隐患、不重复发待办。
        assert len([row for row in store.rows("hazard_rectify")
                    if row.get("source_accident_id") == 4]) == 1
        old_item = next(row for row in result["items"] if row["source"] == ar.SOURCE_OLD)
        assert old_item["hazard_id"] == 5
        assert old_item["status"] == ar.ITEM_DOING
