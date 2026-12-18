# CRADLE

[English](README.md) | **中文**

**C**omprehensive **R**easoning **A**gent for **D**ata-driven **L**ife-cycle **E**valuation：一个 AI 辅助的生命周期评估（LCA）平台。它把不同公司、不同格式的活动数据整合成一份统一的清单，用 LLM Agent 推荐排放因子，再计算并解读环境影响。每条推荐都由研究员审核。

在 A\*STAR 新加坡制造技术研究院（SIMTech）实习期间独立完成（NUS-ISS Industrial Attachment，2026 年 9 月 – 2027 年 1 月）。

## 要解决的问题

做碳足迹研究时，研究员拿到的是一条条活动数据，比如“用电 12,000 kWh”“洗洁精瓶 300 个”。每一条都要在大约 25,000 个排放因子里找到合适的那个，很花专家的时间：

- **关键词规则不够用。** 报纸上的招聘广告，专家选的是印刷纸的因子；洗洁精瓶，选的是瓶子所用塑料的因子。这些都需要判断。
- **每家公司的数据都不一样。** 表格版式、表头和单位各不相同，要先整合，才能计算。

## 怎么做的

CRADLE 按 ISO 14040/44 的四个步骤来做：

```mermaid
flowchart LR
    A[① 目标与范围<br/>功能单位、系统边界、<br/>影响指标] --> B[② 清单<br/>3 种 Excel 版式 + Word 报告表格<br/>→ 一份标准清单]
    B --> C[③ 影响评估<br/>Agent 推荐因子、<br/>研究员审核、<br/>多指标计算]
    C --> D[④ 解读<br/>热点、敏感性、<br/>不确定性、GHG 范围]
```

**排放因子匹配 Agent**（LangGraph）：

```mermaid
flowchart LR
    A[活动<br/>名称、单位、输入输出] --> B[LLM 把查询改写成<br/>因子库的用词]
    B --> C[BM25 检索<br/>候选因子]
    C --> D[LLM 选出前三个<br/>附理由和置信度]
    D --> E[代码校验<br/>只接受真实的因子 ID]
    E --> F[研究员审核<br/>接受 / 改选 / 没有合适的]
    F -. 纠正 .-> G[(纠错记忆)]
    G -.-> D
```

设计原则：

- **LLM 负责选，代码负责算。** 单位换算和所有影响数值都由确定性代码计算，不让 LLM 算。
- **人在回路中。** Agent 预选，研究员确认；每个决定都写进审计日志。
- **数据最小化。** 发给 LLM 的只有脱敏后的活动名、单位和候选因子名。

## 效果

在 26 份专家 LCA 工作簿（3 个服务行业）里的 362 条真实活动上测量：

| 指标 | 结果 |
|---|---|
| 因子匹配 Top-1 / Top-3（与专家选的因子相同） | **67% / 80%**（最初原型：55% / 65%） |
| 检索召回率（专家选的因子在候选里） | **91%**（最初原型：76%） |
| 置信度 ≥ 0.9 的推荐 | **94.5%** 正确 |
| 纠错记忆（5 折模拟），Top-1 | 66% → **75%** |
| 活动分类，与专家一致 | 353 条中 **95%** |
| 平台算出的总量 vs 专家自己的结果 | 20 个中 **19 个**误差在 1% 以内（剩下 1 个是原始工作簿里的错误） |

部分排序规则是看过同一批专家数据后写的，所以 Top-1 可能偏高，最多约 11 个百分点。这一点作为局限写在报告里。

**检索对照实验：** 在候选名额相同的条件下，比较了关键词（BM25）、向量（bge-small-en-v1.5）和混合（RRF）检索。加上 LLM 改写查询后，BM25 的召回率最高（89.5%，混合检索是 81.2%），所以保留了更简单的方案。对照组还证明：加入向量结果后看似有的提升，其实只来自多给的候选名额。

**模型对比：** 同一套流水线在 362 条活动上换了三个快速档模型：

| 模型 | Top-1 | Top-3 | 每个请求 | 置信度 ≥ 0.9 时 Top-1 的准确率 |
|---|---|---|---|---|
| DeepSeek（deepseek-flash，默认） | 67.1% | 80.1% | 6.4 秒 | 94.5% |
| OpenAI（gpt-6-luna） | 69.3% | 78.7% | 3.4 秒 | 96.2% |
| Qwen（qwen3.8-flash） | 64.4% | 75.7% | 4.8 秒 | 86.7% |

