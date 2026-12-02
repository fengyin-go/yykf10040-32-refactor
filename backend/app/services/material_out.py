"""余料退场领域服务：准入读数统一取自材料台账，退场后联动更新材料台账。

可用量不再在本服务内各算一遍，而是调用 material_ledger 的统一批次读数：
- 业务提交回查提交时点的「账面余量」与「实际可另办量」，不采信任何旧账页上的历史总量；
- 已经落账的进场撤回在统一读数里即时生效，旧读数无法覆盖；
- 外端实领回执在独立放行台补传，确认退场按可另办量封顶，避免财务账面余额被当成可再领量；
- 外端已实际领出的部分只随原退场单追回，财务重新下载/重进原单不会造成第二次扣量。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.material_ledger import material_ledger
from app.store import store


class MaterialOutService(BaseModuleService):
    MODULE = "material_out"
    ENTITY = "余料退场"
    OPERATION_TERM = "确认退场"
    LIST_FIELDS = ["材料名称", "退场数量", "退场原因", "退场日期", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["材料名称", "退场数量", "退场原因"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认退场": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _batch_of(self, entry: dict[str, Any]) -> str:
        return material_ledger.resolve_batch(entry)

    def book_balance(self, entry: dict[str, Any]) -> int:
        """当前账面余量：统一读数，已含取件期间落账的进场撤回。"""
        return material_ledger.book_balance(self._batch_of(entry))

    def releasable(self, entry: dict[str, Any]) -> int:
        """实际可另办量：账面余量再扣除外端已实领且回执已入账的数量。"""
        return material_ledger.releasable_quantity(self._batch_of(entry))

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        # 登记时用当前可另办读数标注异常；真正的准入拦截在确认时按提交时点再查一次。
        if self.releasable(entry) <= 0:
            entry["abnormal"] = True
        rows.append(entry)
        return entry, []

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if target == "已确认":
            # 提交时点重新取统一读数：旧账页（哪怕总量更大）不能作为放行依据，
            # 取件期间落账的撤回在这里直接生效。
            # 当前这张待确认单自身已经预占账面，校验时加回，避免把自己算成占用。
            book = self.book_balance(entry)
            releasable = self.releasable(entry)
            if entry.get("status") in ("待确认", "已确认"):
                own = int(entry.get("退场数量", 0) or 0)
                book += own
                releasable += own
            detail = material_ledger.batch_detail(self._batch_of(entry))
            out_qty = int(entry.get("退场数量", 0) or 0)
            if out_qty > releasable:
                return None, (
                    f"退场量 {out_qty} 超过批次「{self._batch_of(entry)}」当前实际可另办量 "
                    f"{releasable}（账面余量 {book}，外端已实领 {detail['外端实领量']}），"
                    "旧账页读数不能作为放行依据"
                )
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"
