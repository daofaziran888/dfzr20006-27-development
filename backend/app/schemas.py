"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 通用动作也可以直接带业务参数，避免为每个动作单独造一套路由。
    reason: str | None = None
    operator: str | None = None
    request_id: str | None = None
    receipt_id: int | None = None
    conclusion: str | None = None
    item_id: int | None = None
    verify_id: int | None = None
    note: str | None = None
    new_reasons: list[str] = Field(default_factory=list)
    old_items: list[dict[str, Any]] = Field(default_factory=list)
    values: dict[str, Any] = Field(default_factory=dict)


class AccidentReopenPayload(BaseModel):
    """事故重开：理由必填，可附新材料带来的遗漏原因和旧排查交接。"""

    reason: str = ""
    理由: str | None = None
    operator: str = "值班员"
    new_reasons: list[str] = Field(default_factory=list)
    old_items: list[dict[str, Any]] = Field(default_factory=list)
    request_id: str | None = None
    remark: str | None = None


class AccidentReviewPayload(BaseModel):
    receipt_id: int | None = None
    conclusion: str = ""
    reason: str = ""
    operator: str = "值班员"
    remark: str | None = None


class AccidentClosePayload(BaseModel):
    reason: str = ""
    operator: str = "值班员"
    remark: str | None = None


class AccidentItemPayload(BaseModel):
    item_id: int | None = None
    reason: str = ""
    conclusion: str = ""
    operator: str = "班组"
    verify_id: int | None = None
    note: str = ""
    remark: str | None = None