在同一批活动上做配对检验（McNemar 精确检验）：DeepSeek 和 OpenAI 没有显著差别（Top-1 p = 0.20）。Qwen 高置信度的建议更不可靠，而审核页正是按这个门槛判断哪些建议比较可信。这次测试里 OpenAI 更快也更便宜；换模型只要改 `.env` 里的三行。

**试过但没采用的两个实验**（都用回归检查和存好的基线比）：

- *关掉 DeepSeek 的推理（“思考”）模式*：token 少约 27%，但 Top-1 降了 3 个点（67.1% → 64.1%，配对检验 p = 0.09），所以保留推理模式。这个设置仍可通过 `LLM_EXTRA_BODY` 打开。
- *第二个模型复核低置信度的建议*（复核 Agent：OpenAI 复核置信度低于 0.9 的约 200 个第 1 名）：93% 的时候同意，改了 13 个：4 个错改对、2 个对改错、7 个错的仍然错。Top-1 只从 67.1% 升到 67.7%（p = 0.69），却多用约 40% 的 token，所以复核步骤默认关闭。

**评判开放式回答（LLM-as-judge）：** 问答 Agent 的规则评估查三件事——查对工具、答出该有的事实、每个数字都能在工具结果里找到；但判断不了回答有没有真正答到问题。另一个模型（OpenAI，回答问题的模型不给自己打分）对每个回答评三次：*答到了问题*、*和工具结果及 Agent 收到的说明一致*、*清楚*（`scripts/judge_ask.py`）。为了看两种方法各能抓到什么，加了已知是错的回答作对照（2026-12，两份研究、20 题）：

| 对照回答 | 规则抓到 | 裁判抓到 |
|---|---|---|
| 改了一个数字（×1.37） | 30 / 30 | 30 / 30 |
| 换成另一道题的回答 | 30 / 40 | **40 / 40** |

全部 110 个回答里两种方法 82% 一致（Cohen's kappa 0.62）；94% 的回答裁判三次判断相同。逐条读意见不同的回答，找到了规则抓不到的真问题（回答加了数据没说的安慰性结论、拿单位不同的数量给活动排名），已在 Agent 的提示词里改掉并重新评估。也看清了裁判自己的局限：一开始它看不到活动名和 Agent 收到的说明，误判了不少；对“系统怎么用”这类其实正确的说法也偏严。所以裁判用来找出值得人读的回答，不作通过 / 不通过的关卡。

## 截图

演示数据（数量是虚构的），只用公开因子库（SEFR 和文献因子）。

**Match & review（匹配与审核）页：** Agent 建议的因子、置信度和理由；研究员可以批量接受、改选其他建议、搜索因子库或手动录入因子。

![匹配与审核页](docs/images/review.png)

**结果页：** 按生命周期阶段 × 类别的影响（颜色越深越是热点），以及贡献最大的活动。

![结果页](docs/images/results.png)

**Process Map：** 由清单自动生成；每个阶段一个过程，输入（绿）、输出（蓝）、中间流（橙）连线上标着数量。

![Process Map](docs/images/process-map.png)

## 功能

