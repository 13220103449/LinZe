# 林泽（LinZe）分布式智能节点网络 — 长期需求清单与验收追踪

> 来源：`林泽更新.md`（2026-12-28）。本文件用于长期追踪每一项需求的实现位置、测试覆盖和真实状态，防止上下文压缩或换模型后丢失需求。
> 诚实标注原则：**模拟/隔离测试 ≠ 真实多机测试**；未测或缺设备项如实标注。

## 架构总览（纯标准库，Python 3.10+）

- **Controller（主控端）**：现网 `v2`（Mac mini），维护权威记忆、人格、任务调度与结果汇总；同时作为 `hybrid` 节点参与调度。
- **NodeGateway（接入中心）**：内建于主控 HTTP 服务（可独立部署/前置 HTTPS 域名如 `https://linze.dhmip.cn`），提供：
  - `POST /api/gateway/register`（一次性邀请码换取独立设备永久凭据，支持同 `device_id` 断线重入恢复）
  - `POST /api/gateway/poll`（无公网 IP 节点主动长轮询领取任务，无需入站端口）
  - `POST /api/gateway/heartbeat`（心跳 + 系统资源 + 实测能力汇报）
  - `POST /api/gateway/progress`（进度与消息确认）
  - `POST /api/gateway/result`（结构化结果与证据回传 + 经验统计更新）
- **Worker（轻量执行节点）**：`python3 -m muse worker --hub <URL> --invite <TOKEN> --name <NAME>`，无需数据库、记忆库或模型密钥，支持低配 2C2G 与无公网 NAT/云容器；自动指数退避重连。
- **Smart Scheduler（智能调度）**：拆分 `conn_mode` / `physical_region` / `egress_region` / `role` / `verified_caps` / `health_json` / `stats_json`；两阶段筛选（硬性过滤 → 按任务类型动态加权评分），透明输出选址理由，无合格节点时绝不静默伪造执行。

## 需求追踪表

