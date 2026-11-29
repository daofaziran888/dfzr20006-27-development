"""事故重开领域逻辑：从已撤回进入复核、出具整改复开回执、按原因分项续办。

这一层只处理事故重开自身的数据和状态；跨模块核对（隐患整改 / 整改验收）
放在 business_rules 里，路由层只负责把请求参数传进来。

关键业务约束：

- 重开只改变同一笔真实事故的状态，不复制事故、不换登记编号；
- 回执必须带理由；相同理由/相同请求号的重试幂等，不重复生成待办；
- 已核验的排查不会被重开、核对或新材料改回未办；
- 新材料带来的遗漏原因单独形成复开责任，与旧排查分开记账；
- 退回后停在原复核环节（复核中），退回者可基于实际状态继续复核；
- 重开与结案并发办理时只有一笔能命中可执行状态，失败方拿到当前真实
  状态和可续办动作，而不是按过期状态盲写。
"""
from __future__ import annotations

import re
import threading
from datetime import datetime
from typing import Any

from app.store import store

# 从属台账：挂在事故上报下面，不单独算业务模块。
RECEIPT_MODULE = "accident_reopen_receipt"
ITEM_MODULE = "accident_reopen_item"
EVENT_MODULE = "accident_reopen_event"

# 回执状态
REVIEW = "复核中"
EFFECTIVE = "已生效"
RETURNED = "已退回"
CLOSED_RECEIPT = "已关闭"
WITHDRAWN_RECEIPT = "已撤回"

# 原因待办状态
ITEM_PENDING = "待排查"
ITEM_DOING = "排查中"
ITEM_VERIFIED = "已核验"
ITEM_CANCELLED = "已撤销"

# 事故状态
ACCIDENT_DRAFT = "草稿"
ACCIDENT_PENDING = "待确认"
ACCIDENT_CONFIRMED = "已确认"
ACCIDENT_REVIEW = "复核中"
ACCIDENT_REOPENED = "已重开"
ACCIDENT_CLOSED = "已结案"
ACCIDENT_WITHDRAWN = "已撤回"

# 原因来源
SOURCE_OLD = "旧排查"
SOURCE_NEW = "新材料"

OPEN_ITEM_STATUSES = (ITEM_PENDING, ITEM_DOING)

_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _text(value: Any) -> str:
    return str(value or "").strip()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _fingerprint(value: Any) -> str:
    """理由指纹：忽略空白、标点和大小写，用于识别同一原因的重复办理。"""
    return re.sub(r"[\W_]+", "", _text(value), flags=re.UNICODE).casefold()


def _next_id(table: str) -> int:
    rows = store.rows(table)
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def _accident(accident_id: int) -> dict[str, Any] | None:
    return store.find("accident_log", accident_id)


def _receipts(accident_id: int) -> list[dict[str, Any]]:
    return sorted(
        (row for row in store.rows(RECEIPT_MODULE)
         if int(row.get("accident_id", 0) or 0) == int(accident_id)),
        key=lambda row: int(row.get("id", 0) or 0),
    )


def _items(accident_id: int) -> list[dict[str, Any]]:
    return sorted(
        (row for row in store.rows(ITEM_MODULE)
         if int(row.get("accident_id", 0) or 0) == int(accident_id)),
        key=lambda row: int(row.get("id", 0) or 0),
    )


def _open_items(accident_id: int) -> list[dict[str, Any]]:
    return [row for row in _items(accident_id) if row.get("status") in OPEN_ITEM_STATUSES]


def _receipt_by_id(accident_id: int, receipt_id: int | None) -> dict[str, Any] | None:
    if receipt_id is None:
        return None
    for row in _receipts(accident_id):
        if int(row.get("id", 0) or 0) == int(receipt_id):
            return row
    return None


def _latest_receipt(accident_id: int, statuses: tuple[str, ...] | None = None) -> dict[str, Any] | None:
    for row in reversed(_receipts(accident_id)):
        if statuses is None or row.get("status") in statuses:
            return row
    return None


def _receipt_payload(receipt: dict[str, Any]) -> dict[str, Any]:
    payload = dict(receipt)
    payload["items"] = [
        dict(row) for row in store.rows(ITEM_MODULE)
        if int(row.get("receipt_id", 0) or 0) == int(receipt.get("id", 0) or 0)
    ]
    return payload


def _item_view(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("id"),
        "reason": item.get("reason"),
        "原因": item.get("reason"),
        "source": item.get("source"),
        "来源": item.get("source"),
        "status": item.get("status"),
        "状态": item.get("status"),
        "pending": item.get("status") in OPEN_ITEM_STATUSES,
        "verified": item.get("status") == ITEM_VERIFIED,
        "hazard_id": item.get("hazard_id"),
        "verify_id": item.get("verify_id"),
        "conclusion": item.get("conclusion", ""),
        "receipt_id": item.get("receipt_id"),
    }


def _record_event(accident_id: int, action: str, operator: str,
                  reason: str = "", detail: dict[str, Any] | None = None) -> dict[str, Any]:
    event = {
        "id": _next_id(EVENT_MODULE),
        "accident_id": int(accident_id),
        "action": action,
        "operator": operator,
        "reason": reason,
        "at": _now(),
        "detail": detail or {},
    }
    store.rows(EVENT_MODULE).append(event)
    return event


