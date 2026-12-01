import json
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from lingual_audit.cli import main
from lingual_audit.contracts import EXIT_CODES, sha256_text, validate_payload
from lingual_audit.corpus import (
    add_web_evidence,
    build_sqlite_index,
    compute_corpus_snapshot_hash,
    ingest_corpus,
    resolve_web_normative_level,
)
from lingual_audit.corpus.normalize import cjk_bigrams, normalize_text
from lingual_audit.retrieval import retrieve_for_item, retrieve_for_page
from lingual_audit.review import prepare_review_packets, validate_reviews_against_index
from lingual_audit.state import atomic_write_json, init_workspace, load_run_state, resume_workspace

FIXTURES = Path(__file__).parent / "fixtures" / "corpus"


def _records(directory, filename):
    return [
        json.loads(line) for line in (directory / filename).read_text(encoding="utf-8").splitlines()
    ]


def _document(doc_id, filename, **overrides):
    return {
        "doc_id": doc_id,
        "title": "Synthetic Assembly Reference",
        "publisher": "Synthetic Demonstration Publisher",
        "doc_version": "1",
        "format": Path(filename).suffix[1:],
        "rel_path": filename,
        "language_scope": "bilingual_en_zh",
        "target_locale": "zh-CN",
        "domain_tags": ["assembly"],
        "region_scope": "GLOBAL",
        "normative_level": "reference_material",
        "content_kind": "field_dictionary",
        "redistribution_status": "redistributable_fixture",
        **overrides,
    }


def _manifest(directory, *documents, snapshot_id="TEST-SNAPSHOT"):
    path = directory / "manifest.json"
    path.write_text(
        json.dumps(
            {
                "artifact_kind": "corpus_manifest",
                "contract_version": "1.0.0",
                "snapshot_id": snapshot_id,
                "documents": documents,
            }
        ),
        encoding="utf-8",
    )
    return path


def _matches(db, table, query):
    assert table in {"glossary_fts", "chunks_fts"}
    return db.execute(f"SELECT doc_id FROM {table} WHERE {table} MATCH ?", (query,)).fetchall()


def _assert_record_contract(records, raw_field):
    for record in records:
        assert validate_payload(record["artifact_kind"], record) == []
        assert record["excerpt_hash"] == sha256_text(record[raw_field])


def _web_policy(path: Path) -> Path:
    atomic_write_json(
        path,
        {
            "contract_version": "1.0.0",
            "artifact_kind": "authority_policy",
            "policy_version": "web-test-1",
            "normative_precedence": [
                "official_regulation",
                "domain_glossary",
                "reference_material",
            ],
            "region_fallback_order": {"GLOBAL": ["GLOBAL"]},
            "domain_hierarchy": {},
            "web_domain_tiers": {
                "standards.example.org": "official_regulation",
                "example.org": "domain_glossary",
            },
            "web_default_normative_level": "reference_material",
            "conflict_rules": {
                "preserve_regional_variants": True,
                "forbid_en_only_as_target_translation": True,
                "flag_same_scope_conflict": True,
            },
        },
    )
    return path


def _web_page(path: Path, en_text: str, zh_text: str) -> Path:
    fixture = json.loads(
        (Path(__file__).parent / "fixtures" / "records" / "pages" / "PG-000001.json").read_text(
            encoding="utf-8"
        )
    )
    fixture["domain_tag"] = "general_ui"
    fixture["items"] = [
        {
            **fixture["items"][0],
            "hierarchy_path": "Example > Labels",
            "en_text": en_text,
            "zh_text": zh_text,
            "sibling_labels": [],
        }
    ]
    atomic_write_json(path, fixture)
    return path


