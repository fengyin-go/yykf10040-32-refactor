"""材料对账专用接口：账页取件/复核/导出与外端放行回执补传。

与通用资源路由分开注册：账页是不可变快照、回执是幂等凭证，
不走通用模块的登记/动作分派；屏幕与 CSV 的列、筛选、分页与工作台保持一致。
"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.services.material_ledger import material_ledger
from app.services.material_reconciliation import (
    LIST_FIELDS,
    material_reconciliation,
)

router = APIRouter(prefix="/api/material-reconciliation", tags=["材料对账"])


class SnapshotPayload(BaseModel):
    到货编号: str


class ReceiptPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


@router.get("/batches")
def list_batches(keyword: str | None = Query(default=None)) -> dict[str, Any]:
    """按到货编号列出当前各批次的统一读数（账页取件前的批次选择）。"""
    return {"items": material_ledger.batches(keyword)}


@router.post("/snapshots")
def take_snapshot(payload: SnapshotPayload) -> dict[str, Any]:
    """按到货编号取对账文件：冻结生成时点的总量与进退明细，返回新版本账页。"""
    snapshot, missing = material_reconciliation.take_snapshot(payload.到货编号)
    if missing:
        raise HTTPException(status_code=404, detail=f"到货编号 {payload.到货编号} 没有可对账的批次记录")
    return {"ok": True, "message": "对账账页已生成", "entry": snapshot}


@router.get("/snapshots")
def list_snapshots(
    request: Request,
    keyword: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    """账页清单：筛选字段与分页参数沿用工作台写法。"""
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in LIST_FIELDS and value.strip()
    }
    items, total = material_reconciliation.list_snapshots(
        filters=filters, keyword=keyword, page=page, size=size)
    return {"items": items, "total": total, "page": page, "size": size}


@router.get("/snapshots/{snapshot_no}")
def get_snapshot(snapshot_no: str) -> dict[str, Any]:
    """复核一张账页实际采用的进退明细；账页内容不可变，永远是生成时点的版本。"""
    snapshot = material_reconciliation.get_snapshot(snapshot_no)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"账页 {snapshot_no} 不存在或已归档")
    return snapshot


@router.get("/snapshots/{snapshot_no}/export")
def export_snapshot(snapshot_no: str) -> StreamingResponse:
    """下载单张账页 CSV：总量行与明细行来自同一快照，杜绝新旧拼接。"""
    snapshot = material_reconciliation.get_snapshot(snapshot_no)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"账页 {snapshot_no} 不存在或已归档")
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(LIST_FIELDS)
    writer.writerow([snapshot.get(field, "") for field in LIST_FIELDS])
    writer.writerow([])
    writer.writerow(["进场明细（采用=是 的计入进场量）"])
    writer.writerow(["记录id", "登记编号", "材料名称", "规格型号", "进场数量", "状态", "采用"])
    for line in snapshot["进场明细"]:
        writer.writerow([
            line["记录id"], line["登记编号"], line["材料名称"], line["规格型号"],
            line["进场数量"], line["状态"], "是" if line["采用"] else "否",
        ])
    writer.writerow([])
    writer.writerow(["退场明细（采用=是 的计入退场量）"])
    writer.writerow(["记录id", "登记编号", "材料名称", "退场数量", "退场日期", "状态", "采用"])
    for line in snapshot["退场明细"]:
        writer.writerow([
            line["记录id"], line["登记编号"], line["材料名称"], line["退场数量"],
            line["退场日期"], line["状态"], "是" if line["采用"] else "否",
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="reconciliation-{snapshot_no}.csv"'
        },
    )


@router.get("/export")
def export_snapshots(request: Request, keyword: str | None = Query(default=None)) -> StreamingResponse:
    """账页清单导出：保留原列与筛选，与工作台 CSV 的防护写法一致。"""
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in LIST_FIELDS and value.strip()
    }
    items, _ = material_reconciliation.list_snapshots(
        filters=filters, keyword=keyword, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(LIST_FIELDS)
    for item in items:
        values = [item.get(field, "") for field in LIST_FIELDS]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="material_reconciliation.csv"'},
    )


@router.post("/receipts")
def record_receipt(payload: ReceiptPayload) -> dict[str, Any]:
    """独立放行台的真实领出回执写回材料对账台账；同凭证重复提交幂等不重复扣量。"""
    receipt, missing = material_ledger.record_receipt(payload.values)
    if missing:
        raise HTTPException(status_code=400, detail=f"回执缺少必填字段或数量超限：{'、'.join(missing)}")
    return {"ok": True, "message": "签收回执已入账", "entry": receipt}