def _set_item_status(item: dict[str, Any], status: str, *,
                     conclusion: str | None = None,
                     verify_id: int | None = None,
                     operator: str | None = None,
                     note: str | None = None) -> None:
    item["status"] = status
    item["状态"] = status
    item["verified"] = status == ITEM_VERIFIED
    if conclusion is not None:
        item["conclusion"] = conclusion
        item["结论"] = conclusion
    if verify_id is not None:
        item["verify_id"] = int(verify_id)
    if operator is not None:
        item["operator"] = operator
    if note is not None:
        item["note"] = note
    if status == ITEM_DOING and not item.get("started_at"):
        item["started_at"] = _now()
    if status == ITEM_VERIFIED:
        item["verified_at"] = item.get("verified_at") or _now()
    if status == ITEM_CANCELLED:
        item["cancelled_at"] = item.get("cancelled_at") or _now()


def _ensure_item(accident_id: int, receipt_id: int | None, reason: str,
                 source: str, operator: str, *,
                 status: str = ITEM_PENDING,
                 hazard_id: int | None = None,
                 verify_id: int | None = None,
                 conclusion: str = "") -> tuple[dict[str, Any] | None, bool]:
    """按原因指纹幂等建待办；命中已有原因时复用并只做允许的升级。"""
    reason = _text(reason)
    fingerprint = _fingerprint(reason)
    if not fingerprint:
        return None, False

    for row in _items(accident_id):
        if row.get("reason_fingerprint") != fingerprint:
            continue
        # 只补链接，不改状态；已核验绝不被后面的“待排查”覆盖。
        if receipt_id and not row.get("receipt_id"):
            row["receipt_id"] = int(receipt_id)
        if hazard_id and not row.get("hazard_id"):
            row["hazard_id"] = int(hazard_id)
        if verify_id and not row.get("verify_id"):
            row["verify_id"] = int(verify_id)
        if status == ITEM_VERIFIED and row.get("status") != ITEM_VERIFIED:
            _set_item_status(row, ITEM_VERIFIED, conclusion=conclusion or row.get("conclusion", ""),
                             verify_id=verify_id, operator=operator)
        return row, False

    item = {
        "id": _next_id(ITEM_MODULE),
        "accident_id": int(accident_id),
        "receipt_id": int(receipt_id) if receipt_id else None,
        "reason": reason,
        "原因": reason,
        "reason_fingerprint": fingerprint,
        "source": source,
        "来源": source,
        "status": status,
        "状态": status,
        "verified": status == ITEM_VERIFIED,
        "owner": operator,
        "hazard_id": int(hazard_id) if hazard_id else None,
        "verify_id": int(verify_id) if verify_id else None,
        "conclusion": conclusion,
        "结论": conclusion,
        "note": "",
        "created_at": _now(),
        "started_at": _now() if status == ITEM_DOING else "",
        "verified_at": _now() if status == ITEM_VERIFIED else "",
    }
    store.rows(ITEM_MODULE).append(item)
    return item, True


def _find_item(accident_id: int, *, item_id: int | None = None,
               reason: str | None = None) -> dict[str, Any] | None:
    if item_id is not None:
        for row in _items(accident_id):
            if int(row.get("id", 0) or 0) == int(item_id):
                return row
        return None
    fingerprint = _fingerprint(reason)
    if not fingerprint:
        return None
    for row in reversed(_items(accident_id)):
        if row.get("reason_fingerprint") == fingerprint:
            return row
    return None


def _verify_for_hazard(hazard: dict[str, Any]) -> dict[str, Any] | None:
    hazard_id = int(hazard.get("id", 0) or 0)
    hazard_no = _text(hazard.get("登记编号"))
    found: list[dict[str, Any]] = []
    for row in store.rows("rectify_verify"):
        if int(row.get("hazard_id", 0) or 0) == hazard_id:
            found.append(row)
        elif hazard_no and _text(row.get("对应隐患")) == hazard_no:
            found.append(row)
    for row in found:
        if row.get("status") == ACCIDENT_CONFIRMED:
            return row
    return found[0] if found else None


def _running_legacy_hazards(accident_id: int) -> list[dict[str, Any]]:
    """事故撤回后仍在执行、且尚未验收确认的联动隐患。"""
    running: list[dict[str, Any]] = []
    for hazard in store.rows("hazard_rectify"):
        if int(hazard.get("source_accident_id", 0) or 0) != int(accident_id):
            continue
        if hazard.get("status") == ACCIDENT_WITHDRAWN:
            continue
        verify = _verify_for_hazard(hazard)
        if verify is None or verify.get("status") != ACCIDENT_CONFIRMED:
            running.append(hazard)
    return running


# ---------------------------------------------------------------------------
# 状态与续办
# ---------------------------------------------------------------------------

def resume_actions(accident: dict[str, Any] | None) -> list[str]:
    """按事故实际状态给出可续办动作，供退回/冲突方接着办。"""
    if not accident:
        return []
    status = _text(accident.get("status"))
    if status == ACCIDENT_WITHDRAWN:
        accident_id = int(accident.get("id", 0) or 0)
        actions = ["事故重开"]
        # 只有确认没有仍在执行的旧排查、也没有遗留待办时才提示可直接结案。
        if not _running_legacy_hazards(accident_id) and not _open_items(accident_id):
            actions.append("结案")
        return actions
    if status == ACCIDENT_REVIEW:
        return ["复核通过", "退回复核", "补报新原因", "查看重开回执"]
    if status == ACCIDENT_REOPENED:
        return ["办理待排查原因", "核验待办原因", "结案"]
    if status == ACCIDENT_CLOSED:
        return ["查看重开回执"]
    if status == ACCIDENT_CONFIRMED:
        return ["撤回记录", "结案"]
    return ["上报事故", "提交确认", "撤回记录"]