def _web_review(path: Path, bundle: dict, *, verdict: str = "建议修改") -> Path:
    candidate = bundle["candidates"][0]
    atomic_write_json(
        path,
        {
            "contract_version": "1.0.0",
            "run_id": "RUN-20261127-0001",
            "policy_version": "web-test-1",
            "corpus_snapshot_hash": bundle["corpus_snapshot_hash"],
            "reviews": [
                {
                    "item_id": bundle["item_id"],
                    "page_id": "PG-000001",
                    "menu_id": "MN-0002",
                    "hierarchy_path": "Example > Labels",
                    "domain_tag": "general_ui",
                    "en_text": bundle["query"]["en_text"],
                    "zh_text": bundle["query"]["zh_text"],
                    "suggested_zh": None if verdict == "保留" else "结算窗口",
                    "verdict": verdict,
                    "business_rationale": "Web evidence supports this terminology.",
                    "evidence_refs": [
                        {
                            key: candidate[key]
                            for key in ("evidence_id", "doc_id", "doc_version", "excerpt_hash")
                        }
                    ],
                    "human_review_status": "pending",
                }
            ],
            "consistency_findings": [],
        },
    )
    return path


def test_search_normalization():
    assert normalize_text("  ＦＸ\n\t交易对⼿⽅  ") == "fx 交易对手方"
    assert cjk_bigrams("A⼿\n 外汇；交易对⼿⽅") == "手 外汇 交易 易对 对手 手方"


def test_add_bilingual_web_evidence_runs_full_verified_pipeline(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path)
    policy = _web_policy(tmp_path / "authority_policy.json")
    assert resolve_web_normative_level("https://standards.example.org/term", policy) == (
        "official_regulation"
    )
    assert resolve_web_normative_level("https://docs.example.org/term", policy) == "domain_glossary"
    assert resolve_web_normative_level("https://unlisted.invalid/term", policy) == (
        "reference_material"
    )

    summary = add_web_evidence(
        manifest,
        "https://docs.example.org/terms/settlement-window",
        "Settlement terminology",
        "Settlement Window,结算窗口,The time allowed for settlement.",
        en_term="Settlement Window",
        zh_term="结算窗口",
        policy_path=policy,
    )
    updated = json.loads(manifest.read_text(encoding="utf-8"))
    assert validate_payload("corpus_manifest", updated) == []
    document = updated["documents"][0]
    assert document["source_url"] == summary["source_url"]
    assert document["fetched_at"]
    assert summary["normative_level"] == "domain_glossary"
    assert (tmp_path / summary["rel_path"]).is_file()

    normalized = tmp_path / "normalized"
    db_path = tmp_path / "index.sqlite"
    ingest_corpus(manifest, normalized)
    build_sqlite_index(normalized, db_path)
    page = _web_page(tmp_path / "records" / "pages" / "PG-000001.json", "Settlement Window", "旧译")
    bundle = retrieve_for_page(
        db_path,
        page,
        target_region="GLOBAL",
        policy_path=policy,
    )[0]
    assert bundle["candidates"][0]["doc_id"] == summary["doc_id"]

    packets_path = tmp_path / "records" / "packets.json"
    prepare_review_packets(
        db_path,
        tmp_path / "records",
        packets_path,
        target_region="GLOBAL",
        policy_path=policy,
    )
    review_path = _web_review(tmp_path / "review.json", bundle)
    result = validate_reviews_against_index(
        review_path,
        db_path,
        records_dir=tmp_path / "records",
        packets_path=packets_path,
    )
    assert result["valid"] is True
    assert result["checked_citations"] == 1


