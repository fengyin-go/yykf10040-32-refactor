"""材料对账账页：按到货批次生成不可变的对账文件。

每张账页只有一个可追查的时点（生成时刻），明细与总量在同一事务里取自同一份读数，
下载中断、继续取件或事后重新下载都不会把旧总量和新明细拼到一起：
- 重新取件会生成新版本号的新账页，旧账页原样保留、原样可下载；
- 账页范围只属于生成时点，业务提交永远回查当前已确认账面，不拿旧账页当现量。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.material_ledger import material_ledger
from app.store import store

SNAPSHOT_SCOPE = "material_reconciliation"
SNAPSHOT_PREFIX = "snapshot:"

# 屏幕列表与 CSV 保留的原列（对账页自己的稳定列，不随账页明细增减而变）。
LIST_FIELDS = ["到货编号", "材料名称", "账页版本", "生成时点", "账面余量", "外端实领量", "实际可另办量"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MaterialReconciliationService:
    LIST_FIELDS = LIST_FIELDS

    # ---- 取对账文件 -----------------------------------------------------
    def take_snapshot(self, batch: str) -> tuple[dict[str, Any] | None, list[str]]:
        batch = str(batch or "").strip()
        if not batch:
            return None, ["到货编号"]
        detail = material_ledger.batch_detail(batch)
        if not detail["进场明细"] and not detail["退场明细"]:
            return None, ["到货编号"]

        # 明细与总量在同一次读数里冻结，事后落账的撤回/退场不会回写这张账页。
        # 版本号用原子「不存在才写入」兜底并发取件，撞号就取下一版重试，
        # 保证每张账页只有一个可追查时点，不会被同版本号覆盖。
        for _ in range(5):
            version = self._next_version(batch)
            snapshot = {
                "账页编号": f"REC-{batch}-V{version}",
                "到货编号": batch,
                "材料名称": detail["材料名称"],
                "账页版本": version,
                "生成时点": _now(),
                "已确认进场量": detail["已确认进场量"],
                "账面退场量": detail["账面退场量"],
                "账面余量": detail["账面余量"],
                "外端实领量": detail["外端实领量"],
                "实际可另办量": detail["可另领量"],
                "进场明细": detail["进场明细"],
                "退场明细": detail["退场明细"],
                "放行回执": detail["放行回执"],
            }
            if store.kv_put_if_absent(
                SNAPSHOT_SCOPE, f"{SNAPSHOT_PREFIX}{snapshot['账页编号']}", snapshot
            ):
                return snapshot, []
        return None, ["到货编号"]

    def _next_version(self, batch: str) -> int:
        versions = [
            payload["账页版本"]
            for _, payload in store.kv_all(SNAPSHOT_SCOPE)
            if payload.get("到货编号") == batch
        ]
        return (max(versions) + 1) if versions else 1

    # ---- 账页读取（复核实际采用的进退明细）-----------------------------
    def list_snapshots(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = [payload for _, payload in store.kv_all(SNAPSHOT_SCOPE)]
        rows.sort(key=lambda item: (item["到货编号"], item["账页版本"]))
        for field, expected in (filters or {}).items():
            if field in LIST_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword:
            needle = keyword.casefold()
            rows = [
                row for row in rows
                if needle in str(row.get("到货编号", "")).casefold()
                or needle in str(row.get("材料名称", "")).casefold()
            ]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_snapshot(self, snapshot_no: str) -> dict[str, Any] | None:
        return store.kv_get(SNAPSHOT_SCOPE, f"{SNAPSHOT_PREFIX}{snapshot_no}")


material_reconciliation = MaterialReconciliationService()