def _conflict(accident: dict[str, Any], message: str) -> dict[str, Any]:
    status = _text(accident.get("status"))
    return {
        "ok": False,
        "message": f"{message}（当前状态：{status}）",
        "current_status": status,
        "accident": accident,
        "allowed_actions": resume_actions(accident),
        "resume": resume(accident.get("id")),
    }


def resume(accident_id: int) -> dict[str, Any]:
    """从事故的实际状态返回续办入口；不假设调用方手里的旧状态仍然有效。"""
    with _LOCK:
        accident = _accident(accident_id)
        if accident is None:
            return {"ok": False, "message": f"事故记录 {accident_id} 不存在",
                    "current_status": None, "actions": []}
        status = _text(accident.get("status"))
        latest = _latest_receipt(accident_id)
        return {
            "ok": True,
            "accident_id": int(accident_id),
            "current_status": status,
            "actions": resume_actions(accident),
            "open_reasons": [row.get("reason") for row in _open_items(accident_id)],
            "receipt": _receipt_payload(latest) if latest else None,
        }


# ---------------------------------------------------------------------------
# 旧排查迁移
# ---------------------------------------------------------------------------

def _derive_old_items(accident: dict[str, Any], receipt_id: int,
                      operator: str,
                      old_items: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """把已经在执行的旧排查挂到重开回执上：能继续的继续，已核验的不回退。"""
    created: list[dict[str, Any]] = []
    accident_id = int(accident.get("id", 0) or 0)

    if old_items:
        for spec in old_items:
            if not isinstance(spec, dict):
                continue
            reason = spec.get("reason") or spec.get("原因")
            status = _text(spec.get("status") or spec.get("状态")) or ITEM_PENDING
            if status not in (ITEM_PENDING, ITEM_DOING, ITEM_VERIFIED, ITEM_CANCELLED):
                status = ITEM_PENDING
            item, made = _ensure_item(
                accident_id, receipt_id, _text(reason), SOURCE_OLD, operator,
                status=status,
                hazard_id=spec.get("hazard_id"),
                verify_id=spec.get("verify_id"),
                conclusion=_text(spec.get("conclusion") or spec.get("结论")),
            )
            if item and made:
                created.append(item)
        return created

    hazards = [
        row for row in store.rows("hazard_rectify")
        if int(row.get("source_accident_id", 0) or 0) == accident_id
    ]
    if hazards:
        for hazard in hazards:
            reason = _text(hazard.get("隐患描述")) or _text(accident.get("初步原因"))
            verify = _verify_for_hazard(hazard)
            if verify is not None and verify.get("status") == ACCIDENT_CONFIRMED:
                status = ITEM_VERIFIED
                conclusion = _text(verify.get("验收结论")) or "验收已确认"
            elif hazard.get("status") == ACCIDENT_CONFIRMED:
                status = ITEM_DOING
                conclusion = ""
            else:
                status = ITEM_PENDING
                conclusion = ""
            item, made = _ensure_item(
                accident_id, receipt_id, reason, SOURCE_OLD, operator,
                status=status,
                hazard_id=hazard.get("id"),
                verify_id=(verify or {}).get("id"),
                conclusion=conclusion,
            )
            if item and made:
                created.append(item)
        return created

    # 没有关联隐患时，至少保留同一事故的原始原因，表示旧排查仍在执行。
    fallback = _text(accident.get("初步原因")) or f"{_text(accident.get('事故类型'))}原排查原因"
    item, made = _ensure_item(
        accident_id, receipt_id, fallback, SOURCE_OLD, operator,
        status=ITEM_DOING,
    )
    if item and made:
        created.append(item)
    return created


# ---------------------------------------------------------------------------
# 事故重开
# ---------------------------------------------------------------------------

def _new_receipt(accident: dict[str, Any], reason: str, operator: str, *,
                 request_id: str | None, mode: str) -> dict[str, Any]:
    accident_id = int(accident.get("id", 0) or 0)
    attempt = len(_receipts(accident_id)) + 1
    receipt_no = f"ARCP-{accident_id:04d}-{attempt:02d}"
    receipt = {
        "id": _next_id(RECEIPT_MODULE),
        "accident_id": accident_id,
        "receipt_no": receipt_no,
        "回执编号": receipt_no,
        "登记编号": _text(accident.get("登记编号")),
        "事故类型": accident.get("事故类型"),
        "发生时间": accident.get("发生时间"),
        "mine_id": accident.get("mine_id"),
        "reason": reason,
        "理由": reason,
        "reason_fingerprint": _fingerprint(reason),
        "status": REVIEW,
        "状态": REVIEW,
        "operator": operator,
        "经办人": operator,
        "request_id": request_id,
        "attempt": attempt,
        "mode": mode,
        "conclusion": "",
        "复核结论": "",
        "reviewer": "",
        "复核人": "",
        "return_reason": "",
        "退回理由": "",
        "returned_by": "",
        "returned_at": "",
        "created_at": _now(),
        "reviewed_at": "",
        "closed_at": "",
    }
    store.rows(RECEIPT_MODULE).append(receipt)
    return receipt


def _reopen_result(accident: dict[str, Any], receipt: dict[str, Any], *,
                   message: str, reused: bool = False,
                   supplementary: bool = False,
                   created_items: list[dict[str, Any]] | None = None,
                   reused_items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    items = _items(int(accident.get("id", 0) or 0))
    status = _text(accident.get("status"))
    return {
        "ok": True,
        "message": message,
        "accident": accident,
        "receipt": _receipt_payload(receipt),
        "items": [dict(row) for row in items],
        "created_items": [dict(row) for row in (created_items or [])],
        "reused_items": [dict(row) for row in (reused_items or [])],
        "reused": reused,
        "supplementary": supplementary,
        "current_status": status,
        "reopen_initiated": True,
        "reopened": status == ACCIDENT_REOPENED,
        "pending_reasons": [row.get("reason") for row in _open_items(int(accident.get("id", 0) or 0))],
        "allowed_actions": resume_actions(accident),
    }


def _claim_idempotent(accident_id: int, request_id: str | None,
                      fingerprint: str) -> dict[str, Any] | None:
    """检查同一请求或同一原因是否已经办理过，返回可复用的回执。

    已退回/已关闭的回执不参与复用：退回后必须补材料重新提交，关闭后不得重开。
    """
    if request_id:
        for receipt in _receipts(accident_id):
            if (receipt.get("request_id") == request_id
                    and receipt.get("status") in (REVIEW, EFFECTIVE)):
                return receipt
    for receipt in reversed(_receipts(accident_id)):
        if receipt.get("reason_fingerprint") == fingerprint and receipt.get("status") in (
            REVIEW, EFFECTIVE,
        ):
            return receipt
    return None


def reopen_accident(accident_id: int, *, reason: str,
                    operator: str = "值班员",
                    new_reasons: list[str] | None = None,
                    old_items: list[dict[str, Any]] | None = None,
                    request_id: str | None = None) -> dict[str, Any]:
    """对已撤回事故办理重开，保持同一笔真实事故并出具带理由的回执。

    幂等规则：同一 request_id（或同一理由指纹的未关闭回执）重试时复用原
    回执，不新增回执、不重复生成原因待办。
    """
    with _LOCK:
        accident = _accident(accident_id)
        if accident is None:
            return {"ok": False, "message": f"事故记录 {accident_id} 不存在",
                    "current_status": None, "allowed_actions": []}

        status = _text(accident.get("status"))
        reason = _text(reason)
        fingerprint = _fingerprint(reason)

        existing = _claim_idempotent(accident_id, request_id, fingerprint) if fingerprint else None
        if existing is not None:
            if status == ACCIDENT_WITHDRAWN:
                # 重试仍然要推进到复核中，但复用原回执和原待办。
                accident["status"] = ACCIDENT_REVIEW
                accident["pending"] = True
                accident["复开回执"] = existing.get("receipt_no")
                accident["复开状态"] = existing.get("status")
            return _reopen_result(
                accident, existing, reused=True,
                message=f"同一请求/原因已办理，复用回执 {existing.get('receipt_no')}，不重复生成待办",
            )

        if not reason:
            return {
                "ok": False,
                "message": "事故重开必须填写理由",
                "current_status": status,
                "accident": accident,
                "allowed_actions": resume_actions(accident),
            }

        if status == ACCIDENT_CLOSED:
            return _conflict(accident, "事故已结案，不能再办理重开")
        if status == ACCIDENT_REOPENED:
            return _conflict(accident, "事故已经重开，请按实际状态继续办理待排查原因")
        if status not in (ACCIDENT_WITHDRAWN, ACCIDENT_REVIEW):
            return _conflict(accident, "该事故当前状态不允许办理事故重开")

        supplementary = status == ACCIDENT_REVIEW
        receipt = _new_receipt(
            accident, reason, operator, request_id=request_id,
            mode="补报原因" if supplementary else "首次重开",
        )

        created_items: list[dict[str, Any]] = []
        reused_items: list[dict[str, Any]] = []
        if not supplementary:
            created_items.extend(_derive_old_items(accident, int(receipt["id"]), operator, old_items))

        for extra in (new_reasons or []):
            extra = _text(extra)
            if not extra:
                continue
            item, made = _ensure_item(
                accident_id, int(receipt["id"]), extra, SOURCE_NEW, operator,
                status=ITEM_PENDING,
            )
            if item is None:
                continue
            (created_items if made else reused_items).append(item)

        if not _items(accident_id):
            # 没有任何旧排查、也没有新材料原因时，保留原事故原因作为待排查项。
            item, made = _ensure_item(
                accident_id, int(receipt["id"]),
                _text(accident.get("初步原因")) or "原事故原因复核",
                SOURCE_OLD, operator, status=ITEM_DOING,
            )
            if item and made:
                created_items.append(item)

        accident["status"] = ACCIDENT_REVIEW
        accident["pending"] = True
        accident["abnormal"] = True
        accident["复开回执"] = receipt["receipt_no"]
        accident["复开状态"] = REVIEW

        _record_event(accident_id, "事故重开", operator, reason, {
            "receipt_id": receipt["id"],
            "receipt_no": receipt["receipt_no"],
            "supplementary": supplementary,
            "created_items": [row.get("reason") for row in created_items],
            "reused_items": [row.get("reason") for row in reused_items],
        })

        prefix = "已补报新材料遗漏原因" if supplementary else "事故已重开并进入复核"
        return _reopen_result(
            accident, receipt,
            supplementary=supplementary,
            message=f"{prefix}，回执 {receipt['receipt_no']} 已出具（理由：{reason}）",
            created_items=created_items,
            reused_items=reused_items,
        )


# ---------------------------------------------------------------------------
# 复核通过 / 退回 / 结案
# ---------------------------------------------------------------------------

def approve_reopen(accident_id: int, *, receipt_id: int | None = None,
                   conclusion: str = "复核通过，按原因继续排查",
                   operator: str = "值班员") -> dict[str, Any]:
    with _LOCK:
        accident = _accident(accident_id)
        if accident is None:
            return {"ok": False, "message": f"事故记录 {accident_id} 不存在"}
        status = _text(accident.get("status"))

        if status == ACCIDENT_REOPENED:
            latest = _latest_receipt(accident_id, (EFFECTIVE,))
            if latest is not None and (receipt_id is None or int(latest["id"]) == int(receipt_id)):
                return {
                    "ok": True, "reused": True,
                    "message": f"事故已重开，回执 {latest.get('receipt_no')} 已生效",
                    "accident": accident, "receipt": _receipt_payload(latest),
                    "current_status": status, "reopened": True,
                    "allowed_actions": resume_actions(accident),
                }
            return _conflict(accident, "事故已经重开，不能重复复核")

        if status != ACCIDENT_REVIEW:
            return _conflict(accident, "该事故当前状态不允许复核通过")

        receipt = _receipt_by_id(accident_id, receipt_id) or _latest_receipt(accident_id, (REVIEW,))
        if receipt is None:
            # 退回后按实际状态续办：若已补报新材料，复核最新一份待复核回执即可。
            returned = _latest_receipt(accident_id, (RETURNED,))
            extra = f"，回执 {returned.get('receipt_no')} 已退回，需重新提交" if returned else ""
            return _conflict(accident, f"没有待复核的重开回执{extra}")
        if receipt.get("status") != REVIEW:
            return _conflict(accident, f"回执 {receipt.get('receipt_no')} 当前为{receipt.get('status')}，不能复核通过")

        conclusion = _text(conclusion) or "复核通过，按原因继续排查"
        receipt["status"] = EFFECTIVE
        receipt["状态"] = EFFECTIVE
        receipt["conclusion"] = conclusion
        receipt["复核结论"] = conclusion
        receipt["reviewer"] = operator
        receipt["复核人"] = operator
        receipt["reviewed_at"] = _now()

        # 同一事故的其它待复核回执随主回执一并生效。
        for other in _receipts(accident_id):
            if other is receipt:
                continue
            if other.get("status") == REVIEW:
                other["status"] = EFFECTIVE
                other["状态"] = EFFECTIVE
                other["reviewer"] = operator
                other["复核人"] = operator
                other["reviewed_at"] = _now()
                other["conclusion"] = other.get("conclusion") or "随主回执生效"
                other["复核结论"] = other.get("conclusion")

        accident["status"] = ACCIDENT_REOPENED
        accident["pending"] = True
        accident["abnormal"] = True
        accident["复开回执"] = receipt["receipt_no"]
        accident["复开状态"] = EFFECTIVE
        accident["复开结论"] = conclusion
        accident["待排查原因"] = "、".join(
            _text(row.get("reason")) for row in _open_items(accident_id)
        )

        _record_event(accident_id, "复核通过", operator, conclusion, {
            "receipt_id": receipt["id"], "receipt_no": receipt["receipt_no"],
        })
        return {
            "ok": True,
            "message": f"事故已重开，回执 {receipt['receipt_no']} 已生效",
            "accident": accident,
            "receipt": _receipt_payload(receipt),
            "items": [dict(row) for row in _items(accident_id)],
            "current_status": ACCIDENT_REOPENED,
            "reopened": True,
            "pending_reasons": [row.get("reason") for row in _open_items(accident_id)],
            "allowed_actions": resume_actions(accident),
        }


def return_reopen(accident_id: int, *, reason: str = "",
                  operator: str = "值班员") -> dict[str, Any]:
    """退回重开回执：事故停在原复核环节，退回者可按实际状态续办。"""
    with _LOCK:
        accident = _accident(accident_id)
        if accident is None:
            return {"ok": False, "message": f"事故记录 {accident_id} 不存在"}
        status = _text(accident.get("status"))
        if status != ACCIDENT_REVIEW:
            return _conflict(accident, "该事故当前状态不在复核环节，不能退回")
        receipt = _latest_receipt(accident_id, (REVIEW,))
        if receipt is None:
            return _conflict(accident, "没有待复核的重开回执可退回")

        reason = _text(reason) or "复核材料不足，退回补充"
        receipt["status"] = RETURNED
        receipt["状态"] = RETURNED
        receipt["return_reason"] = reason
        receipt["退回理由"] = reason
        receipt["returned_by"] = operator
        receipt["returned_at"] = _now()

        accident["status"] = ACCIDENT_REVIEW
        accident["pending"] = True
        accident["复开状态"] = RETURNED

        _record_event(accident_id, "退回复核", operator, reason, {
            "receipt_id": receipt["id"], "receipt_no": receipt["receipt_no"],
        })
        return {
            "ok": True,
            "message": f"重开回执 {receipt['receipt_no']} 已退回，事故仍在复核环节",
            "accident": accident,
            "receipt": _receipt_payload(receipt),
            "current_status": ACCIDENT_REVIEW,
            "reopened": False,
            "allowed_actions": resume_actions(accident),
            "return_reason": reason,
        }


def close_accident(accident_id: int, *, reason: str = "",
                   operator: str = "值班员") -> dict[str, Any]:
    """事故结案：与重开互斥，只允许一个可执行状态，待办未清时退回续办。"""
    with _LOCK:
        accident = _accident(accident_id)
        if accident is None:
            return {"ok": False, "message": f"事故记录 {accident_id} 不存在"}
        status = _text(accident.get("status"))

        if status == ACCIDENT_CLOSED:
            return {
                "ok": True, "reused": True, "message": "事故已结案",
                "accident": accident, "current_status": status,
                "reopened": False, "allowed_actions": resume_actions(accident),
            }
        if status in (ACCIDENT_DRAFT, ACCIDENT_PENDING):
            return _conflict(accident, "事故尚未确认，不能结案")

        # 复核尚未结论时不允许结案：重开与结案并发办理只留一个可执行状态。
        if status == ACCIDENT_REVIEW:
            return _conflict(accident, "事故重开仍在复核环节，请先复核通过或退回，不能直接结案")

        # 已撤回事故若班组还在执行旧排查，也不能绕开重开直接结案。
        if status == ACCIDENT_WITHDRAWN:
            running = _running_legacy_hazards(accident_id)
            if running:
                reasons = "、".join(_text(row.get("隐患描述")) for row in running)
                return {
                    "ok": False,
                    "message": f"班组仍在执行旧排查（{reasons}），不能直接结案，请先办理事故重开（当前状态：{status}）",
                    "current_status": status,
                    "accident": accident,
                    "allowed_actions": resume_actions(accident),
                    "running_hazards": [dict(row) for row in running],
                    "resume": resume(accident_id),
                }

        open_items = _open_items(accident_id)
        if open_items:
            reasons = "、".join(_text(row.get("reason")) for row in open_items)
            return {
                "ok": False,
                "message": f"仍有 {len(open_items)} 项原因未核验（{reasons}），不能结案，请继续办理（当前状态：{status}）",
                "current_status": status,
                "accident": accident,
                "allowed_actions": resume_actions(accident),
                "pending_reasons": [row.get("reason") for row in open_items],
                "unverified_items": [_item_view(row) for row in open_items],
                "resume": resume(accident_id),
            }

        if status not in (ACCIDENT_WITHDRAWN, ACCIDENT_REVIEW, ACCIDENT_REOPENED, ACCIDENT_CONFIRMED):
            return _conflict(accident, "该事故当前状态不允许结案")

        accident["status"] = ACCIDENT_CLOSED
        accident["pending"] = False
        accident["abnormal"] = False
        accident["结案理由"] = _text(reason) or "事故处理完毕"
        accident["结案时间"] = _now()
        accident["复开状态"] = CLOSED_RECEIPT
        for receipt in _receipts(accident_id):
            if receipt.get("status") == REVIEW:
                receipt["status"] = CLOSED_RECEIPT
                receipt["状态"] = CLOSED_RECEIPT
                receipt["closed_at"] = _now()

        _record_event(accident_id, "结案", operator, _text(reason), {})
        return {
            "ok": True,
            "message": f"事故 {accident.get('登记编号')} 已结案",
            "accident": accident,
            "current_status": ACCIDENT_CLOSED,
            "reopened": False,
            "allowed_actions": resume_actions(accident),
        }


# ---------------------------------------------------------------------------
# 原因待办：续办、核验
# ---------------------------------------------------------------------------

def progress_item(accident_id: int, *, item_id: int | None = None,
                  reason: str | None = None,
                  operator: str = "班组", note: str = "") -> dict[str, Any]:
    """班组从待排查的原因实际着手续办；已核验的原因不能被改回未办。"""
    with _LOCK:
        accident = _accident(accident_id)
        if accident is None:
            return {"ok": False, "message": f"事故记录 {accident_id} 不存在"}
        status = _text(accident.get("status"))
        if status == ACCIDENT_CLOSED:
            return _conflict(accident, "事故已结案，不能再办理原因待办")
        if status not in (ACCIDENT_WITHDRAWN, ACCIDENT_REVIEW, ACCIDENT_REOPENED):
            return _conflict(accident, "该事故当前状态不允许办理原因待办")

        item = _find_item(accident_id, item_id=item_id, reason=reason)
        if item is None:
            return {
                "ok": False,
                "message": "未找到要续办的原因待办",
                "current_status": status,
                "accident": accident,
                "allowed_actions": resume_actions(accident),
            }
        if item.get("status") == ITEM_VERIFIED:
            return {
                "ok": False,
                "reused": True,
                "message": "该原因已核验，不能改回未办；如需新增遗漏原因请补报",
                "current_status": status,
                "item": _item_view(item),
                "accident": accident,
                "allowed_actions": resume_actions(accident),
            }
        if item.get("status") == ITEM_CANCELLED:
            return {
                "ok": False,
                "message": "该原因已撤销，不能继续办理",
                "current_status": status,
                "item": _item_view(item),
                "accident": accident,
            }

        _set_item_status(item, ITEM_DOING, operator=operator, note=note or item.get("note", ""))
        _record_event(accident_id, "续办排查", operator, _text(item.get("reason")), {
            "item_id": item["id"],
        })
        return {
            "ok": True,
            "message": f"已从待排查原因「{item.get('reason')}」着手续办",
            "accident": accident,
            "item": _item_view(item),
            "current_status": status,
            "pending_reasons": [row.get("reason") for row in _open_items(accident_id)],
        }


def verify_item(accident_id: int, *, item_id: int | None = None,
                reason: str | None = None,
                conclusion: str = "排查完成，验收合格",
                operator: str = "值班员",
                verify_id: int | None = None,
                note: str = "") -> dict[str, Any]:
    """办理一项原因待办；已核验的幂等复用，不回退、不重复建待办。"""
    with _LOCK:
        accident = _accident(accident_id)
        if accident is None:
            return {"ok": False, "message": f"事故记录 {accident_id} 不存在"}
        status = _text(accident.get("status"))
        if status == ACCIDENT_CLOSED:
            return _conflict(accident, "事故已结案，不能再核验原因")

        item = _find_item(accident_id, item_id=item_id, reason=reason)
        if item is None:
            # 撤回/复核窗口允许班组先提交旧排查验收，重开时沿用；事故已重开后
            # 不再接受来历不明的原因，必须按已登记的原因待办办理。
            if status not in (ACCIDENT_WITHDRAWN, ACCIDENT_REVIEW):
                return _conflict(accident, "未找到该原因待办，请按已登记的原因办理")
            if not _text(reason):
                return {
                    "ok": False,
                    "message": "未找到要核验的原因；请提供原因或原因待办编号",
                    "current_status": status,
                    "accident": accident,
                }
            # 窗口期：撤回后班组直接提交旧排查验收，先记账，重开时复用该记录。
            item, made = _ensure_item(
                accident_id, None, _text(reason), SOURCE_OLD, operator,
                status=ITEM_VERIFIED,
                verify_id=verify_id,
                conclusion=_text(conclusion),
            )
            if item is not None:
                _record_event(accident_id, "核验原因（撤回窗口）", operator,
                              _text(reason), {"item_id": item.get("id")})
                return {
                    "ok": True,
                    "message": f"已登记旧排查验收「{item.get('reason')}」，重开时继续沿用",
                    "accident": accident,
                    "item": _item_view(item),
                    "current_status": status,
                    "pending_reasons": [row.get("reason") for row in _open_items(accident_id)],
                }
            return {"ok": False, "message": "无法核验该原因", "current_status": status}

        if item.get("status") == ITEM_VERIFIED:
            if verify_id and not item.get("verify_id"):
                item["verify_id"] = int(verify_id)
            return {
                "ok": True,
                "reused": True,
                "message": f"原因「{item.get('reason')}」已核验，不重复办理也不回退",
                "accident": accident,
                "item": _item_view(item),
                "current_status": status,
                "pending_reasons": [row.get("reason") for row in _open_items(accident_id)],
            }
        if item.get("status") == ITEM_CANCELLED:
            return {
                "ok": False,
                "message": "该原因已撤销，不能核验",
                "current_status": status,
                "item": _item_view(item),
                "accident": accident,
            }

        _set_item_status(item, ITEM_VERIFIED, conclusion=_text(conclusion),
                         verify_id=verify_id, operator=operator, note=note)
        _record_event(accident_id, "核验原因", operator, _text(item.get("reason")), {
            "item_id": item["id"], "conclusion": conclusion,
        })
        open_reasons = [row.get("reason") for row in _open_items(accident_id)]
        return {
            "ok": True,
            "message": f"原因「{item.get('reason')}」已核验",
            "accident": accident,
            "item": _item_view(item),
            "current_status": status,
            "pending_reasons": open_reasons,
            "all_verified": not open_reasons,
            "allowed_actions": resume_actions(accident),
        }


# ---------------------------------------------------------------------------
# 查询 / 对账
# ---------------------------------------------------------------------------

def list_receipts() -> dict[str, Any]:
    with _LOCK:
        payload = [_receipt_payload(row) for row in
                   sorted(store.rows(RECEIPT_MODULE), key=lambda item: int(item.get("id", 0) or 0))]
        return {"ok": True, "items": payload, "total": len(payload)}


def status_snapshot(accident_id: int) -> dict[str, Any]:
    """事故重开全貌：是否发起、是否已生效、各原因真实待处理状态。"""
    with _LOCK:
        accident = _accident(accident_id)
        if accident is None:
            return {"ok": False, "message": f"事故记录 {accident_id} 不存在"}
        receipts = _receipts(accident_id)
        items = _items(accident_id)
        open_items = [row for row in items if row.get("status") in OPEN_ITEM_STATUSES]
        status = _text(accident.get("status"))
        effective = _latest_receipt(accident_id, (EFFECTIVE,))
        review = _latest_receipt(accident_id, (REVIEW,))
        current = effective or review or (receipts[-1] if receipts else None)
        return {
            "ok": True,
            "accident_id": int(accident_id),
            "登记编号": accident.get("登记编号"),
            "status": status,
            "current_status": status,
            "reopen_initiated": bool(receipts),
            "reopened": status == ACCIDENT_REOPENED or effective is not None,
            "receipt": _receipt_payload(current) if current else None,
            "receipts": [_receipt_payload(row) for row in receipts],
            "reasons": [_item_view(row) for row in items],
            "pending_reasons": [row.get("reason") for row in open_items],
            "verified_reasons": [row.get("reason") for row in items
                                 if row.get("status") == ITEM_VERIFIED],
            "unverified_items": [_item_view(row) for row in open_items],
            "all_verified": not open_items,
            "allowed_actions": resume_actions(accident),
            "accident": accident,
        }


def reconcile(accident_id: int) -> dict[str, Any]:
    """隐患整改核对重开回执与验收，并把复开结论回写到事故待办。

    - 只把验收已确认的旧排查向上标记为已核验，绝不把已核验改回未办；
    - 回执结论、已核验原因、待排查原因一起回写事故记录；
    - 返回事故是否成功重开以及每个原因的真实待处理状态。
    """
    with _LOCK:
        accident = _accident(accident_id)
        if accident is None:
            return {"ok": False, "message": f"事故记录 {accident_id} 不存在"}

        receipts = _receipts(accident_id)
        items = _items(accident_id)
        pulled: list[dict[str, Any]] = []

        for item in items:
            if item.get("status") in (ITEM_VERIFIED, ITEM_CANCELLED):
                continue
            hazard_id = item.get("hazard_id")
            hazard = None
            if hazard_id:
                hazard = store.find("hazard_rectify", int(hazard_id))
            if hazard is None:
                continue
            verify = _verify_for_hazard(hazard)
            if verify is None:
                continue
            if verify.get("status") == ACCIDENT_CONFIRMED:
                _set_item_status(
                    item, ITEM_VERIFIED,
                    conclusion=_text(verify.get("验收结论")) or "验收已确认",
                    verify_id=verify.get("id"),
                    operator="验收回写",
                )
                pulled.append(item)
            elif item.get("status") == ITEM_PENDING:
                _set_item_status(item, ITEM_DOING, operator="验收回写",
                                 note="验收记录待确认")

        items = _items(accident_id)
        open_items = [row for row in items if row.get("status") in OPEN_ITEM_STATUSES]
        verified_items = [row for row in items if row.get("status") == ITEM_VERIFIED]
        effective = _latest_receipt(accident_id, (EFFECTIVE,))
        review = _latest_receipt(accident_id, (REVIEW,))
        current = effective or review or (receipts[-1] if receipts else None)
        status = _text(accident.get("status"))

        conclusion = ""
        if effective is not None:
            conclusion = _text(effective.get("conclusion")) or _text(effective.get("reason"))
        elif review is not None:
            conclusion = f"复核中：{_text(review.get('reason'))}"

        accident["复开回执"] = _text((current or {}).get("receipt_no"))
        accident["复开结论"] = conclusion
        accident["待排查原因"] = "、".join(_text(row.get("reason")) for row in open_items)
        accident["已核验原因"] = "、".join(_text(row.get("reason")) for row in verified_items)
        accident["复开状态"] = _text((current or {}).get("status"))

        # 复开结论回写到事故待办，班组续办时能看到依据而不必再翻回执。
        current_id = int((current or {}).get("id", 0) or 0)
        for item in items:
            if item.get("receipt_id") in (None, current_id):
                item["复开结论"] = conclusion
                item["复开回执"] = _text((current or {}).get("receipt_no"))

        issues: list[str] = []
        if not receipts:
            issues.append("事故尚未发起重开")
        if status == ACCIDENT_WITHDRAWN and receipts:
            issues.append("存在重开回执但事故仍为已撤回，重开未生效")
        if status == ACCIDENT_REVIEW:
            issues.append("重开仍在复核中，尚未形成已重开结论")
        if status == ACCIDENT_REOPENED and effective is None:
            issues.append("事故已重开但没有已生效的复开回执")
        if effective is not None and current is not None and current is not effective:
            issues.append("最新回执未生效，沿用此前已生效回执的结论")

        return {
            "ok": True,
            "accident_id": int(accident_id),
            "accident": accident,
            "current_status": status,
            "reopen_initiated": bool(receipts),
            "accident_reopened": status == ACCIDENT_REOPENED,
            "reopened": status == ACCIDENT_REOPENED or effective is not None,
            "receipt": _receipt_payload(current) if current else None,
            "receipt_status": _text((current or {}).get("status")),
            "conclusion": conclusion,
            "reasons": [_item_view(row) for row in items],
            "pending_reasons": [row.get("reason") for row in open_items],
            "verified_reasons": [row.get("reason") for row in verified_items],
            "unverified_items": [_item_view(row) for row in open_items],
            "reconciled_items": [_item_view(row) for row in pulled],
            "all_verified": not open_items,
            "issues": issues,
            "allowed_actions": resume_actions(accident),
        }


def receipt_for_accident(accident_id: int) -> dict[str, Any]:
    snapshot = status_snapshot(accident_id)
    if not snapshot.get("ok"):
        return snapshot
    return {
        "ok": True,
        "accident_id": int(accident_id),
        "receipt": snapshot.get("receipt"),
        "receipts": snapshot.get("receipts", []),
        "status": snapshot.get("status"),
        "reopen_initiated": snapshot.get("reopen_initiated"),
        "reopened": snapshot.get("reopened"),
    }


def receipts_for_hazard(hazard_id: int) -> dict[str, Any]:
    """隐患整改视角：核对本隐患对应的重开回执、验收和原因待办。"""
    with _LOCK:
        hazard = store.find("hazard_rectify", int(hazard_id))
        if hazard is None:
            return {"ok": False, "message": f"隐患单 {hazard_id} 不存在"}
        accident_id = int(hazard.get("source_accident_id", 0) or 0)
        verification = _verify_for_hazard(hazard)
        if not accident_id:
            return {
                "ok": True,
                "hazard": hazard,
                "accident_id": None,
                "receipt": None,
                "verification": verification,
                "items": [],
                "message": "该隐患未关联事故，无复开回执",
            }
        result = reconcile(accident_id)
        items = [
            row for row in _items(accident_id)
            if int(row.get("hazard_id", 0) or 0) == int(hazard_id)
            or _fingerprint(row.get("reason")) == _fingerprint(hazard.get("隐患描述"))
        ]
        return {
            "ok": True,
            "hazard": hazard,
            "accident_id": accident_id,
            "accident": result.get("accident"),
            "receipt": result.get("receipt"),
            "receipt_status": result.get("receipt_status"),
            "conclusion": result.get("conclusion"),
            "verification": verification,
            "items": [_item_view(row) for row in items],
            "reconciled": result,
        }