def test_add_english_web_evidence_cannot_authorize_change(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path)
    policy = _web_policy(tmp_path / "authority_policy.json")
    summary = add_web_evidence(
        manifest,
        "https://unlisted.invalid/guide",
        "Settlement guide <draft>",
        "Settlement Window describes a period used by the interface.",
        en_term="Settlement Window",
        policy_path=policy,
    )
    assert summary["format"] == "html"
    assert summary["language_scope"] == "en_only"
    html = (tmp_path / summary["rel_path"]).read_text(encoding="utf-8")
    assert "&lt;draft&gt;" in html

    normalized = tmp_path / "normalized"
    db_path = tmp_path / "index.sqlite"
    ingest_corpus(manifest, normalized)
    build_sqlite_index(normalized, db_path)
    page = _web_page(tmp_path / "records" / "pages" / "PG-000001.json", "Settlement Window", "旧译")
    bundle = retrieve_for_page(
        db_path,
        page,
        target_region="GLOBAL",
        policy_path=policy,
    )[0]
    assert bundle["candidates"][0]["support_type"] == "concept_definition_only"
    result = validate_reviews_against_index(_web_review(tmp_path / "review.json", bundle), db_path)
    assert result["valid"] is False
    assert any("EN-only" in error for error in result["errors"])


def test_cli_add_web(tmp_path: Path, capsys) -> None:
    manifest = _manifest(tmp_path)
    result = main(
        [
            "corpus",
            "add-web",
            "--manifest",
            str(manifest),
            "--url",
            "https://docs.example.org/terms/widget",
            "--title",
            "Widget terminology",
            "--excerpt",
            "Widget,部件,A synthetic bilingual term.",
            "--en-term",
            "Widget",
            "--zh-term",
            "部件",
            "--domain",
            "general_ui,assembly",
        ]
    )
    assert result == EXIT_CODES["success"]
    output = json.loads(capsys.readouterr().out)
    assert output["doc_id"] == "DOC-WEB-000001"
    assert output["format"] == "csv"
    assert json.loads(manifest.read_text(encoding="utf-8"))["documents"][0]["domain_tags"] == [
        "general_ui",
        "assembly",
    ]


def test_fixture_ingest_and_fts_index(tmp_path):
    normalized = tmp_path / "normalized"
    summary = ingest_corpus(FIXTURES / "manifest.json", normalized)
    assert summary["errors"] == summary["warnings"] == []
    entries = _records(normalized, "glossary_entries.jsonl")
    chunks = _records(normalized, "document_chunks.jsonl")
    unverified = _records(normalized, "unverified_pairings.jsonl")
    _assert_record_contract(entries + unverified, "excerpt")
    _assert_record_contract(chunks, "text_verbatim")
    assert {rec["doc_id"] for rec in entries + chunks} == {
        "DOC-CN-FX-2025",
        "DOC-HK-GLOSSARY-2025",
        "DOC-EN-RISK-ONLY",
        "DOC-PDF-GLOSSARY",
        "DOC-XLSX-FIELDS",
    }

    radical_entry = next(e for e in entries if e["zh_term"] == "交易对⼿⽅")
    assert radical_entry["zh_normalized"] == "交易对手方"
    assert "交易对⼿⽅" in radical_entry["excerpt"]
    assert radical_entry["locator"]["physical_page"] == 1
    assert radical_entry["locator"]["printed_page"] == "1"
    assert len(radical_entry["locator"]["bbox"]) == 4
    assert any(c["doc_id"] == "DOC-PDF-GLOSSARY" for c in chunks)

    en_only = [rec for rec in entries + chunks if rec["doc_id"] == "DOC-EN-RISK-ONLY"]
    assert en_only
    assert all(rec["support_type"] == "concept_definition_only" for rec in en_only)
    assert all(rec.get("zh_term") is None for rec in en_only)
    assert all(rec["pairing_verified"] for rec in entries)
    assert {e["zh_term"] for e in unverified if e["en_term"] == "Margin"} == {"点差", "客户点差"}
    assert all(not rec["pairing_verified"] for rec in unverified)
    margin = next(c for c in chunks if c["locator"].get("anchor") == "clause-1-5")
    assert "“点差”或“客户点差”" in margin["text_verbatim"]
    assert margin["parent_clause"] == "第 1.5 条"

    bic = next(e for e in entries if e["en_term"] == "BIC")
    assert bic["locator"]["sheet_name"] == "FieldDictionary"
    assert bic["locator"]["cell_range"] == "A4:F4"
    assert bic["locator"]["row_index"] == 4
    assert bic["locator"]["field_code"] == "95P::BIC"

    db_path = tmp_path / "index.sqlite"
    build_sqlite_index(normalized, db_path)
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM documents").fetchone() == (5,)
        assert db.execute("SELECT COUNT(*) FROM glossary_entries").fetchone() == (len(entries),)
        for term in ("FX", "IRS", "BIC"):
            assert _matches(db, "glossary_fts", f"en_normalized:{term}")
        for term in ("FX", "IRS"):
            assert _matches(db, "chunks_fts", f"text_normalized:{term}")
        for tokens in ("起息 息日", "点差", "保证 证金", "外汇"):
            assert _matches(db, "glossary_fts", f'zh_bigrams:"{tokens}"')
            assert _matches(db, "chunks_fts", f'cjk_bigrams:"{tokens}"')
        assert _matches(db, "glossary_fts", "zh_bigrams:手")
        assert not _matches(db, "glossary_fts", "en_normalized:folder zh_bigrams:台账")


