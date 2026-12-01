<div align="center">

# lingual-audit

面向复杂 Web 系统的双向双语界面审译 Agent Skill 与受控本地 RAG 工具

[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-Self--Contained-blue.svg)](SKILL.md)
[![LLM Agnostic](https://img.shields.io/badge/LLM-Agnostic-purple.svg)](#安装)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Open Source](https://img.shields.io/badge/Open%20Source-MIT-green.svg)](LICENSE)
[![CI](https://github.com/littlericeee/lingual-audit/actions/workflows/ci.yml/badge.svg)](.github/workflows/ci.yml)

<br>

[English](README_EN.md) · [区别对比](#和直接让大模型审译的区别) · [主要功能](#主要功能) · [效果预览](#效果预览) · [安装](#安装) · [对话用法](#对话用法) · [工作流](#工作流总览) · [Excel 规范](#6-列-excel-交付规范) · [参与贡献](CONTRIBUTING.md)

</div>

`lingual-audit` 包含一套 Agent Skill 和对应的本地命令行工具，用来双向审译复杂 Web 系统的中英文界面词条。它既支持以英文为基准校对中文（默认），也支持以中文为基准校对英文：先采集运行中系统的界面文案，再走受控本地混合 RAG（本地术语库 + 联网查证缓存），结合大模型语言判断完成审译与引用核验，按模块增量导出带颜色标注、防公式注入的 6 列 Excel 审查表。

电商履约、SaaS、医疗、制造、金融和开发者平台这类复杂 Web 系统，跑久了常会在几百个页面里攒下错译、漏译、裸露 i18n Key 或跨菜单译名不一致的问题。靠人工翻查往往要花几周；把参考 PDF 直接丢给大模型，又容易漏掉短词、编造出处、前后菜单译法打架，甚至在点页面时误触表单自动保存。`lingual-audit` 把这两件事拆开：语言判断交给大模型，本地检索、引用核验和 Excel 回读交给确定性工具。

## 和直接让大模型审译的区别

| 直接把参考 PDF 丢给大模型 | `lingual-audit` |
|---|---|
| 两三个字母的缩写和短中文词经常漏掉 | 精确词表匹配 + 本地全文检索与中文二元组索引 |
| 容易编造页码、条款号，或者引到无关条目 | 每条引用必须命中当前词条证据包里的哈希与记录 |
| 单语概念定义容易被拿来硬套目标语言译名 | 先按领域、地区和双语性质过滤，禁止单语资料背书改译 |
| 几百个页面全扫完才出表，中途断了不好接续 | 每做完一个功能模块就落盘并增量更新到 Excel |
| 表格里的公式文本和原词不好核对 | 6 列纯文本单元格防公式注入，导出后自动回读校验 |

## 主要功能

- **受控本地混合 RAG（自带术语库 + 联网查证缓存）**：每个工作区初始化即带空白语料槽位，任何行业放入自己的 PDF、HTML、Excel 或 CSV 术语表就能离线跑通，不依赖外部向量库或 API Key；本地未命中时可联网查证，并将原文摘录落盘入库参与同一套索引与核验。检索只用基准语言做主召回，避免页面上原有的错误译文带偏搜索，结合精确词表、全文与中文二元组及页面上下文（解析层同时做 NFKC 归一化修复 PDF 康熙部首乱码）筛出适用领域、地区和双语资料，再按本地库（L1）> 联网缓存（L2）> 规范等级裁决；遇到同范围权威冲突直接标出，单语定义不能越权背书改译。
- **证据包级防幻觉与可控降级**：每条修改引用必须命中当前词条证据包里的真实原文哈希与观察位置，拦截编造出处和跨词条错配；仅在本地与联网都缺少外部双语标准时，才降级到 L3 模型语义判断并在理由栏明确标注。
- **双向审译模式**：默认以英文为基准校对中文（输出 AI 建议中文）；开启反向模式后，以中文为基准校对英文（默认目标语言切为美式英语，改用中文术语与字段编码主查索引，同样禁止用纯中文概念定义背书英文改译，并导出 AI 建议英文）。
- **非“保留”状态必填建议译文**：只要结论不是“保留”（含建议修改、缺译、来源冲突、单语限制、待核对），D 列必须填写具体建议译文，不允许留空。待核对、单语限制和缺译在没有双语标准时由模型结合原文和上下文给出建议，来源冲突则填入最推荐的译名；只有“保留”允许留空。
- **按模块增量交付**：完成一个菜单模块的采集和审译后立刻落盘并更新 Excel，做完一块多一张工作表，不用等几百个页面全部跑完。
- **实验性自动采集与断网保护**：实验性无头采集器适合带标准语义属性的页面，如果在页面抓不到词条会如实记为阻塞而不会虚报完成，深度探测会在隔离环境下切断网络写请求；遇到自定义 DOM 的复杂系统，可直接配合宿主浏览器工具采集。
- **6 列着色 Excel 与自动回读**：按菜单分工作表输出，6 种结论各自配有浅色背景方便筛选。所有单元格写入纯文本，避免公式文本被 Excel 求值，导出后还会自动回读核对内容、颜色与文件摘要。

## 效果预览

![lingual-audit 6 列着色 Excel 审译输出示例](examples/sample-audit-preview.png)

上图是 SaaS 订单履约场景下由 `lingual-audit export` 导出并通过 `openpyxl` 回读验收的 `发货管理` 工作表：
- 6 种浅底色结论状态（`建议修改`、`保留`、`来源冲突`、`缺译`、`待核对`、`单语限制`）齐全，方便业务按颜色筛选。
- **除 `保留`（第 3 行）外，其余 5 种非 `保留` 状态均在 D 列给出具体 `AI 建议中文`**（如 `待核对`、`单语限制` 据英文和上下文推测，`来源冲突` 给出最推荐译名“拣货单”）。
- 裸露的 i18n Key（`order.ship.print_label`）会被标成 `缺译`，`=BaseFee + WeightFee` 按纯文本保留，不会在 Excel 里触发公式求值。
- 当使用 `--direction zh-to-en` 以中文为基准校对英文时，B、C、D 三列会自动切为 `系统中文 | 系统英文 | AI 建议英文`。

<details>
<summary>展开查看反向模式（<code>--direction zh-to-en</code>）6 列导出样例表</summary>

| 界面位置 | 系统中文 | 系统英文 | AI 建议英文 | 校对结论 | 依据与说明 |
|---|---|---|---|---|---|
| 发货管理 > 出库复核 | 拣货单号 | Picking List No. | Pick List No. | `建议修改` | 中文术语“拣货单”在当前生效的 `CN_MAINLAND / en-US` 术语表中规范译为 `Pick List`（`GLS-0012`）。 |
| 发货管理 > 出库复核 | 承运商 | Carrier | `""` | `保留` | 当前英文与系统术语表一致（`GLS-0008`）。 |
| 发货管理 > 异常处理 | 部分发货 | Order Status | Partial Shipment | `缺译` | 系统英文仍为占位文案，按上下文与标准物流术语建议译为 `Partial Shipment`。 |

</details>

## 安装

### 1. 安装 Agent Skill

根据你使用的宿主工具选择对应的命令（支持 Skills CLI 的工具会在安装后自动识别 `SKILL.md`）：

**Claude Code**

```bash
npx skills add littlericeee/lingual-audit --global --agent claude-code
```

**Codex**

```bash
npx skills add littlericeee/lingual-audit --global --agent codex
```

**其他 Agent（Gemini CLI、Cursor、Windsurf、GitHub Copilot 等）**

```bash
npx skills add littlericeee/lingual-audit --global --agent '*'
```

去掉 `--global` 则只安装到当前项目。

**手动安装与通用模型配合**

如果宿主工具不支持 Skills CLI，或需要在离线环境下使用：直接让 Agent 读取克隆后的仓库根目录，或把 [SKILL.md](SKILL.md)、[references/](references) 和 [templates/](templates) 复制到宿主的 Skills 目录（例如 `~/.claude/skills/lingual-audit/` 或 `~/.codex/skills/lingual-audit/`）。审译规范和命令行工具本身不绑定特定模型，任何能读文档和调用本地终端的助手都能配合使用。

### 2. 安装本地 Python CLI（必需）

Skill 里的词条检索、引用核验和 Excel 导出都依赖本机 `lingual-audit` 命令。克隆仓库后建议在独立虚拟环境中安装：

```bash
git clone https://github.com/littlericeee/lingual-audit.git
cd lingual-audit

python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\Scripts\Activate.ps1

python -m pip install -e ".[dev,browser]"

# 如需运行实验性 explore 或完整浏览器测试，还需安装 Chromium
python -m playwright install chromium

lingual-audit doctor --json
```

## 对话用法

装好 Skill 和 CLI 后，可以直接在对话里给 Agent 下指令。

**1. 英文基准校对中文（`en-to-zh`，带本地术语表）**

```text
请用 lingual-audit 审译 https://staging.example.com 的中英文界面（默认 en-to-zh）。
工作区放在 /tmp/my-audit-ws，本地术语表（PDF 和 XLSX）在 /tmp/my-glossaries/。
目标地区 CN_MAINLAND，目标语言 zh-CN。每完成一个菜单模块就增量导出并校验 Excel，除“保留”外每行都填写 AI 建议中文。
```

**2. 中文基准校对英文（`zh-to-en`，国内系统出海常用）**

```text
请用 lingual-audit 的 zh-to-en 模式审译 https://staging.example.com（以界面中文为基准校对英文文案）。
初始化工作区 /tmp/my-audit-ws 时加上 --direction zh-to-en，目标语言设为 en-US。
遇到本地库没有的词先联网查官方文档并用 corpus add-web 落盘；除“保留”外每行都必须给出具体 AI 建议英文。
```

**3. 先用仓库内置离线样例跑一遍**

```text
请运行 lingual-audit 的 tests/fixtures/ 离线合成样例，把生成的 Excel 审查表和校验结果发给我看看。
```

运行期间，所有状态账本、语料索引和 Excel 产物都会写到仓库外的 `--workspace` 目录。Agent 默认保持只读采集，每做完一个菜单模块就落盘并往 Excel 里追加对应 Sheet。

## 工作流总览

```mermaid
flowchart TD
    A["目标复杂 Web 系统 (en-to-zh / zh-to-en)"] --> B["宿主浏览器采集 或 实验性 CLI Explorer"]
    B --> C["外部工作区账本 (run.json + records/menu-map.json + pages/*.json)"]
    D["L1 自带术语库 (PDF / HTML / XLSX / CSV) + L2 联网缓存 (corpus add-web)"] --> E["确定性解析器 (pdfplumber / BS4 / openpyxl / CSV + NFKC)"]
    E --> F["可重建 SQLite 索引 (glossary_entries + document_chunks + FTS5 + CJK 二元组)"]
    C --> G["按审译方向上下文检索 (基准词 + 页面层级 + 控件类型 + 同级词条)"]
    G --> F
    F --> H["受控证据包 (packets.json + 适用性筛选 + 冲突标记)"]
    H --> I["宿主 LLM 审译 (L1 > L2 > L3; 非保留状态必填建议译文)"]
    I --> J["证据包级引用核验 & 跨菜单同概念一致性检查"]
    J --> K["按模块增量导出 6 列着色防公式注入 Excel + delivery-manifest.json"]
    K --> L["自动 openpyxl 回读验收"]
```

## 6 列 Excel 交付规范

| 列 | `en-to-zh` 表头 | `zh-to-en` 表头 | 内容要求 |
|---|---|---|---|
| A | `页面层级` | `页面层级` | 完整界面层级路径（`菜单 > 页面状态 > 区域 > 控件`） |
| B | `系统英文` | `系统中文` | 页面观测到的基准语言原文（纯文本单元，防公式注入） |
| C | `系统中文` | `系统英文` | 页面观测到的待审目标语言原文（缺失时留空） |
| D | `AI 建议中文` | `AI 建议英文` | **只要结论不是 `保留` 就必须填写非空建议**：`待核对`、`单语限制`、`缺译` 据基准语言与上下文推测，`来源冲突` 填最推荐译名；仅 `保留` 时留空 |
| E | `比对结论` | `比对结论` | 6 类着色结论状态，见下表 |
| F | `修改理由与业务依据` | `修改理由与业务依据` | 只要结论不是 `保留` 就必须填写，写清业务含义、风险和出处标签（如 `[WMS-STD-2025 §2.1]`、`[Web:w3.org]`、`[LLM 语义判断]`；使用模型自身语义判断时，在 `review.json` 中显式标记 `"review_basis": "llm_semantic_judgment"`，仅限无外部权威命中场景） |

`待核对` 只放确实没核对到双语的情况（未配对、单侧未观测、页面受限未展开）。只要中英文都已经核对到，就不留中间态，除 `缺译`、`单语限制`、`来源冲突` 外，直接在 `保留` 和 `建议修改` 里二选一。

| `比对结论` | 单元格底色 | 适用场景 |
|---|---|---|
| `保留` | 浅绿 `#E8F5E9` | 已核对双语，当前译文准确且上下文一致（D 列留空） |
| `建议修改` | 浅黄 `#FFF8E1` | 已核对双语，存在错译、不规范或同领域跨菜单漂移（D 列填建议译文） |
| `缺译` | 浅红 `#FFEBEE` | 目标语言为空或暴露原始 i18n Key（D 列补齐建议译文） |
| `来源冲突` | 浅橙 `#FFF3E0` | 同一适用范围内存在多个权威来源译法冲突，D 列填最推荐译名、F 列列明双方依据 |
| `单语限制` | 浅灰 `#ECEFF1` | 已确认的单语内嵌 iframe 或第三方组件（D 列给参考译名方便排查） |
| `待核对` | 浅紫 `#F3E5F5` | 确实没核对到双语（控件未配对、单侧观测或页面受限阻塞；D 列据基准文本推测建议译文） |

## 离线验证与 CLI 手动运行

如果想绕开对话，直接用 CLI 跑通仓库自带的脱敏合成样例（`tests/fixtures/`），或者手动初始化外部工作区（含 `--direction zh-to-en`）与运行测试，可以展开下面的命令直接复制执行：

<details>
<summary>1. 用内置合成样例跑通完整流程（从建库到校验 Excel，不依赖外部网络）</summary>

```bash
mkdir -p /tmp/lingual-audit-demo

# 解析合成语料并建立 SQLite FTS5 索引
.venv/bin/lingual-audit corpus ingest --manifest tests/fixtures/corpus/manifest.json --output-dir /tmp/lingual-audit-demo/normalized
.venv/bin/lingual-audit corpus index --normalized-dir /tmp/lingual-audit-demo/normalized --db-path /tmp/lingual-audit-demo/index.sqlite

# 为合成界面词条生成受控证据包（工作区模式可传 --workspace <dir> 自动继承 run.json 的方向、地区、语言和策略；中文基准校对英文可传 --direction zh-to-en）
.venv/bin/lingual-audit review prepare --db-path /tmp/lingual-audit-demo/index.sqlite --records-dir tests/fixtures/records --output /tmp/lingual-audit-demo/packets.json --policy tests/fixtures/corpus/authority_policy.json

# 用离线示例脚本模拟宿主 LLM 输出审译结果
.venv/bin/python3 examples/build_demo_review.py /tmp/lingual-audit-demo/packets.json /tmp/lingual-audit-demo/review.json

# 证据包级引用核验 + 跨菜单一致性检查
.venv/bin/lingual-audit review validate --review-file /tmp/lingual-audit-demo/review.json --db-path /tmp/lingual-audit-demo/index.sqlite --records-dir tests/fixtures/records --packets /tmp/lingual-audit-demo/packets.json
.venv/bin/lingual-audit review consistency --review-file /tmp/lingual-audit-demo/review.json

# 导出 6 列着色 Excel（附 _Summary / _Consistency）并执行自动回读验收
.venv/bin/lingual-audit export --menu-map tests/fixtures/records/menu-map.json --review-file /tmp/lingual-audit-demo/review.json --output-xlsx /tmp/lingual-audit-demo/audit.xlsx --manifest-output /tmp/lingual-audit-demo/delivery-manifest.json --with-summary
.venv/bin/lingual-audit verify --workbook /tmp/lingual-audit-demo/audit.xlsx --manifest /tmp/lingual-audit-demo/delivery-manifest.json --review-file /tmp/lingual-audit-demo/review.json
```

跑完后打开 `/tmp/lingual-audit-demo/audit.xlsx` 就能看到按菜单分 Sheet 的 6 列着色审查表，且 `verify` 会返回 `"verified": true`。

</details>

<details>
<summary>2. 初始化自己的工作区（含 zh-to-en 模式）、录入联网证据与运行 pytest</summary>

```bash
# 初始化外部工作区（默认 en-to-zh；若中文基准校对英文，传 --direction zh-to-en，默认目标语言自动切为 en-US）
.venv/bin/lingual-audit run init \
  --workspace /tmp/my-audit-ws \
  --run-id RUN-20261201-0001 \
  --app-label "示例复杂 Web 系统" \
  --industry "order_fulfillment" \
  --direction zh-to-en \
  --depth standard

# 本地库缺失时，随时用 corpus add-web 录入联网查证的网页摘录
.venv/bin/lingual-audit corpus add-web \
  --manifest /tmp/my-audit-ws/corpus/manifest.json \
  --url "https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Idempotency-Key" \
  --title "Idempotency-Key" \
  --en-term "Idempotency Key" \
  --zh-term "幂等键" \
  --excerpt "Idempotency Key ensures repeated requests have the same effect as a single request." \
  --policy /tmp/my-audit-ws/corpus/authority_policy.json

# 运行确定性测试集
.venv/bin/python -m pytest -v -p no:anyio
```

</details>

## 几个关键取舍

**先筛适用范围，再比来源优先级。**
多地区系统里，港台译名（`zh-HK`）和内地标准（`zh-CN`）或不同英文地区拼写很多时候只是地区习惯不同，不算错译；单语概念定义能解释含义，但不能拿来给另一种语言的界面改译背书（`en-to-zh` 禁 `en_only`，`zh-to-en` 禁 `zh_only`）。先按领域、地区、语言变体和双语性质筛一遍，再在同一适用范围内按 `authority_policy.json` 裁决，遇到真实冲突标成 `来源冲突` 并把最推荐译名放进 D 列待拍板。

**先用精确词表 + SQLite FTS5 + CJK 二元组，向量检索做成可选消融项。**
Web 界面里的词条大多很短，比如 `SKU`、`SLA` 这类缩写或者两三个字的中文术语。纯向量检索在短词上容易跑偏，SQLite 自带的 `trigram` 分词器也匹配不了少于 3 个字符的词。单文件 SQLite 加上精确通道和二元组索引，不依赖外部服务和 API Key，本地离线就能稳定复现结果。仓库里同时内置了按概念家族（`concept_family`）隔离 `dev`/`holdout` 的黄金集评测，覆盖召回率、引用完整性、冲突检出和弃权精度等指标，并预留了 RRF 向量融合接口，可在黄金集上直接跑三组消融对比（裸读 vs 词表+FTS vs 混合向量），看数据再决定是否开启。

**`thorough` 模式输入测试数据时，必须上独立 Context 断网。**
只靠“不点提交按钮”并不安全，现在很多 Web 表单在 `input`、`change`、`blur` 甚至防抖定时器里就会发 `POST` 自动保存。在独立隔离的 Context 里禁掉 Service Worker、全程拦住 HTTP/WebSocket 请求（依赖 `playwright>=1.48`）、测完立刻销毁 Context，才能确保不会往后端写脏数据。

**把人工看审的 Excel 和机器校验的 JSON 分开。**
业务同学看表时，希望左边一眼看清页面层级、中间靠颜色筛出待改项、非“保留”行直接就能拿到 AI 建议译文和业务理由；工程验收则需要行级 SHA-256 哈希和可核验的出处 ID。Excel 保持 6 列干净好读，完整的结构化出处和校验信息放在同目录的 `review.json` 和 `delivery-manifest.json` 里，两边互不干扰。

## 参与贡献

欢迎提 Issue 或 PR，比如补充多格式语料解析、跨行业脱敏测试样例、浏览器采集改进或文档翻译。具体环境搭建和检查命令见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

页面探索和文件化续跑的思路参考了 `app-docs` 与 `planning-with-files`，本仓库未打包任何第三方 Skill，所有规范、模板和工具链均按 MIT 协议独立实现。
