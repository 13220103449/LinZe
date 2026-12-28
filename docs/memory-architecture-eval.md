# 林泽（LinZe）长期记忆架构选型评估（R18）

> 评估日期：2026-12-28  
> 结论：**保持本地优先、零重型外部依赖（SQLite + CJK FTS5），不引入强制 Docker/Qdrant/Neo4j/SaaS 依赖；吸收 6 个主流记忆系统的关键机制，落地为纯标准库 `muse/memory_v2.py`。**

## 1. 六大主流方案与林泽现有基线对比

| 方案 | 核心架构 | 突出优势 | 落地成本 / 依赖 | 是否适合作为林泽默认底座 |
|---|---|---|---|---|
| **Mem0** | 向量库 + 知识图谱双存储 | 事实抽取成熟、支持 `user`/`agent`/`session`/`org` 多作用域隔离 | 通常需外部向量库 + LLM 抽取调用 | **部分吸收**：吸收 `scope` 作用域隔离，不强绑定外部向量库 |
| **Graphiti** | 时序知识图谱（Zep 生态） | 显式记录事实的生效/失效时间线，擅长处理事实覆盖与矛盾变更 | 通常需 Neo4j / FalkorDB 图数据库 | **核心吸收**：在 SQLite `memories` 表新增 `entity_key`、`valid_from`、`valid_until`、`supersedes_id`、`status='superseded'` |
| **Hindsight** | 四路并行混合检索（语义 + BM25 + 图 + 时序）+ 重排 | 多策略融合（RRF）召回准确率显著高于单一索引 | 自托管需多索引组件或云服务 | **核心吸收**：在 `muse/memory_v2.py` 实现纯标准库 **多路 RRF 融合**（CJK FTS5 BM25 + 实体键精确命中 + 时序有效窗口 + 图邻居关联 + 重要度） |
| **Honcho** | 对等体（Peer）画像与对话推理 | 为用户与 Agent 分别建模，擅长伴侣/个性化对话一致性 | 托管 SaaS API，数据出域风险 | **部分吸收**：实现纯本地 `peer_profile_summary()` 按作用域/分类汇总稳定事实，避免用户隐私外传 |
| **OpenViking** | 文件原生上下文数据库 | 把本地文件、`SKILL.md`、工作区资产作为一等记忆公民 | 本地运行需额外服务适配 | **核心吸收**：`source_ref` 字段关联工作区文档/技能路径，配合现有只读 `load_skill` 与交接摘要 |
| **MemOS** | OS 式分层记忆调度（工作/短期/长期分页） | 上下文预算管理精细 | 全套运行时较重，与现有 `muse/agent.py` 重叠 | **思路对齐**：林泽已有 `0-token 规则 -> 滑动窗口 -> 滚动摘要 -> 长期记忆 -> 技能按需加载` 5 层机制 |
| **林泽现有基线** (`muse/search.py` + `memories`) | SQLite CJK U+200B FTS5 + 软删除 | 零依赖、单文件、易备份回滚、中文二元分词稳定 | 无外部服务 | **保留为主存储底座** |

## 2. 本轮实际落地（`muse/memory_v2.py`）

1. **非破坏性迁移（零丢数据）**：对既有 `memories` 表执行安全 `ALTER TABLE`，追加 `entity_key`、`scope`、`source`、`source_ref`、`confidence`、`valid_from`、`valid_until`、`supersedes_id`；新增轻量 `memory_edges` 关系边表（纯 SQLite）。
2. **时序版本化写入（`upsert_temporal_fact`）**：当同一 `(scope, entity_key)` 更新新事实时，旧记录不再静默覆盖或双倍冲突，而是标记 `status='superseded'` 并写入 `valid_until`，新记录通过 `supersedes_id` 串成可追溯历史链（`memory_history()`）。
3. **四路混合 RRF 召回（`hybrid_recall`）**：
   - 路径 A：既有 CJK FTS5 BM25 全文检索（`muse/search.py`）
   - 路径 B：`entity_key` / 关键词精确匹配
   - 路径 C：时序有效性过滤（默认排除已 `superseded` / 过期事实）+ 更新度加权
   - 路径 D：`memory_edges` 1-hop 图邻居扩展 + `importance` / `confidence` 加权
4. **作用域与本地画像**：支持 `global` / `user` / `bot:<id>` / `workspace` 隔离查询，并提供 `peer_profile_summary()` 供提示词按需引用。
5. **接口暴露**：
   - `GET /api/memories/search_hybrid?q=...&scope=...&include_history=0|1`
   - `GET /api/memories/history?entity_key=...&scope=...`
   - `POST /api/memories/upsert_fact`

## 3. 尚未引入项及边界（诚实标注）
- **稠密向量嵌入（Dense Embeddings / Cross-Encoder）**：目前纯标准库不内置本地神经网络推理；若未来需语义同义召回，可作为**可选插件**接入用户自有 OpenAI-compatible `/v1/embeddings` 或本机 Ollama，但不作为硬依赖。
