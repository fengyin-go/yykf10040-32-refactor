"""材料读数：材料对账与余料准入共用同一套批次读数。

读数口径（两处统一写法，不得各算各的）：
- 批次以「到货编号」（登记编号）识别；没有到货编号的记录按材料名称归入同名批次，
  绝不混入同名的其他批次。
- 进场量只认「已确认」的进场单；「已撤回」的进场单即使曾经落账也不计入。
- 退场占用只认「待确认/已确认」的退场单（草稿不预占）。
- 外端实领是独立放行台先领出、系统后补传的签收回执，在回执写入前不占账面，
  写入后按回执幂等扣减，回执丢失重传不会扣第二次。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.store import store

CONFIRMED = "已确认"
PENDING = "待确认"
WITHDRAWN = "已撤回"
OCCUPYING_OUT_STATUSES = (PENDING, CONFIRMED)

RECEIPT_SCOPE = "material_release_receipt"
RECEIPT_PREFIX = "receipt:"


def _text(value: Any) -> str:
    return str(value or "").strip()


def batch_key(row: dict[str, Any]) -> str:
    """一条进退场记录所属的到货批次：优先到货编号（登记编号），缺失时退回材料名称。"""
    return _text(row.get("登记编号")) or _text(row.get("材料名称"))


class MaterialLedgerService:
    """只读材料台账：所有数字都来自当前已确认的进退场记录，不缓存旧总量。"""

    # ---- 批次明细 -------------------------------------------------------
    def batch_detail(self, batch: str) -> dict[str, Any]:
        """返回某到货批次当前采用的进退明细与统一口径的各项读数。"""
        inbound, outbound = [], []
        for row in store.rows("material_in"):
            if batch_key(row) == batch:
                inbound.append(self._inbound_line(row))
        for row in store.rows("material_out"):
            if batch_key(row) == batch:
                outbound.append(self._outbound_line(row))
        receipts = self.receipts_for_batch(batch)

        confirmed_in = sum(line["进场数量"] for line in inbound if line["采用"])
        book_out = sum(line["退场数量"] for line in outbound if line["采用"])
        released = sum(item["签收数量"] for item in receipts)
        return {
            "批次": batch,
            "材料名称": inbound[0]["材料名称"] if inbound else (
                outbound[0]["材料名称"] if outbound else batch
            ),
            "已确认进场量": confirmed_in,
            "账面退场量": book_out,
            "账面余量": confirmed_in - book_out,
            "外端实领量": released,
            # 此刻还能再办多少退场：账面余量里去掉外端已经领走、回执也已入账的部分。
            "可另领量": confirmed_in - book_out - released,
            "进场明细": inbound,
            "退场明细": outbound,
            "放行回执": receipts,
        }

    @staticmethod
    def _inbound_line(row: dict[str, Any]) -> dict[str, Any]:
        status = _text(row.get("status"))
        return {
            "记录id": row.get("id"),
            "登记编号": _text(row.get("登记编号")),
            "材料名称": _text(row.get("材料名称")),
            "规格型号": _text(row.get("规格型号")),
            "进场数量": int(row.get("进场数量", 0) or 0),
            "状态": status,
            # 只有已确认进场单进入读数；已撤回（含取件期间撤回）一律不采用。
            "采用": status == CONFIRMED,
        }

    @staticmethod
    def _outbound_line(row: dict[str, Any]) -> dict[str, Any]:
        status = _text(row.get("status"))
        return {
            "记录id": row.get("id"),
            "登记编号": _text(row.get("登记编号")),
            "材料名称": _text(row.get("材料名称")),
            "退场数量": int(row.get("退场数量", 0) or 0),
            "退场日期": _text(row.get("退场日期")),
            "状态": status,
            # 待确认与已确认的退场单都占用账面余量；草稿/已撤回不占用。
            "采用": status in OCCUPYING_OUT_STATUSES,
        }

    # ---- 批次清单（供对账页筛选/分页）-----------------------------------
    def batches(self, keyword: str | None = None) -> list[dict[str, Any]]:
        names: list[str] = []
        for module in ("material_in", "material_out"):
            for row in store.rows(module):
                key = batch_key(row)
                if key and key not in names:
                    names.append(key)
        details = [self.batch_detail(name) for name in names]
        if keyword:
            needle = keyword.casefold()
            details = [
                item for item in details
                if needle in item["批次"].casefold()
                or needle in item["材料名称"].casefold()
            ]
        return details

    # ---- 余料准入 -------------------------------------------------------
    def book_balance(self, batch: str) -> int:
        """账面余量：已确认进场 - 已占用退场。余料退场确认前只查这个口径。"""
        detail = self.batch_detail(batch)
        return detail["账面余量"]

    def releasable_quantity(self, batch: str) -> int:
        """实际可另办量：账面余量再扣除外端已实领且回执已入账的数量。"""
        detail = self.batch_detail(batch)
        return detail["可另领量"]

    def resolve_batch(self, values: dict[str, Any]) -> str:
        return _text(values.get("登记编号")) or _text(values.get("材料名称"))

    # ---- 外端放行回执（独立放行台 → 材料对账台账）-----------------------
    def receipts_for_batch(self, batch: str) -> list[dict[str, Any]]:
        return [
            item for item in (value for _, value in store.kv_all(RECEIPT_SCOPE))
            if item.get("批次") == batch
        ]

    def record_receipt(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """补传真实领出回执。同一签收凭证只落账一次（回执丢失重传不重复扣量）。"""
        batch = self.resolve_batch(values)
        receipt_no = _text(values.get("签收凭证"))
        quantity_raw = values.get("签收数量")
        missing = [name for name, value in (
            ("登记编号", batch), ("签收凭证", receipt_no), ("签收数量", quantity_raw),
        ) if not _text(value)]
        if missing:
            return None, missing
        try:
            quantity = int(quantity_raw)
        except (TypeError, ValueError):
            return None, ["签收数量"]
        if quantity <= 0:
            return None, ["签收数量"]

        key = f"{RECEIPT_PREFIX}{receipt_no}"
        # 快速幂等路径：同一凭证再次提交直接回旧回执，绝不产生第二笔扣量。
        existing = store.kv_get(RECEIPT_SCOPE, key)
        if existing is not None:
            return existing, []

        detail = self.batch_detail(batch)
        if quantity > detail["可另领量"]:
            return None, ["签收数量"]

        # 原子写入兜底并发：两个请求同时补传同一凭证时只有一笔真正落账。
        receipt = {
            "签收凭证": receipt_no,
            "批次": batch,
            "材料名称": _text(values.get("材料名称")) or detail["材料名称"],
            "签收数量": quantity,
            "退场单登记编号": _text(values.get("退场单登记编号")),
            "签收时间": _text(values.get("签收时间"))
            or datetime.now(timezone.utc).isoformat(),
            "入账时间": datetime.now(timezone.utc).isoformat(),
        }
        if not store.kv_put_if_absent(RECEIPT_SCOPE, key, receipt):
            return store.kv_get(RECEIPT_SCOPE, key), []
        return receipt, []


material_ledger = MaterialLedgerService()