def test_empty_manifest_and_atomic_rebuild(tmp_path):
    manifest = _manifest(tmp_path)
    normalized = tmp_path / "normalized"
    first = ingest_corpus(manifest, normalized)
    second = ingest_corpus(_manifest(tmp_path, snapshot_id="OTHER"), normalized)
    assert first["corpus_snapshot_hash"] == second["corpus_snapshot_hash"]
    assert first["errors"] == second["errors"] == []
    resolved = json.loads((normalized / "manifest.resolved.json").read_text(encoding="utf-8"))
    assert resolved["documents"] == []
    assert resolved["corpus_snapshot_hash"] == first["corpus_snapshot_hash"]
    for name in ("glossary_entries", "document_chunks", "unverified_pairings"):
        assert (normalized / f"{name}.jsonl").read_bytes() == b""

    db_path = tmp_path / "db" / "index.sqlite"
    build_sqlite_index(normalized, db_path)
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        metadata = dict(db.execute("SELECT key, value FROM metadata"))
        assert metadata == {
            key: resolved[key]
            for key in ("contract_version", "snapshot_id", "corpus_snapshot_hash", "parser_version")
        }
        assert {
            name
            for _, name, kind, *_ in db.execute("PRAGMA table_list")
            if kind in {"table", "virtual"} and not name.startswith("sqlite_")
        } == {
            "metadata",
            "documents",
            "glossary_entries",
            "document_chunks",
            "chunks_fts",
            "glossary_fts",
        }
        for table in (
            "documents",
            "glossary_entries",
            "document_chunks",
            "chunks_fts",
            "glossary_fts",
        ):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)

    before = db_path.read_bytes()
    (normalized / "glossary_entries.jsonl").write_text("{broken json", encoding="utf-8")
    with pytest.raises(ValueError):
        build_sqlite_index(normalized, db_path)
    assert db_path.read_bytes() == before
    assert list(db_path.parent.iterdir()) == [db_path]