- **清单：** 文件预览；自动识别 3 种 Excel 版式和 Word 报告表格；列映射（先用规则，认不出的表头再问 LLM）；单位标准化；过程图（Process Map）
- **影响评估：** 因子匹配 Agent、可批量接受的匹配与审核页、手动录入因子（审核时或在因子库页）、纠错记忆、全公司总量分摊（如按人日）、多指标计算（GWP100、CED、ReCiPe 2016）
- **解读：** 按阶段和类别的热点、贡献最大的活动、完整性检查、敏感性分析（换成 Agent 的其他候选）、Monte Carlo 不确定性（95% 范围）、数据质量评分、GHG Protocol 范围
- **问答：** 用原生 Function Calling 的 Agent 从 12 个分析工具里自己选着查，回答关于研究的问题；正在查什么、回答文字经 SSE 流式显示；可以追问（最多带 10 轮）；回答里的每个数字都用代码和工具结果核对，对不上的重答或标出
- **方法说明（RAG）：** 问“系统怎么算、为什么这样做”时，从 [`docs/methodology/`](docs/methodology)（40 个小节）检索后回答：BM25 + 可选的本地向量模型（fastembed 的 bge-small，RRF 合并排名），回答注明出自哪几节
- **MCP server：** 用上 [Model Context Protocol](https://modelcontextprotocol.io) 的全部三种原语，Claude Desktop 等 MCP 客户端可以直接使用研究：14 个只读 **tools**（模型决定何时调用）、用户可附进对话的 **resources**（研究摘要、每份方法说明全文）、作为预设任务的 **prompts**（检查研究、解释结果、比较因子选择），填 study id 时有自动补全
- **账号：** 研究员、审核人、管理员三种角色，邮件找回密码，审计日志
- **导出：** Excel 和 JSON，包含活动表、影响结果、摘要和审计日志

## 工程化

- **测试：** 共 688 个自动化测试：后端 526 个（覆盖率 96%）、前端 158 个、浏览器端到端 4 个（Playwright）
- **CI：** 每个 PR 都跑 lint、测试、覆盖率、安全扫描（依赖、代码、容器镜像）、Docker 冒烟测试和浏览器测试
- **CD：** 合并到 `main` 后通过 GitHub Actions → OIDC → SSM 自动部署到 AWS，不存长期云密钥，也不开 SSH 端口
- **运维：** 每次部署后自动检查健康状态和安全响应头；数据库备份并检查能否恢复；每日磁盘快照
- **LLM 可观测性：** 每次调用 LLM 都有记录（哪一步、模型、token、耗时、prompt 指纹、发出的内容和回答），附报表脚本；改了检索或 prompt 后，用回归检查和存好的基线比准确率；问答 Agent 也有一套 20 题的评估，在两份研究上跑，含追问、方法问题和四道提示注入题（指令藏在活动名、阶段名、研究员自己加的因子名里，以及直接要系统提示词），检查查对工具、答出该有的事实和出处、每个数字都能在工具结果里找到，并报告每个回答的 token 和耗时（2026-12，DeepSeek：中位数约 4,700–7,700 token、1.5–2.5 秒，p95 最多约 11,500 token、3.6 秒）；开放式回答另由第二个模型评判（见“效果”）；同样的追踪也能按 OpenTelemetry（OTLP，GenAI 语义约定）发给 Jaeger、Langfuse、Grafana 等，一次运行或一次问答是一棵 trace，按顺序看到每次 LLM 调用和工具调用（默认关；prompt 原文要明确打开才发）
- **压测和安全测试：** 20 个并发用户、0 错误、p95 低于 400 ms；OWASP ZAP 基线扫描 0 失败
- **防止 LLM 费用被刷：** 调用模型的接口按用户限流（默认每小时 60 次问答、20 次 Agent 运行，在 `.env` 里改）；超了返回 429 并说明还要等多久

## 技术栈

Python 3.12 · FastAPI · SQLAlchemy + Alembic · LangGraph · OpenAI 兼容的 LLM API（默认 DeepSeek）· React 19 + TypeScript + Vite + Ant Design · PostgreSQL · Docker · GitHub Actions · AWS（EC2、SSM）· pytest · Vitest · Playwright · Locust

## 本地运行

需要：Docker Desktop，以及一个 OpenAI 兼容 LLM 的 API key。

```bash
cp .env.example .env      # 填 LLM_BASE_URL、LLM_API_KEY、LLM_MODEL
docker compose up --build
docker compose exec backend python backend/app/users.py create-admin
```

浏览器打开 http://localhost:8080 登录。

**仓库里不含排放因子库。** ecoinvent 是商业许可数据，其他来源的版权属于各自的发布方。要用自己的因子，按 `backend/tests/data/` 里样例的列名准备 CSV（`factors.csv`、`impact_categories.csv`、`factor_impacts.csv`），然后运行：

```bash
DATABASE_URL=postgresql+psycopg://lca:lca@localhost:5432/lca \
  uv run scripts/import_factors.py --data-dir <你的文件夹>
```

`data/demo/` 里有两份演示文件（数量都是虚构的），可以在 Inventory 页导入。

不用 Docker 的开发方式、部署、CI/CD 和每个功能的详细说明见[开发笔记](docs/dev-notes.md)。

## 目录

```
backend/app/          FastAPI 应用：抽取、单位、LCIA、解读、导出、账号
backend/app/agent/    LangGraph Agent：分类、因子匹配、问答
backend/tests/        后端测试
frontend/src/         React 页面和组件
frontend/e2e/         Playwright 浏览器测试
scripts/              评估脚本（匹配、问答和裁判模型评估、检索实验、多模型对比、端到端核对）
scripts/poc/          最初的原型（第 4 周），保留作为基线结果的来源
deploy/               生产配置和运维脚本
loadtest/             Locust 压测
data/demo/            演示文件（数量虚构）
```

## 许可证

[MIT](LICENSE)
