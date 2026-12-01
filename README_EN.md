<div align="center">

# lingual-audit

Domain-agnostic bidirectional bilingual UI audit Agent Skill and policy-scoped local hybrid RAG CLI for complex web systems

[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-Self--Contained-blue.svg)](SKILL.md)
[![LLM Agnostic](https://img.shields.io/badge/LLM-Agnostic-purple.svg)](#installation)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Open Source](https://img.shields.io/badge/Open%20Source-MIT-green.svg)](LICENSE)
[![CI](https://github.com/littlericeee/lingual-audit/actions/workflows/ci.yml/badge.svg)](.github/workflows/ci.yml)

<br>

[中文](README.md) · [Comparison](#how-it-differs-from-raw-llm-review) · [What it does](#what-it-does) · [Output preview](#output-preview) · [Installation](#installation) · [Usage](#usage) · [How it works](#how-it-works) · [Excel format](#excel-output-format) · [Contributing](CONTRIBUTING.md)

</div>

`lingual-audit` pairs a self-contained Agent Skill with a policy-scoped local hybrid RAG CLI for bidirectional bilingual UI audits on complex web systems. It works from English source to Chinese copy by default, and also in reverse from Chinese source to English copy: the workflow inventories visible UI labels from a running app, checks them against your glossaries and cached web evidence through local retrieval, and exports a color-coded 6-column Excel workbook incrementally as each module finishes.

Complex web apps across e-commerce fulfillment, SaaS, healthcare, manufacturing, finance, and developer tooling accumulate thousands of mistranslations, inconsistent labels, and raw i18n keys over time. Auditing them by hand takes weeks, while handing reference PDFs straight to an LLM often misses short acronyms, invents citations, drifts across menus, and triggers auto-save requests during form clicks. `lingual-audit` separates language judgment from deterministic lookup, citation checks, and spreadsheet verification.

## How it differs from raw LLM review

| Handing reference PDFs straight to an LLM | `lingual-audit` |
|---|---|
| Short 2 to 3 letter acronyms and short CJK labels get skipped | Exact acronym lookup combined with SQLite full-text and CJK bigram indexing |
| Models invent page numbers or cite unrelated glossary rows | Every citation must match a hash inside that item's controlled evidence packet |
| Single-language definitions get used to override target copy | Applicability screening blocks single-language sources from authorizing edits |
| Waiting until the whole app finishes risks losing hours of progress | Saves and exports incrementally after each completed feature module |
| Formula-like strings and verbatim UI copy are hard to inspect | 6-column plain-text workbook with color-coded verdicts and automatic read-back |

## What it does

- **Policy-scoped local hybrid RAG (BYOG + cached web evidence)**: Every workspace opens with an empty corpus slot ready for your own PDF, HTML, Excel, or CSV glossaries without external vector stores or API keys. When local terms are missing, the agent can cache verified web excerpts locally under the same hash checks. Retrieval queries with the source language alone so existing target mistranslations never skew recall, combining exact glossary lookup, full-text and CJK bigram matching, and UI context (with NFKC normalization to fix broken Kangxi radicals in PDFs), then screening domain, region, locale, and bilingual support before ranking local glossaries (L1), cached web sources (L2), and authority level—exposing same-scope conflicts openly while blocking single-language edits.
- **Packet-bound anti-hallucination and controlled fallback**: Every citation must match a real excerpt hash and observed location inside that item's controlled packet, blocking fabricated references and cross-item mix-ups. Reviews fall back to L3 LLM semantic judgment only when neither local nor cached web evidence provides a bilingual standard, marking that rationale explicitly.
- **Bidirectional audit modes**: Audits Chinese UI copy against English labels by default, or reverses the direction to audit English copy against Chinese labels (matching Chinese glossaries and field codes first, while enforcing the same ban on single-language justifications).
- **Mandatory suggestions for every non-keep verdict**: Whenever an item is anything other than "Keep" (`保留`), the suggestion column must stay non-empty. The model infers a fitting translation from the source text and context for missing, pending, or monolingual items, and picks one top candidate when authoritative sources conflict.
- **Incremental per-module delivery**: Each finished menu module writes to disk and appends its sheet right away instead of waiting for hundreds of views to finish.
- **Experimental Playwright explorer with network isolation**: The built-in crawler handles pages with standard semantic attributes across three depth levels, reports empty pages honestly as blocked instead of fully inspected, and isolates outbound writes during probing; for custom DOMs, drive collection through your host browser tool or JSON inventories.
- **Color-coded, formula-safe Excel output**: Produces one worksheet per menu with six distinct verdict fill colors, plain-text protection so formula-like labels stay literal strings, and automatic read-back verification after every export.

## Output preview

![lingual-audit 6-column color-coded Excel audit output preview](examples/sample-audit-preview.png)

This screenshot shows a synthetic SaaS order-fulfillment sheet (`发货管理`, Shipment Management) exported and read-back verified by `lingual-audit`:
- All six verdict colors (`建议修改` Change, `保留` Keep, `来源冲突` Source conflict, `缺译` Missing, `待核对` Pending check, and `单语限制` Monolingual embed) appear for quick visual filtering.
- **Every non-`保留` row carries a concrete suggestion in column D**: `待核对` and `单语限制` infer a Chinese suggestion from the English label and context, `来源冲突` surfaces the top recommended term (`拣货单`), and only `保留` (row 3) leaves column D blank.
- Raw key `order.ship.print_label` is caught as `缺译`, and `=BaseFee + WeightFee` stays literal text rather than evaluating as a spreadsheet formula.
- Under `--direction zh-to-en`, columns B, C, and D switch to `系统中文 | 系统英文 | AI 建议英文`.

<details>
<summary>Expand to view a reverse-mode (<code>--direction zh-to-en</code>) 6-column export sample</summary>

| UI Location | Source Chinese | Target English | AI Suggested English | Verdict | Rationale & Provenance |
|---|---|---|---|---|---|
| Shipment Management > Dispatch Check | 拣货单号 | Picking List No. | Pick List No. | `建议修改` | "拣货单" is standardized as `Pick List` in active `CN_MAINLAND / en-US` glossary (`GLS-0012`). |
| Shipment Management > Dispatch Check | 承运商 | Carrier | `""` | `保留` | Matches canonical glossary term (`GLS-0008`). |
| Shipment Management > Exception Handling | 部分发货 | Order Status | Partial Shipment | `缺译` | English slot shows placeholder copy; suggested from Chinese label and fulfillment context. |

</details>

## Installation

### 1. Install the Agent Skill

Choose the command for your host tool. Supported harnesses detect `SKILL.md` automatically after installation.

**Claude Code**

```bash
npx skills add littlericeee/lingual-audit --global --agent claude-code
```

**Codex**

```bash
npx skills add littlericeee/lingual-audit --global --agent codex
```

**Other agents (Gemini CLI, Cursor, Windsurf, GitHub Copilot, and others)**

```bash
npx skills add littlericeee/lingual-audit --global --agent '*'
```

Omit `--global` to install only in the current project.

**Manual install and model-agnostic use**

For agents not covered by the Skills CLI, or for offline setups, point your assistant at the cloned repository root or copy [SKILL.md](SKILL.md), [references/](references), and [templates/](templates) into your host's skills folder (such as `~/.claude/skills/lingual-audit/` or `~/.codex/skills/lingual-audit/`). Both the workflow and CLI work with any model that can read instructions and run shell commands.

### 2. Install the local Python CLI (required)

The skill relies on the local `lingual-audit` command for SQLite FTS5 indexing, packet-bound citation checks, and Excel export. Clone the repository and install into a virtual environment:

```bash
git clone https://github.com/littlericeee/lingual-audit.git
cd lingual-audit

python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\Scripts\Activate.ps1

python -m pip install -e ".[dev,browser]"

# Optional: needed for the experimental `explore` command or browser tests
python -m playwright install chromium

lingual-audit doctor --json
```

## Usage

Once the skill and CLI are installed, drive the audit in plain language inside your agent chat.

**1. Audit Chinese UI against English source (`en-to-zh`, with local glossaries)**

```text
Use lingual-audit to audit the bilingual EN/zh-CN UI on https://staging.example.com (default en-to-zh).
Put the workspace in /tmp/my-audit-ws and load our local PDF/XLSX glossaries from /tmp/my-glossaries/.
Target region is CN_MAINLAND. Export and verify the Excel workbook after each menu module, with a non-empty AI suggestion for every non-keep verdict.
```

**2. Audit English UI against Chinese source (`zh-to-en`)**

```text
Use lingual-audit in zh-to-en mode to audit the English UI of https://staging.example.com using Chinese as the source of truth.
Initialize /tmp/my-audit-ws with --direction zh-to-en and target locale en-US.
Check official web docs via corpus add-web when local glossaries miss a term, and supply a concrete suggested_en for every verdict other than 保留.
```

**3. Try the built-in offline demo first**

```text
Run the lingual-audit offline synthetic demo from tests/fixtures/ and show me the verified Excel summary.
```

Runtime files stay inside the external `--workspace` directory outside the repository. Exploration runs read-only by default, and the agent persists and appends to the Excel workbook after each completed menu module.

## How it works

```mermaid
flowchart TD
    A["Target Complex Web System (en-to-zh / zh-to-en)"] --> B["Host Browser Capture or Experimental Explorer (quick / standard / thorough)"]
    B --> C["External Workspace Ledger (run.json + records/menu-map.json + pages/*.json)"]
    D["L1 BYOG Corpus (PDF / HTML / XLSX / CSV) + L2 Web Cache (corpus add-web)"] --> E["Deterministic Parsers (pdfplumber / BS4 / openpyxl / CSV + NFKC)"]
    E --> F["Rebuildable SQLite Index (glossary_entries + document_chunks + FTS5 + CJK bigrams)"]
    C --> G["Direction-Aware Context Retrieval (Source Text + UI Hierarchy + Control + Siblings)"]
    G --> F
    F --> H["Controlled Evidence Bundles (packets.json + Applicability + Conflict Flags)"]
    H --> I["Host LLM Review (L1 > L2 > L3; Non-Empty Suggestion on Non-Keep)"]
    I --> J["Packet-Bound Citation Verifier & Concept-Scoped Consistency Audit"]
    J --> K["Incremental 6-Column Color-Coded Formula-Safe Excel + delivery-manifest.json"]
    K --> L["Automatic openpyxl Read-Back Verification"]
```

## Excel output format

| Column | `en-to-zh` header | `zh-to-en` header | Purpose |
|---|---|---|---|
| A | `页面层级` | `页面层级` | Full UI hierarchy (`Menu > Page State > Section > Control`) |
| B | `系统英文` | `系统中文` | Verbatim observed source UI text (explicit text cell, formula-safe) |
| C | `系统中文` | `系统英文` | Verbatim observed target UI text |
| D | `AI 建议中文` | `AI 建议英文` | **Required non-empty whenever verdict ≠ `保留`**. Infer from source text and context for `待核对`, `单语限制`, and `缺译`; pick the top recommendation for `来源冲突`; leave blank only for `保留`. |
| E | `比对结论` | `比对结论` | Color-coded verdict (`保留`, `建议修改`, `缺译`, `来源冲突`, `单语限制`, `待核对`) |
| F | `修改理由与业务依据` | `修改理由与业务依据` | Business-first rationale with brief provenance tag (such as `[WMS-STD-2025 §2.1]` or `[LLM 语义判断]`; set `"review_basis": "llm_semantic_judgment"` in `review.json` when using model judgment with no external hit; required whenever verdict ≠ `保留`) |

`待核对` is reserved strictly for items whose bilingual UI text was not actually verified (such as unpaired controls, single-side observations, or blocked pages). Once bilingual text is verified, decide clearly between `保留` and `建议修改` (aside from `缺译`, `单语限制`, and `来源冲突`).

## Offline verification and manual CLI walkthrough

To inspect the CLI directly without an agent, expand the sections below to run the bundled synthetic fixtures (`tests/fixtures/`), initialize a workspace (including `--direction zh-to-en`), or execute the deterministic test suite.

<details>
<summary>1. Run the end-to-end synthetic demo (from corpus to verified Excel)</summary>

```bash
mkdir -p /tmp/lingual-audit-demo

# Ingest the synthetic corpus and build the SQLite FTS5 index
.venv/bin/lingual-audit corpus ingest --manifest tests/fixtures/corpus/manifest.json --output-dir /tmp/lingual-audit-demo/normalized
.venv/bin/lingual-audit corpus index --normalized-dir /tmp/lingual-audit-demo/normalized --db-path /tmp/lingual-audit-demo/index.sqlite

# Prepare controlled evidence packets (or pass --workspace <dir> to inherit run.json direction, region, locale, and policy; pass --direction zh-to-en for Chinese-source audit)
.venv/bin/lingual-audit review prepare --db-path /tmp/lingual-audit-demo/index.sqlite --records-dir tests/fixtures/records --output /tmp/lingual-audit-demo/packets.json --policy tests/fixtures/corpus/authority_policy.json

# Simulate the host LLM review step using the offline demo helper
.venv/bin/python3 examples/build_demo_review.py /tmp/lingual-audit-demo/packets.json /tmp/lingual-audit-demo/review.json

# Run packet-bound citation validation and cross-menu consistency checks
.venv/bin/lingual-audit review validate --review-file /tmp/lingual-audit-demo/review.json --db-path /tmp/lingual-audit-demo/index.sqlite --records-dir tests/fixtures/records --packets /tmp/lingual-audit-demo/packets.json
.venv/bin/lingual-audit review consistency --review-file /tmp/lingual-audit-demo/review.json

# Export the 6-column color-coded Excel workbook and verify read-back
.venv/bin/lingual-audit export --menu-map tests/fixtures/records/menu-map.json --review-file /tmp/lingual-audit-demo/review.json --output-xlsx /tmp/lingual-audit-demo/audit.xlsx --manifest-output /tmp/lingual-audit-demo/delivery-manifest.json --with-summary
.venv/bin/lingual-audit verify --workbook /tmp/lingual-audit-demo/audit.xlsx --manifest /tmp/lingual-audit-demo/delivery-manifest.json --review-file /tmp/lingual-audit-demo/review.json
```

Open `/tmp/lingual-audit-demo/audit.xlsx` to inspect the color-coded menu sheets, `_Summary`, and `_Consistency`. The final `verify` command outputs `"verified": true`.

</details>

<details>
<summary>2. Initialize your own BYOG workspace (including zh-to-en), add web evidence, and run pytest</summary>

```bash
# Initialize an external workspace (omit --direction for default en-to-zh; zh-to-en defaults target locale to en-US)
.venv/bin/lingual-audit run init \
  --workspace /tmp/my-audit-ws \
  --run-id RUN-20261201-0001 \
  --app-label "My Web System" \
  --industry "order_fulfillment" \
  --direction zh-to-en \
  --depth standard

# Optionally record web-searched excerpts whenever your local glossary misses a term
.venv/bin/lingual-audit corpus add-web \
  --manifest /tmp/my-audit-ws/corpus/manifest.json \
  --url "https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Idempotency-Key" \
  --title "Idempotency-Key" \
  --en-term "Idempotency Key" \
  --zh-term "幂等键" \
  --excerpt "Idempotency Key ensures repeated requests have the same effect as a single request." \
  --policy /tmp/my-audit-ws/corpus/authority_policy.json

# Run deterministic test suite
.venv/bin/python -m pytest -v -p no:anyio
```

</details>

## Design trade-offs

**Screen for applicability before ranking authority.**
In multi-region products, a `zh-HK` label and a `zh-CN` standard (or `en-GB` vs `en-US` spelling) are often valid regional variants, and a single-language source explains what a concept means without authorizing target UI copy (`en_only` under `en-to-zh`; `zh_only` under `zh-to-en`). Checking `(domain, region, target_locale, language_scope)` before comparing `normative_precedence` avoids false overrides and keeps real source conflicts visible.

**Start with exact glossaries, SQLite FTS5, and CJK bigrams before adding dense vectors.**
UI strings are short: acronyms like `SKU` or `SLA` or two-character Chinese terms. Embeddings drift on short labels, and SQLite's built-in `trigram` tokenizer cannot match queries shorter than three characters. A single-file SQLite index with exact channels and CJK bigrams runs offline with no external services or API keys, and produces repeatable test results. The repository also includes a leak-free Golden Set harness split by concept family (`dev` vs `holdout`) to score recall, citation integrity, conflict detection, and abstention precision alongside a three-arm RRF vector ablation hook.

**Isolate `thorough` input probes in a throwaway Playwright context.**
Skipping the Submit button does not prevent backend writes. Modern web forms routinely send `POST` or `PUT` auto-save requests on `input`, `change`, `blur`, or debounced timers. Blocking HTTP and WebSocket traffic (`playwright>=1.48`) for the entire lifetime of an isolated probe context and destroying that context afterward prevents any outbound write. Hosts without request interception skip synthetic input probes automatically.

**Separate the reviewer spreadsheet from the verification manifest.**
Reviewers want a clean sheet they can scan by color, with the UI path on the left and a clear suggestion plus business reason for every non-`保留` row. Engineering verification needs SHA-256 hashes and structured citation IDs. Putting human-readable decisions in the 6-column workbook and machine-checked provenance in `review.json` and `delivery-manifest.json` keeps both files clean.

## Contributing

Issues and pull requests are welcome, especially parser improvements, domain-agnostic golden-set fixtures, browser capture work, and translations. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup instructions, test commands, and sanitization rules.

## License

Released under the [MIT License](LICENSE).

Inspired by route-discovery conventions from `app-docs` and disk-backed session checkpointing from `planning-with-files`. Neither skill is vendored into this repository; all exploration, checkpointing, retrieval, and delivery code is implemented here under the MIT license.
