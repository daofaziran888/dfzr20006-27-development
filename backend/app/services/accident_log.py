"""事故上报领域服务：常规上报动作之外，提供已撤回事故的重开入口。

重开、复核、退回、结案和原因待办的真实逻辑在 ``accident_reopen`` 里；
这里只做动作分派，保证状态流转仍然只发生在 services 层。
"""
from __future__ import annotations

from typing import Any

from app.services import accident_reopen
from app.services.base import BaseModuleService


class AccidentLogService(BaseModuleService):
    MODULE = "accident_log"
    ENTITY = "事故记录"
    OPERATION_TERM = "上报事故"
    LIST_FIELDS = ["事故类型", "发生时间", "伤亡人数", "初步原因", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["事故类型", "发生时间", "伤亡人数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "复核中", "已重开", "已结案", "已撤回"]
    ACTION_RULES = {
        "上报事故": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "事故重开": "复核中",
        "补报新原因": "复核中",
        "复核通过": "已重开",
        "退回复核": "复核中",
        "结案": "已结案",
    }
    NEGATIVE_ACTIONS: list[str] = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        context = context or {}
        if action in ("事故重开", "补报新原因"):
            result = accident_reopen.reopen_accident(
                entry_id,
                reason=str(context.get("reason") or context.get("理由") or context.get("remark") or ""),
                operator=str(context.get("operator") or "值班员"),
                new_reasons=context.get("new_reasons") or [],
                old_items=context.get("old_items") or [],
                request_id=context.get("request_id"),
            )
            return (result.get("accident"), result.get("message", "")) if result.get("ok") else (None, result.get("message", ""))
        if action == "复核通过":
            result = accident_reopen.approve_reopen(
                entry_id,
                receipt_id=context.get("receipt_id"),
                conclusion=str(context.get("conclusion") or "复核通过，按原因继续排查"),
                operator=str(context.get("operator") or "值班员"),
            )
            return (result.get("accident"), result.get("message", "")) if result.get("ok") else (None, result.get("message", ""))
        if action == "退回复核":
            result = accident_reopen.return_reopen(
                entry_id,
                reason=str(context.get("reason") or context.get("remark") or ""),
                operator=str(context.get("operator") or "值班员"),
            )
            return (result.get("accident"), result.get("message", "")) if result.get("ok") else (None, result.get("message", ""))
        if action == "结案":
            result = accident_reopen.close_accident(
                entry_id,
                reason=str(context.get("reason") or context.get("remark") or ""),
                operator=str(context.get("operator") or "值班员"),
            )
            return (result.get("accident"), result.get("message", "")) if result.get("ok") else (None, result.get("message", ""))
        return super().run_action(entry_id, action, context)
