"""跨模块业务流程API端点。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Query

from app import business_rules as br
from app.schemas import (
    AccidentClosePayload,
    AccidentItemPayload,
    AccidentReopenPayload,
    AccidentReviewPayload,
    ActionResult,
)
from app.services import accident_reopen as reopen_service
from app.store import store

router = APIRouter(prefix="/api/cross", tags=["跨模块流程"])


# ---- Flow 1: 矿山登记 → 证照管理 → 井巷设计 ----

@router.get("/mine-to-license/{mine_id}")
def mine_to_license(mine_id: int) -> dict:
    """检查矿山登记状态以供证照审批。"""
    return br.flow_mine_to_license(mine_id)


@router.get("/license-to-shaft/{mine_id}")
def license_to_shaft(mine_id: int) -> dict:
    """检查井巷设计前置条件（矿山确认+有效证照）。"""
    return br.flow_license_to_shaft(mine_id)


# ---- Flow 2: 井巷设计 → 通风系统 → 瓦斯监测 ----

@router.get("/shaft-to-ventilation/{shaft_id}")
def shaft_to_ventilation(shaft_id: int) -> dict:
    return br.flow_shaft_to_ventilation(shaft_id)


@router.get("/ventilation-to-gas/{vent_id}")
def ventilation_to_gas(vent_id: int) -> dict:
    return br.flow_ventilation_to_gas(vent_id)


# ---- Flow 3: 瓦斯监测 → 巡检计划 → 巡检记录 ----

@router.get("/gas-thresholds")
def gas_thresholds() -> dict:
    """获取所有超阈值的瓦斯监测记录。"""
    alerts = br.check_gas_thresholds()
    return {"count": len(alerts), "alerts": alerts}


@router.post("/gas-trigger-inspect/{gas_id}")
def gas_trigger_inspect(gas_id: int) -> dict:
    """瓦斯超阈值时自动生成巡检计划。"""
    return br.gas_trigger_inspect_plan(gas_id)


# ---- Flow 4: 巡检记录 → 隐患整改 ----

@router.post("/inspect-to-hazard/{log_id}")
def inspect_to_hazard(log_id: int) -> dict:
    """巡检不合格时自动生成隐患整改记录。"""
    return br.inspect_log_to_hazard(log_id)


# ---- Flow 5: 隐患整改 → 整改验收 ----

@router.get("/hazard-verify/{hazard_id}")
def hazard_verify(hazard_id: int) -> dict:
    """检查整改验收条件。"""
    return br.verify_hazard_rectify(hazard_id)


# ---- Flow 6: 应急预案 → 演练记录 → 安全培训 ----

@router.get("/plan-to-drill/{plan_id}")
def plan_to_drill(plan_id: int) -> dict:
    return br.flow_plan_to_drill(plan_id)


@router.get("/drill-to-training/{drill_id}")
def drill_to_training(drill_id: int) -> dict:
    return br.drill_to_training(drill_id)


# ---- Flow 7: 设备检测 → 物资供应 ----

@router.post("/equip-to-supply/{inspect_id}")
def equip_to_supply(inspect_id: int) -> dict:
    """设备检测不合格时自动生成物资供应申请。"""
    return br.equip_inspect_to_supply(inspect_id)


# ---- Flow 8: 事故上报 → 隐患整改 → 闭坑审查 ----

@router.post("/accident-to-hazard/{accident_id}")
def accident_to_hazard(accident_id: int) -> dict:
    """事故上报后自动创建隐患整改。"""
    return br.accident_to_hazard(accident_id)


# ---- Flow 11: 事故重开 → 隐患整改 / 整改验收 ----

@router.get("/accident-reopen/{accident_id}")
def accident_reopen_status(accident_id: int) -> dict:
    """读取事故重开回执和各原因真实待处理状态。"""
    return br.reopen_receipt_for_accident(accident_id)


@router.post("/accident-reopen/{accident_id}")
def accident_reopen(accident_id: int, payload: AccidentReopenPayload | None = None) -> dict:
    """对已撤回事故办理事故重开，出具带理由的整改复开回执。"""
    payload = payload or AccidentReopenPayload()
    return reopen_service.reopen_accident(
        accident_id,
        reason=payload.reason or payload.理由 or payload.remark or "",
        operator=payload.operator,
        new_reasons=payload.new_reasons,
        old_items=payload.old_items,
        request_id=payload.request_id,
    )


@router.post("/accident-reopen/{accident_id}/approve")
def accident_reopen_approve(accident_id: int,
                            payload: AccidentReviewPayload | None = None) -> dict:
    """复核通过：回执生效，事故进入已重开，原因待办保持真实状态。"""
    payload = payload or AccidentReviewPayload()
    return reopen_service.approve_reopen(
        accident_id,
        receipt_id=payload.receipt_id,
        conclusion=payload.conclusion,
        operator=payload.operator,
    )


@router.post("/accident-reopen/{accident_id}/return")
def accident_reopen_return(accident_id: int,
                           payload: AccidentReviewPayload | None = None) -> dict:
    """退回重开回执：事故停在原复核环节，退回者可按实际状态续办。"""
    payload = payload or AccidentReviewPayload()
    return reopen_service.return_reopen(
        accident_id,
        reason=payload.reason or payload.remark or "",
        operator=payload.operator,
    )


@router.post("/accident-reopen/{accident_id}/close")
def accident_close(accident_id: int,
                   payload: AccidentClosePayload | None = None) -> dict:
    """事故结案；与重开互斥，有待排查原因时拒绝并按实际状态续办。"""
    payload = payload or AccidentClosePayload()
    return reopen_service.close_accident(
        accident_id,
        reason=payload.reason or payload.remark or "",
        operator=payload.operator,
    )


@router.get("/accident-reopen/{accident_id}/receipts")
def accident_reopen_receipts(accident_id: int) -> dict:
    """事故的全部整改复开回执。"""
    return reopen_service.receipt_for_accident(accident_id)


@router.get("/accident-reopen/{accident_id}/resume")
def accident_reopen_resume(accident_id: int) -> dict:
    """按事故实际状态返回续办动作。"""
    return br.resume_accident(accident_id)


@router.post("/accident-reopen/{accident_id}/items/progress")
def accident_item_progress(accident_id: int,
                           payload: AccidentItemPayload | None = None) -> dict:
    """班组从待排查的原因实际着手续办。"""
    payload = payload or AccidentItemPayload()
    return br.progress_accident_item(
        accident_id,
        item_id=payload.item_id,
        reason=payload.reason,
        operator=payload.operator,
        note=payload.note,
    )


@router.post("/accident-reopen/{accident_id}/items/verify")
def accident_item_verify(accident_id: int,
                         payload: AccidentItemPayload | None = None) -> dict:
    """办理仍未核验的一项原因；已核验的原因不重复办理、不回退。"""
    payload = payload or AccidentItemPayload()
    return br.verify_accident_item(
        accident_id,
        item_id=payload.item_id,
        reason=payload.reason,
        conclusion=payload.conclusion,
        verify_id=payload.verify_id,
        operator=payload.operator,
    )


@router.get("/accident-reopen/{accident_id}/reconcile")
def accident_reopen_reconcile(accident_id: int) -> dict:
    """隐患整改核对复开回执与验收，复开结论回写到事故待办。"""
    return br.reconcile_accident_reopen(accident_id)


@router.get("/hazard-reopen/{hazard_id}")
def hazard_reopen(hazard_id: int) -> dict:
    """隐患整改视角核对整改复开回执与验收。"""
    return br.accident_reopen_for_hazard(hazard_id)


@router.get("/accident-reopen-receipts")
def accident_reopen_all_receipts() -> dict:
    """全部整改复开回执清单。"""
    return reopen_service.list_receipts()


@router.get("/closure-prerequisites")
def closure_prerequisites() -> dict:
    """闭坑审查前置条件检查。"""
    return br.check_closure_prerequisites()


# ---- Flow 9: 环境影响 → 闭坑审查 ----

@router.get("/env-for-closure/{mine_id}")
def env_for_closure(mine_id: int) -> dict:
    """获取指定矿山环评数据供闭坑审查。"""
    return br.env_for_closure(mine_id)


# ---- Flow 10: 班前会管理 → 巡检计划 ----

@router.post("/foreman-to-inspect/{foreman_id}")
def foreman_to_inspect(foreman_id: int) -> dict:
    """根据班前会出勤自动分配巡检任务。"""
    return br.foreman_to_inspect(foreman_id)


# ---- Business rules ----

@router.get("/license-expiry")
def license_expiry() -> dict:
    """检查即将过期的证照。"""
    expiring = br.check_license_expiry()
    return {"count": len(expiring), "expiring": expiring}


@router.get("/rectify-overdue")
def rectify_overdue() -> dict:
    """检查逾期的隐患整改项。"""
    return {"overdue": br.check_rectify_overdue()}


@router.get("/rectify-overview")
def rectify_overview() -> dict:
    """隐患整改概览。"""
    return br.get_rectify_overview()


# ---- Dashboard ----

@router.get("/dashboard")
def cross_dashboard() -> dict:
    """跨模块综合看板。"""
    return br.cross_module_dashboard()


# ---- Persona ----

@router.get("/persona-modules")
def persona_modules(persona: str = Query(..., description="安监员|矿长|技术专家组")):
    modules = br.persona_modules(persona)
    return {
        "persona": persona,
        "desc": br.PERSONA_DESC.get(persona, ""),
        "modules": modules,
        "count": len(modules),
    }


@router.get("/persona-check")
def persona_check(persona: str = Query(...), module: str = Query(...)):
    has_access = br.check_persona_access(persona, module)
    return {"persona": persona, "module": module, "access": has_access}


# ---- Snapshot ----

@router.get("/all-snapshots")
def all_snapshots() -> dict:
    """获取所有模块的领域快照。"""
    from app.services import SERVICES
    return {name: svc.domain_snapshot() for name, svc in SERVICES.items()}