def test_industry_neutral_csv_and_html(tmp_path):
    (tmp_path / "parts.csv").write_text(
        "Part,Source,Target,Other Names,Domain,Definition,\n"
        'P-4," Jig  ","夹具",Fixture|Assembly Jig,assembly,Positions a workpiece.,\n',
        encoding="utf-8-sig",
    )
    (tmp_path / "procedure.html").write_text(
        "<nav>ignorednavigation</nav><script>ignoredscript</script>"
        "<style>.ignoredstyle {color: red}</style>"
        '<h1>Assembly</h1><section id="stations"><h2>Stations</h2>'
        '<p id="step">Use the <em>jig</em> to position the workpiece.</p>'
        "<dl><dt>治具</dt><dd>用来夹持工件。</dd></dl></section>",
        encoding="utf-8",
    )
    csv_doc = _document(
        "DOC-PARTS",
        "parts.csv",
        xlsx_columns={
            "field_code": "Part",
            "en_term": "Source",
            "zh_term": "Target",
            "aliases": "Other Names",
        },
    )
    html_doc = _document("DOC-PROCEDURE", "procedure.html", content_kind="reference_guide")
    normalized = tmp_path / "normalized"
    first = ingest_corpus(_manifest(tmp_path, csv_doc, html_doc), normalized)
    second = ingest_corpus(_manifest(tmp_path, html_doc, csv_doc), normalized)
    assert first["corpus_snapshot_hash"] == second["corpus_snapshot_hash"]
    assert first["errors"] == second["errors"] == []
    entries = _records(normalized, "glossary_entries.jsonl")
    chunks = _records(normalized, "document_chunks.jsonl")
    _assert_record_contract(entries, "excerpt")
    _assert_record_contract(chunks, "text_verbatim")
    (entry,) = entries
    assert entry["en_term"] == " Jig  "
    assert entry["en_normalized"] == "jig"
    assert entry["support_type"] == "bilingual_equivalent"
    assert entry["locator"] == {
        "format": "xlsx",
        "sheet_name": "CSV",
        "cell_range": "A2:F2",
        "row_index": 2,
        "field_code": "P-4",
        "file_sha256": first["documents"][0]["file_sha256"],
    }
    step = next(c for c in chunks if c["locator"].get("anchor") == "step")
    assert step["heading_path"] == ["Assembly", "Stations"]
    assert step["text_verbatim"] == "Use the jig to position the workpiece."
    assert any("用来夹持工件" in c["text_verbatim"] for c in chunks)
    assert all("ignored" not in c["text_verbatim"] for c in chunks)

    db_path = tmp_path / "index.sqlite"
    build_sqlite_index(normalized, db_path)
    with closing(sqlite3.connect(db_path)) as db:
        assert _matches(db, "glossary_fts", "zh_bigrams:夹具") == [("DOC-PARTS",)]
        assert _matches(db, "chunks_fts", "cjk_bigrams:工件") == [("DOC-PROCEDURE",)]


def test_manifest_hash_mismatch_preserves_output(tmp_path):
    (tmp_path / "parts.csv").write_text("EnglishTerm,ChineseTerm\nJig,夹具\n", encoding="utf-8")
    normalized = tmp_path / "normalized"
    normalized.mkdir()
    previous = normalized / "manifest.resolved.json"
    previous.write_bytes(b"previous")
    manifest = _manifest(tmp_path, _document("DOC-PARTS", "parts.csv", file_sha256="0" * 64))
    with pytest.raises(ValueError, match="file_sha256.*DOC-PARTS"):
        ingest_corpus(manifest, normalized)
    assert previous.read_bytes() == b"previous"
    assert list(normalized.iterdir()) == [previous]


