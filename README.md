# 施工作业日志台

施工员、监理和项目经理协同填报每日作业日志、核对工序验收、追踪材料进场与设备调度。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/reconciliation.py  材料对账账页与外端放行回执接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/material_ledger.py       材料对账/余料准入共用批次读数
│   ├── app/services/material_reconciliation.py  不可变对账账页（单一可追查时点）
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库、示例数据与通用键值表
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 作业日志 | `daily_log` | 日志 | 施工日期、施工部位、作业内容 |
| 材料进场 | `material_in` | 材料进场 | 材料名称、规格型号、进场数量 |
| 设备调度 | `equipment` | 设备 | 设备名称、设备型号、调度时间 |
| 工序验收 | `inspection` | 工序验收 | 工序名称、验收日期、验收结果 |
| 安全检查 | `safety` | 安全检查 | 检查日期、检查部位、隐患描述 |
| 班组登记 | `worker` | 班组 | 班组名称、值班日期、出勤人数 |
| 砼浇筑记录 | `concrete` | 砼浇筑 | 浇筑部位、浇筑方量、配合比编号 |
| 钢筋验收 | `rebar` | 钢筋验收 | 验收部位、规格等级、绑扎间距 |
| 模板拆除 | `formwork` | 模板拆除 | 拆除部位、浇筑日期、养护天数 |
| 检测报告 | `test_report` | 检测报告 | 报告编号、检测项目、检测结果 |
| 变更签证 | `change_order` | 变更签证 | 变更内容、变更原因、工程量增减 |
| 气象观测 | `weather_log` | 气象观测 | 观测时间、温度读数、风速等级 |
| 余料退场 | `material_out` | 余料退场 | 材料名称、退场数量、退场原因 |
| 材料对账 | `material_reconciliation`（专用路由，非通用模块） | 对账账页/放行回执 | 到货编号、账页版本、生成时点、账面余量、实际可另办量 |
| 节点计划 | `milestone` | 节点计划 | 节点名称、计划日期、实际日期 |
| 现场影像 | `photo_log` | 现场影像 | 拍摄日期、拍摄部位、影像描述 |
| 分包管理 | `subcontractor` | 分包管理 | 分包单位、承包范围、进场日期 |
| 工器具领用 | `tooling` | 工器具 | 工具名称、规格型号、领用数量 |
| 止水节点 | `water_stop` | 止水节点 | 节点部位、止水材料、施工日期 |
| 整改记录 | `rectify` | 整改记录 | 整改事项、责任班组、整改期限 |
| 竣工移交 | `completion` | 竣工移交 | 移交项目、移交日期、接收单位 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 材料对账与余料准入读数

- 材料进场、余料退场的筛选仍由通用工作台处理；材料对账与余料准入的共用读数收拢在
  `app/services/material_ledger.py`，按到货批次（登记编号，缺失时退回材料名称）统一计算，
  已公开的通用输入输出不变。
- 口径：进场量只认「已确认」进场单（已撤回即时剔除）；退场占用认「待确认/已确认」退场单；
  外端独立放行台的真实领出通过回执补传，按签收凭证幂等扣减，回执丢失重传不重复扣量。
- `GET /api/material-reconciliation/batches`：批次当前读数（账面余量、外端实领量、可另领量）。
- `POST /api/material-reconciliation/snapshots`：按到货编号取对账文件，账页不可变，
  总量与进退明细冻结在同一个生成时点；重新取件生成新版本，旧账页原样留痕、可复核可下载，
  下载中断或继续取件都不会把旧总量与新明细拼接。
- 余料退场确认只回查提交时点的已确认账面余量，旧账页不能作为放行依据，已落账的撤回不会被旧读数覆盖。
- `POST /api/material-reconciliation/receipts`：外端签收回执写回对账台账，同凭证重复提交幂等。
- 账页屏幕与 CSV 保留固定原列、筛选与分页；端到端剧本见 `backend/tests/e2e_scenario.py`
  （`backend/.venv/bin/python -I tests/e2e_scenario.py`）。
