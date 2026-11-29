# 矿山安全监察管理平台

安监员、矿长和技术专家组共同管理矿山登记、井下巡检与隐患整改，确保每一座矿山从开工到闭坑全程合规运行。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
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
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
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
| 矿山登记 | `mine_register` | 矿山 | 矿山名称、开采矿种、设计产能 |
| 证照管理 | `license_mgr` | 许可证 | 证照类型、发证机关、有效期至 |
| 井巷设计 | `shaft_plan` | 巷道方案 | 巷道类型、断面尺寸、支护方式 |
| 通风系统 | `ventilation` | 通风方案 | 风量设计、风机型号、风路长度 |
| 瓦斯监测 | `gas_monitor` | 监测记录 | 监测位置、瓦斯浓度、一氧化碳 |
| 巡检计划 | `inspect_plan` | 巡检任务 | 巡检区域、巡检项目、计划日期 |
| 巡检记录 | `inspect_log` | 检查结果 | 检查点位、检查项目、检查结论 |
| 隐患整改 | `hazard_rectify` | 隐患单 | 隐患描述、风险等级、整改措施 |
| 整改验收 | `rectify_verify` | 验收记录 | 对应隐患、验收日期、验收结论 |
| 应急预案 | `emergency_plan` | 预案方案 | 预案类型、响应等级、指挥架构 |
| 演练记录 | `drill_record` | 演练活动 | 演练日期、参演人数、演练科目 |
| 设备检测 | `equip_inspect` | 检测记录 | 设备名称、检测标准、检测结果 |
| 班前会管理 | `foreman_shift` | 班前记录 | 当班班次、出勤人数、作业面 |
| 事故上报 | `accident_log` | 事故记录 | 事故类型、发生时间、伤亡人数 || 安全培训 | `training_safe` | 培训记录 | 培训主题、培训讲师、参训人次 |
| 环境影响 | `env_impact` | 环评记录 | 影响因子、监测频率、达标状况 |
| 闭坑审查 | `closure_audit` | 闭坑方案 | 闭坑范围、回填方案、复垦面积 |
| 物资供应 | `supply_chain` | 物资申请 | 物资名称、规格型号、申请数量 |

## 事故重开与整改复开回执

已撤回事故不再只有“结案”一条路：值班员可凭新材料办理事故重开，从
`已撤回` 进入 `复核中`，并出具带理由的整改复开回执。

- **同一真实事故**：重开只改原事故记录的状态，不复制事故、不换登记编号。
- **幂等重试**：同一 `request_id` 或同一理由指纹重试时复用原回执，不会重复生成待办。
- **原因分项**：已经在执行的旧排查挂到回执上继续办；新材料带来的遗漏原因
  单独形成“复开责任”，不影响旧排查的既有状态。
- **已核验不回退**：已核验的原因不会被重开、核对或新材料改回未办。
- **冲突与续办**：重开与结案、复核与结案并发时只有一笔命中可执行状态，
  失败方拿到当前真实状态、可续办动作和 `resume` 入口。
- **退回**：退回回执后事故停在原复核环节（`复核中`），退回者可补材料续办。
- **跨模块核对**：隐患整改按隐患核对复开回执与验收，复开结论回写到事故待办。

状态：`已撤回 → 复核中 → 已重开 → 已结案`，退回保持在 `复核中`。
从属台账 `accident_reopen_receipt` / `accident_reopen_item` /
`accident_reopen_event` 属于事故上报内部数据，不计入 18 个业务模块。

主要接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/cross/accident-reopen/{id}` | 办理重开/补报新原因，出具回执 |
| POST | `/api/cross/accident-reopen/{id}/approve` | 复核通过，回执生效 |
| POST | `/api/cross/accident-reopen/{id}/return` | 退回复核 |
| POST | `/api/cross/accident-reopen/{id}/close` | 结案（与重开互斥） |
| POST | `/api/cross/accident-reopen/{id}/items/progress` | 从待排查原因着手 |
| POST | `/api/cross/accident-reopen/{id}/items/verify` | 办理仍未核验的一项 |
| GET | `/api/cross/accident-reopen/{id}/reconcile` | 核对回执与验收并回写 |
| GET | `/api/cross/hazard-reopen/{hazard_id}` | 隐患整改视角核对复开回执 |

通用动作接口也支持上述流转：`POST /api/accident_log/{id}/actions`，动作名为
`事故重开`、`复核通过`、`退回复核`、`结案`，请求体可带 `reason`、
`new_reasons`、`request_id` 等参数。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块仍保留独立`backend/app/services/<模块>.py`；纯前端保留
  `frontend/src/domain/<模块>.ts`，负责各模块的业务逻辑。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