def test_snapshot_tracks_parser_inputs_and_index_independently(tmp_path, monkeypatch):
    from lingual_audit import corpus

    init_workspace(tmp_path, "RUN-20261201-0010", "Example")
    root = tmp_path / "corpus"
    raw = root / "terms.csv"
    raw.write_text("en_term,zh_term\nOrder,订单\n", encoding="utf-8")
    doc = _document("DOC-TERMS", raw.name, domain_tags=["assembly", "parts"],
                    xlsx_columns={"en_term": "en_term", "zh_term": "zh_term"})
    manifest = _manifest(root, doc)
    normalized = root / "normalized"
    indexed = root / "index.sqlite"
    snapshot = compute_corpus_snapshot_hash(manifest)
    result = ingest_corpus(manifest, normalized)
    assert snapshot == result["corpus_snapshot_hash"] == load_run_state(tmp_path)["corpus_snapshot_hash"]
    build_sqlite_index(normalized, indexed)
    assert resume_workspace(tmp_path)["safe_to_continue"]
    doc["file_sha256"] = result["documents"][0]["file_sha256"]
    doc["domain_tags"].reverse()
    doc["xlsx_columns"] = dict(reversed(doc["xlsx_columns"].items()))
    for field, value in (
        ("doc_id", "DOC-NEW"), ("doc_version", "2"), ("region_scope", "HK"),
        ("target_locale", "zh-HK"), ("language_scope", "zh_only"), ("domain_tags", ["parts"]),
        ("normative_level", "industry_standard"), ("content_kind", "reference_guide"),
        ("canonical_group", "group"), ("xlsx_columns", {"zh_term": "中文"}),
    ):
        assert compute_corpus_snapshot_hash(_manifest(root, {**doc, field: value})) != snapshot
    _manifest(root, doc)
    assert compute_corpus_snapshot_hash(manifest) == snapshot
    with monkeypatch.context() as patch:
        patch.setattr(corpus, "PARSER_VERSION", "changed")
        assert compute_corpus_snapshot_hash(manifest) != snapshot
    raw.write_text("en_term,zh_term\nOrder,定单\n", encoding="utf-8")
    assert not resume_workspace(tmp_path)["safe_to_continue"]
    raw.unlink()
    assert compute_corpus_snapshot_hash(manifest) == snapshot
    with closing(sqlite3.connect(indexed)) as db, db:
        db.execute("UPDATE metadata SET value = 'stale' WHERE key = 'corpus_snapshot_hash'")
    report = resume_workspace(tmp_path)
    assert not report["safe_to_continue"] and "index" in report["drift_warnings"][0]


@pytest.mark.parametrize("extension", ["csv", "xlsx", "html"])
def test_chinese_only_tables_are_searchable_definition_chunks(tmp_path, extension):
    from openpyxl import Workbook

    path = tmp_path / f"terms.{extension}"
    rows = [["中文术语", "字段编码", "释义"], ["工单", "WO", "生产作业单"]]
    if extension == "csv":
        path.write_text("\n".join(",".join(row) for row in rows), encoding="utf-8")
    elif extension == "xlsx":
        book = Workbook()
        for row in rows:
            book.active.append(row)
        book.save(path)
        book.close()
    else:
        table = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in rows)
        path.write_text(f"<table>{table}</table>", encoding="utf-8")
    normalized = tmp_path / "norm"
    doc = _document("DOC-TERMS", path.name, language_scope="zh_only")
    result = ingest_corpus(_manifest(tmp_path, doc), normalized)
    assert (result["document_chunks"], result["glossary_entries"]) == (1, 0)
    chunk, = _records(normalized, "document_chunks.jsonl")
    assert chunk["language"] == "zh" and all(part in chunk["text_verbatim"] for part in rows[1])
    index = tmp_path / "index.sqlite"
    build_sqlite_index(normalized, index)
    item = {"item_id": "UI-000001", "hierarchy_path": "Example", "zh_text": "工单"}
    bundle = retrieve_for_item(index, item, "assembly", direction="zh_to_en")
    assert bundle["conflict_flags"]["no_authoritative_hit"]
    candidate, = bundle["candidates"]
    assert (candidate["applicability"], candidate["support_type"]) == (
        "zh_definition_only", "concept_definition_only",
    )