| 编号 | 需求模块 | 优先级 | 实现位置 | 测试用例 | 状态 |
|---|---|---|---|---|---|
| R01 | 拆分固定 `REGION_RANK`（连接方式/物理地区/出口地区/能力/健康/负载/历史质量） | P0 | `muse/node_mesh.py` | `tests/test_node_mesh.py` | 已实现（单测通过） |
| R02 | 原生反向连接（HTTPS 长轮询，无公网 IP / 无入站端口 / NAT 友好） | P0 | `muse/node_mesh.py`, `muse/server.py`, `muse/worker.py` | `tests/test_node_mesh.py`（本机 3 独立进程实测通过；跨公网真机待测） | 已实现（多进程通过，待真机） |
| R03 | WSS 加密反向长连接升级（代理不支持时自动回退长轮询） | P0/P1 | `muse/ws_gateway.py`, `muse/server.py`, `muse/worker.py` | `tests/test_roadmap_v316.py`（本机 WS Upgrade + 回退拒绝实测；公网 WSS 穿透待真机验证） | 已实现（本地闭环通过，待公网实测） |
| R04 | 一键创建节点（默认仅输入节点名，高级项折叠） | P0 | `muse/ui.html`, `muse/routes_content.py` | `tests/test_node_invites.py` + `node --check` | 已实现（接口+语法通过） |
| R05 | 动态准确部署话术（无 `run.py` 错误、`v2` 分支、Python 3.10+、无需公网 IP） | P0 | `muse/nodes.py`, `muse/node_mesh.py` | `tests/test_node_invites.py` | 已实现（单测通过） |
| R06 | 跨平台自动安装脚本（macOS/Linux `sh` + Windows `ps1`） | P0 | `scripts/install_node.sh`, `scripts/install_node.ps1` | `bash -n` 语法校验（待真机 Windows/Linux 实测） | 已实现（待真机） |
| R07 | 邀请码升级（单次、有效期、撤销、SHA-256 哈希、同 `device_id` 断线重入恢复、换发独立节点凭据） | P0 | `muse/node_mesh.py`, `muse/nodes.py` | `tests/test_node_mesh.py`, `tests/test_node_invites.py` | 已实现（单测通过） |
| R08 | 轻量 Worker 角色（无需完整 DB/记忆/LLM Key，允许低配 2C2G） | P0 | `muse/worker.py`, `muse/__main__.py` | `tests/test_node_mesh.py` | 已实现（多进程通过） |
| R09 | 节点自动采集基础/网络/资源/真实能力信息（非静态标签） | P0/P1 | `muse/node_mesh.py::collect_node_profile` | `tests/test_node_mesh.py` | 已实现（单测+多进程通过） |
| R10 | 完整运行健康检查（网络/认证/执行器/工具/浏览器/模型/CPU/内存/队列/最近成功与失败） | P0 | `muse/node_mesh.py`, `muse/worker.py` | `tests/test_node_mesh.py` | 已实现（多进程通过） |
| R11 | 基于任务语义与动态权重的两阶段调度器（附透明选址理由，无能力时拒接） | P0 | `muse/node_mesh.py::schedule_node` | `tests/test_node_mesh.py` | 已实现（单测通过） |
| R12 | 真实远程任务执行（`health_check`/`ping`/`web_search`/`fetch_url`/`system_info`/`list_dir`/`read_text`） | P0 | `muse/worker.py`, `muse/node_mesh.py`, `muse/tools.py` | `tests/test_node_mesh.py`（多进程端到端） | 已实现（多进程通过） |
| R13 | 多节点并行搜索 + 去重聚合 + 单节点离线不拖垮全局 | P0 | `muse/node_mesh.py::dispatch_parallel_tasks`, `aggregate_results` | `tests/test_node_mesh.py` | 已实现（多进程通过） |
| R14 | 分布式任务生命周期（13 种状态、幂等键、租约超时、`side_effect=1` 失联转 `uncertain` 禁盲重试、取消/重试） | P0 | `muse/node_mesh.py` | `tests/test_node_mesh.py` | 已实现（单测通过） |
| R15 | 节点经验记录（按任务类型记录成功率、平均耗时并反哺调度权重） | P1 | `muse/node_mesh.py::record_node_outcome` | `tests/test_node_mesh.py` | 已实现（单测通过） |
| R16 | 节点管理中心 UI 重构（总览统计、能力卡片、测试执行/健康检查/暂停/撤销凭据、分布式任务面板） | P0/P1 | `muse/ui.html` | `node --check` + 实接口校验 | 已实现（待浏览器视觉复验） |
| R17 | 节点安全（独立凭据哈希、凭据轮换、删除即撤销、限流、SSRF 防护、沙箱目录限制、脱敏） | P0 | `muse/node_mesh.py`, `muse/worker.py`, `muse/server.py` | `tests/test_node_mesh.py` | 已实现（单测通过） |
| R18 | 长期记忆升级选型评估 + 时序版本/作用域/图邻居/四路 RRF 混合召回 | P1 | `docs/memory-architecture-eval.md`, `muse/memory_v2.py` | `tests/test_roadmap_v316.py` | 已实现（单测通过；可选向量嵌入待后续按需） |
| R19 | 旧 Agent 深度交接增强（SQLite/JSONL 元数据、SHA-256 增量预览与同步、一键回滚） | P1 | `muse/handover_sync.py`, `muse/routes_ops.py`, `muse/ui.html` | `tests/test_roadmap_v316.py` | 已实现（单测通过） |
| R20 | 闲置算力利用、多 Gateway 注册故障转移、主控租约选举与 epoch 栅栏 | P2 | `muse/mesh_ha.py`, `muse/worker.py`, `muse/routes_content.py`, `muse/ui.html` | `tests/test_roadmap_v316.py` | 已实现（单测通过；多物理主控部署待真机） |
| R21 | 安卓/Windows 客户端节点配对、后台保活、深度链接配对、APK 构建 | P1/P2 | `android-native/` (`NodePairActivity`, `NodeWorkerService`), `scripts/install_node.ps1`, `muse/nodes.py` | `apksigner verify` + `tests/test_roadmap_v316.py`（待真机 Android/Windows 实测） | 已实现（待真机；QR 图形编码未内置） |

## 分支与部署策略

- 开发分支：`feat/node-mesh-v4`（基线 `6fb3c65`）。
- 验收后合并说明：保留 `pre-nodemesh-20261228.db` 快照可随时回滚。
