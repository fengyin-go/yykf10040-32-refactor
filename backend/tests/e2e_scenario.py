"""材料对账/余料准入端到端剧本（仅标准库，python -I 运行）。

复现题述时序：
初页余15 → 取件期间撤回9落账 → 账面余6 → 旧账页试退8被拒 →
补传外端签收2 → 新账页实际可另办4 → 按4继续 → 两轮明细复核 →
回执/原单重进不重复扣量、批次不串、账页不可变、筛选分页与CSV原列。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PORT = int(os.environ.get("TEST_PORT", "18000"))
BASE = f"http://127.0.0.1:{PORT}"
BATCH = "Q3-2026"
OTHER_BATCH = "Q3-OTHER"

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" -> {detail}" if detail else ""))
    if not condition:
        failures.append(name)


def call(method: str, path: str, body=None):
    if method == "GET" and "?" in path:
        head, query = path.split("?", 1)
        path = head + "?" + urllib.parse.urlencode(urllib.parse.parse_qsl(query))
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"}, method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def text_get(path: str) -> tuple[int, str]:
    if "?" in path:
        head, query = path.split("?", 1)
        path = head + "?" + urllib.parse.urlencode(urllib.parse.parse_qsl(query))
    req = urllib.request.Request(BASE + path)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def create(module: str, values: dict) -> dict:
    status, payload = call("POST", f"/api/{module}", {"values": values})
    assert status == 200 and payload["ok"], payload
    return payload["entry"]


def act(module: str, entry_id: int, action: str):
    return call("POST", f"/api/{module}/{entry_id}/actions", {"action": action})


def batch_reading() -> dict:
    status, payload = call("GET", f"/api/material-reconciliation/batches?keyword={BATCH}")
    assert status == 200, payload
    items = [row for row in payload["items"] if row["批次"] == BATCH]
    assert len(items) == 1, payload
    return items[0]


def snapshot(no: str) -> dict:
    status, payload = call("GET", f"/api/material-reconciliation/snapshots/{no}")
    assert status == 200, payload
    return payload


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="wb-e2e-"))
    db_path = tmp / "scenario.sqlite3"
    env = dict(os.environ, WORKBENCH_DB=str(db_path))
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=Path(__file__).resolve().parents[1], env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        for _ in range(50):
            try:
                status, _ = call("GET", "/api/health")
                if status == 200:
                    break
            except Exception:
                pass
            time.sleep(0.2)
        else:
            raise RuntimeError("后端未在 10 秒内就绪")

        print("== 1. 整理现有材料记录：昨天进20（11+9两张单，同批次），已退5，初页余15 ==")
        in11 = create("material_in", {
            "材料名称": "Q3水泥", "规格型号": "P.O 42.5", "进场数量": 11,
            "供应商": "宏发", "登记编号": BATCH, "负责人": "材料员",
        })
        in9 = create("material_in", {
            "材料名称": "Q3水泥", "规格型号": "P.O 42.5", "进场数量": 9,
            "供应商": "宏发", "登记编号": BATCH, "负责人": "材料员",
        })
        out5 = create("material_out", {
            "材料名称": "Q3水泥", "退场数量": 5, "退场原因": "余料退场",
            "退场日期": "2026-12-01", "登记编号": BATCH, "负责人": "材料员",
        })
        for entry in (in11, in9):
            ok = act("material_in", entry["id"], "确认进场")
            assert ok[1]["ok"], ok
        assert act("material_out", out5["id"], "确认退场")[1]["ok"]

        reading = batch_reading()
        check("统一读数：进20(11+9) 退5 初页账面余15",
              reading["已确认进场量"] == 20 and reading["账面退场量"] == 5
              and reading["账面余量"] == 15 and reading["可另领量"] == 15,
              json.dumps(reading, ensure_ascii=False))

        print("== 2. 从页面按到货编号取对账文件（初页 V1，余15）==")
        status, payload = call("POST", "/api/material-reconciliation/snapshots",
                               {"到货编号": BATCH})
        v1 = payload["entry"]
        v1_no = v1["账页编号"]
        check("初页 V1 冻结余15、可另领15、只有一个时点",
              status == 200 and v1["账页版本"] == 1 and v1["账面余量"] == 15
              and v1["实际可另办量"] == 15 and bool(v1["生成时点"]),
              v1_no)

        print("== 3. 取件期间撤回 9 袋进场单并落账 ==")
        withdrawn = act("material_in", in9["id"], "撤回记录")
        check("进场撤回成功并标记异常", withdrawn[1]["ok"] and withdrawn[1]["entry"]["status"] == "已撤回")
        reading = batch_reading()
        check("撤回同步到统一读数：进11 账面余6",
              reading["已确认进场量"] == 11 and reading["账面余量"] == 6
              and reading["可另领量"] == 6, json.dumps(reading, ensure_ascii=False))
        _, out_rows = call("GET", f"/api/material_out?登记编号={BATCH}")
        check("撤回结果同步余料退场待办：原已退5仍在、不被旧读数覆盖",
              any(r["id"] == out5["id"] and r["status"] == "已确认" for r in out_rows["items"]))

        print("== 4. 另一窗口持旧账页录入退8并试办 ==")
        out8 = create("material_out", {
            "材料名称": "Q3水泥", "退场数量": 8, "退场原因": "持旧账页办理",
            "退场日期": "2026-12-02", "登记编号": BATCH, "负责人": "装车员",
        })
        assert act("material_out", out8["id"], "提交确认")[1]["ok"]
        status, rejected = act("material_out", out8["id"], "确认退场")
        expected_msg = (
            f"退场量 8 超过批次「{BATCH}」当前实际可另办量 6"
            f"（账面余量 6，外端已实领 0），旧账页读数不能作为放行依据"
        )
        check("退8 被当前账面余6 拒绝，旧账页不能放行",
              rejected["ok"] is False and rejected["message"] == expected_msg,
              rejected["message"])
        # 试办失败的退场单撤回，释放其待确认占用
        assert act("material_out", out8["id"], "撤回记录")[1]["ok"]
        check("撤回试办单后账面恢复余6", batch_reading()["账面余量"] == 6)

        print("== 5. 账页不可变：V1 仍是15，新账页 V2 才是6 ==")
        v1_again = snapshot(v1_no)
        check("V1 重新读取仍为余15（已落账撤回不回写旧账页）",
              v1_again["账面余量"] == 15
              and any(line["记录id"] == in9["id"] and line["采用"] for line in v1_again["进场明细"]))
        status, payload = call("POST", "/api/material-reconciliation/snapshots",
                               {"到货编号": BATCH})
        v2 = payload["entry"]
        check("V2 反映撤回：余6，9袋进场单采用=否",
              v2["账页版本"] == 2 and v2["账面余量"] == 6
              and any(line["记录id"] == in9["id"] and not line["采用"] for line in v2["进场明细"])
              and all(line["采用"] for line in v2["退场明细"] if line["记录id"] == out5["id"]))

        print("== 6. 下载中断/继续取件不拼接：两张账页各自自洽 ==")
        status, csv_v1 = text_get(f"/api/material-reconciliation/snapshots/{v1_no}/export")
        check("V1 CSV 可下载且只含15口径，不含撤回后口径6",
              status == 200 and "15" in csv_v1 and f"\n6" not in csv_v1.split("退场明细")[0])
        v1_sums_in = sum(l["进场数量"] for l in v1_again["进场明细"] if l["采用"])
        check("V1 采用明细之和=总量（20=11+9），无新旧拼接", v1_sums_in == v1_again["已确认进场量"] == 20)

        print("== 7. 独立放行台先领2袋，系统尚未签收；补传真实回执 ==")
        status, receipt = call("POST", "/api/material-reconciliation/receipts", {"values": {
            "登记编号": BATCH, "签收凭证": "RC-2-001", "签收数量": 2,
            "退场单登记编号": out5["登记编号"], "签收时间": "2026-12-02T08:00:00",
        }})
        check("回执2袋入账", status == 200 and receipt["entry"]["签收数量"] == 2)
        reading = batch_reading()
        check("账面余量仍6、外端实领2、实际可另领4",
              reading["账面余量"] == 6 and reading["外端实领量"] == 2
              and reading["可另领量"] == 4, json.dumps(reading, ensure_ascii=False))

        print("== 8. 新账页 V3：财务余额不等于此刻可另领量 ==")
        status, payload = call("POST", "/api/material-reconciliation/snapshots",
                               {"到货编号": BATCH})
        v3 = payload["entry"]
        check("V3 账面余6 但实际可另办4，含放行回执",
              v3["账面余量"] == 6 and v3["实际可另办量"] == 4
              and len(v3["放行回执"]) == 1 and v3["放行回执"][0]["签收凭证"] == "RC-2-001")
        check("V2 不被事后回执污染（外端实领0、可另领6）",
              snapshot(v2["账页编号"])["实际可另办量"] == 6)

        print("== 9. 用4袋实际继续办理下一车 ==")
        out4 = create("material_out", {
            "材料名称": "Q3水泥", "退场数量": 4, "退场原因": "下一车放行",
            "退场日期": "2026-12-02", "登记编号": BATCH, "负责人": "装车员",
        })
        confirm4 = act("material_out", out4["id"], "确认退场")
        check("退4 确认成功", confirm4[1]["ok"] and confirm4[1]["entry"]["status"] == "已确认")
        reading = batch_reading()
        check("退场后台账：账面余2、外端实领2、可另领0",
              reading["账面余量"] == 2 and reading["外端实领量"] == 2
              and reading["可另领量"] == 0, json.dumps(reading, ensure_ascii=False))

        print("== 10. 两轮账页采用明细复核 ==")
        v3_now = snapshot(v3["账页编号"])
        adopted_in_v3 = [l for l in v3_now["进场明细"] if l["采用"]]
        adopted_out_v3 = [l for l in v3_now["退场明细"] if l["采用"]]
        check("V3 采用进场只剩11袋那一张（9袋已撤回不采用）",
              len(adopted_in_v3) == 1 and adopted_in_v3[0]["进场数量"] == 11)
        check("V3 采用退场=已退5（4袋发生在V3之后，不回写）",
              [(l["记录id"], l["退场数量"]) for l in adopted_out_v3] == [(out5["id"], 5)])
        latest = call("POST", "/api/material-reconciliation/snapshots", {"到货编号": BATCH})[1]["entry"]
        check("新一轮账页采用退场含5+4，明细之和=账面退场量9",
              sorted((l["记录id"], l["退场数量"]) for l in latest["退场明细"] if l["采用"])
              == sorted([(out5["id"], 5), (out4["id"], 4)])
              and latest["账面退场量"] == 9)

        print("== 11. 回执丢失重传/重进原单：幂等不重复扣量 ==")
        status, again = call("POST", "/api/material-reconciliation/receipts", {"values": {
            "登记编号": BATCH, "签收凭证": "RC-2-001", "签收数量": 2,
        }})
        check("同一签收凭证重传只回旧回执、不产生第二笔",
              status == 200 and again["entry"]["签收时间"] == "2026-12-02T08:00:00")
        check("外端实领仍为2，未重复扣量", batch_reading()["外端实领量"] == 2)
        re_enter = act("material_out", out4["id"], "确认退场")
        # 重进原单是幂等动作：允许重复提交但绝不新建记录、绝不二次扣量。
        _, out_list = call("GET", f"/api/material_out?登记编号={BATCH}")
        check("重进原单不重复扣量（账面余2、外端实领2、记录数不增加）",
              batch_reading()["账面余量"] == 2 and batch_reading()["外端实领量"] == 2
              and batch_reading()["可另领量"] == 0
              and len([r for r in out_list["items"] if r["status"] == "已确认"]) == 2,
              re_enter[1]["message"])

        print("== 12. 同名其他批次不得混入 ==")
        other = create("material_in", {
            "材料名称": "Q3水泥", "规格型号": "P.O 42.5", "进场数量": 100,
            "供应商": "乙供", "登记编号": OTHER_BATCH, "负责人": "材料员",
        })
        assert act("material_in", other["id"], "确认进场")[1]["ok"]
        check("同名不同批次读数隔离（本批仍进11）", batch_reading()["已确认进场量"] == 11)
        check("批次清单能区分两个到货编号",
              {r["批次"] for r in call("GET", "/api/material-reconciliation/batches")[1]["items"]}
              >= {BATCH, OTHER_BATCH})

        print("== 13. 屏幕与CSV保留原列、筛选、分页 ==")
        for extra in range(2):  # 再取两张，本批账页达到 V1..V6
            call("POST", "/api/material-reconciliation/snapshots", {"到货编号": BATCH})
        status, page1 = call("GET", f"/api/material-reconciliation/snapshots?到货编号={BATCH}&size=2&page=1")
        status2, page3 = call("GET", f"/api/material-reconciliation/snapshots?到货编号={BATCH}&size=2&page=3")
        check("分页生效且筛选只回本批账页",
              len(page1["items"]) == 2 and page1["total"] == 6 and len(page3["items"]) == 2
              and all(r["到货编号"] == BATCH for r in page1["items"] + page3["items"]))
        status, rec_csv = text_get(f"/api/material-reconciliation/export?到货编号={BATCH}")
        header = rec_csv.splitlines()[0].lstrip("﻿")
        check("对账CSV保留固定原列",
              header == "到货编号,材料名称,账页版本,生成时点,账面余量,外端实领量,实际可另办量")
        status, out_csv = text_get(f"/api/material_out/export?登记编号={BATCH}")
        check("余料退场CSV仍是工作台原列、筛选仍按到货编号生效",
              status == 200 and out_csv.splitlines()[0].lstrip("﻿")
              == "id,材料名称,退场数量,退场原因,退场日期,登记编号,负责人,附注,status"
              and OTHER_BATCH not in out_csv)
        status, generic = call("GET", f"/api/material_out?登记编号={BATCH}&page=1&size=5")
        check("通用列表契约 {items,total,page,size} 不变",
              set(generic) == {"items", "total", "page", "size"})

        print("== 14. 全部变动后重新下载 V1：仍为生成时点口径 ==")
        status, csv_v1_final = text_get(f"/api/material-reconciliation/snapshots/{v1_no}/export")
        v1_final = snapshot(v1_no)
        check("V1 始终余15、9袋进场仍标记采用，旧总量与新明细永不拼接",
              v1_final["账面余量"] == 15
              and any(l["记录id"] == in9["id"] and l["采用"] for l in v1_final["进场明细"])
              and "15" in csv_v1_final)

    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()

    print("\n" + ("全部检查通过 ✅" if not failures else f"失败 {len(failures)} 项：{failures} ❌"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