def test_l1_precedes_higher_normative_level_web_evidence(tmp_path):
    entries = [
        ("DOC-LOCAL", "local.csv", "工单", {}),
        ("DOC-URL", "cache.csv", "作业单", {"source_url": "https://example.org/terms"}),
        ("DOC-CACHE", "web_cache/terms.csv", "任务单", {}),
    ]
    docs = []
    for doc_id, name, term, attrs in entries:
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"en_term,zh_term\nWork Order,{term}\n", encoding="utf-8")
        doc = _document(doc_id, name, **attrs)
        if doc_id != "DOC-LOCAL":
            doc["normative_level"] = "official_regulation"
        docs.append(doc)
    normalized = tmp_path / "norm"
    ingest_corpus(_manifest(tmp_path, *docs), normalized)
    db_path = tmp_path / "index.sqlite"
    build_sqlite_index(normalized, db_path)
    with closing(sqlite3.connect(db_path)) as db:
        assert dict(db.execute("SELECT doc_id, source_tier FROM documents")) == {
            "DOC-LOCAL": "l1_local", "DOC-URL": "l2_web", "DOC-CACHE": "l2_web",
        }
    item = {"item_id": "UI-000001", "hierarchy_path": "Example", "en_text": "Work Order"}
    bundle = retrieve_for_item(db_path, item, "assembly")
    assert validate_payload("evidence", bundle) == []
    assert len(bundle["candidates"]) == 3
    assert bundle["candidates"][0]["doc_id"] == "DOC-LOCAL"


def test_pdf_chinese_only_table_keeps_row_locators():
    from lingual_audit.corpus.parsers import ParsedDocument, _parse_pdf_page

    doc = _document("DOC-TERMS", "terms.pdf", language_scope="zh_only", file_sha256="1" * 64)
    result = ParsedDocument(doc, "1.1.0")
    cells = [["中文术语", "字段编码", "释义"], ["工单", "WO", "生产单"], ["部件", "PT", "装配零件"]]
    rows = [SimpleNamespace(bbox=[0, y, 80, y + 10]) for y in (0, 10, 20)]
    table = SimpleNamespace(extract=lambda: cells, rows=rows, bbox=[0, 0, 80, 30])
    page = SimpleNamespace(page_number=2, find_tables=lambda: [table],
                           filter=lambda predicate: SimpleNamespace(extract_text_lines=lambda **kw: []))
    _parse_pdf_page(page, "Page 2", result, [], None)
    assert not result.entries
    assert [r["text_verbatim"] for r in result.chunks] == ["\t".join(row) for row in cells[1:]]
    for chunk, row in zip(result.chunks, rows[1:], strict=True):
        assert chunk["language"] == "zh" and chunk["locator"]["bbox"] == row.bbox
        assert validate_payload("document_chunk", chunk) == []


def _write_pdf(path, content):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    path.write_bytes(pdf)


def test_pdf_prose_and_blank_pdf_warning(tmp_path):
    _write_pdf(tmp_path / "blank.pdf", b"")
    _write_pdf(
        tmp_path / "guide.pdf",
        b"BT /F1 20 Tf 72 730 Td (Assembly Standard) Tj "
        b"/F1 11 Tf 0 -30 Td (Article 1.1: Secure the jig) Tj "
        b"0 -13 Td (before positioning the workpiece.) Tj "
        b"0 -25 Td (Article 1.2: Inspect the assembly.) Tj ET",
    )
    normalized = tmp_path / "normalized"
    manifest = _manifest(
        tmp_path,
        _document("DOC-BLANK", "blank.pdf"),
        _document(
            "DOC-GUIDE", "guide.pdf", content_kind="regulatory_standard", language_scope="en_only"
        ),
    )
    summary = ingest_corpus(manifest, normalized)
    assert summary["errors"] == []
    assert [(warning["doc_id"], warning["code"]) for warning in summary["warnings"]] == [
        ("DOC-BLANK", "pdf_no_extractable_text")
    ]
    chunks = _records(normalized, "document_chunks.jsonl")
    _assert_record_contract(chunks, "text_verbatim")
    assert {c["doc_id"] for c in chunks} == {"DOC-GUIDE"}
    clauses = {c["parent_clause"]: c for c in chunks}
    assert clauses["Article 1.1"]["text_verbatim"] == (
        "Article 1.1: Secure the jig\nbefore positioning the workpiece."
    )
    assert clauses["Article 1.1"]["heading_path"] == ["Assembly Standard"]
    assert clauses["Article 1.2"]["locator"]["clause"] == "Article 1.2"
    assert clauses["Article 1.2"]["locator"]["printed_page"] is None
