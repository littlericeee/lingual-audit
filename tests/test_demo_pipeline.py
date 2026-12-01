from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from openpyxl import load_workbook

from lingual_audit.contracts import find_repo_root

REPO_ROOT = find_repo_root()
FIXTURES = REPO_ROOT / "tests" / "fixtures"


def run(*args: str, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True)


@pytest.mark.parametrize("direction", ["en_to_zh", "zh_to_en"])
def test_offline_synthetic_demo_pipeline(tmp_path: Path, direction: str) -> None:
    cli = str(Path(sys.executable).with_name("lingual-audit"))
    options = ["--direction", "zh-to-en"] if direction == "zh_to_en" else []

    normalized = tmp_path / "normalized"
    index = tmp_path / "index.sqlite"
    packets = tmp_path / "packets.json"
    review = tmp_path / "review.json"
    workbook = tmp_path / "audit.xlsx"
    manifest = tmp_path / "delivery-manifest.json"

    run(
        cli,
        "corpus",
        "ingest",
        "--manifest",
        str(FIXTURES / "corpus/manifest.json"),
        "--output-dir",
        str(normalized),
    )
    run(cli, "corpus", "index", "--normalized-dir", str(normalized), "--db-path", str(index))
    run(
        cli,
        "review",
        "prepare",
        "--db-path",
        str(index),
        "--records-dir",
        str(FIXTURES / "records"),
        "--output",
        str(packets),
        "--policy",
        str(FIXTURES / "corpus/authority_policy.json"),
        *options,
    )
    prepared = json.loads(packets.read_text(encoding="utf-8"))
    assert prepared["audit_direction"] == direction
    locale = "en-US" if direction == "zh_to_en" else "zh-CN"
    assert all(p["evidence_bundle"]["query"]["target_locale"] == locale for p in prepared["items"])
    if options:
        retrieved = run(cli, "retrieve", "--db-path", str(index), "--page-file",
                        str(FIXTURES / "records/pages/PG-000001.json"), *options)
        bundles = json.loads(retrieved.stdout)["bundles"]
        assert all(b["audit_direction"] == direction and b["query"]["target_locale"] == locale
                   for b in bundles)
    run(sys.executable, str(REPO_ROOT / "examples/build_demo_review.py"), str(packets), str(review))
    assert json.loads(review.read_text(encoding="utf-8"))["contract_version"] == "1.1.0"
    rows = json.loads(review.read_text(encoding="utf-8"))["reviews"]
    field = "suggested_en" if options else "suggested_zh"
    for row in rows:
        if row["verdict"] == "保留":
            assert row[field] is None
        else:
            assert row[field].strip()

    inferred = {row["en_text"]: row for row in rows if "【推测】" in row["business_rationale"]}
    if direction == "en_to_zh":
        assert inferred["Settlement Instruction"][field] == "清算指令"
        assert inferred["=SpotRate + Margin"][field] == "=即期汇率 + 客户点差"
        assert inferred["External Rate Feed"][field] == "外部汇率行情源"
        assert inferred["Synthetic Credit Overlay"][field] == "合成信用保护叠加层"
    run(
        cli,
        "review",
        "validate",
        "--review-file",
        str(review),
        "--db-path",
        str(index),
        "--records-dir",
        str(FIXTURES / "records"),
        "--packets",
        str(packets),
    )
    run(cli, "review", "consistency", "--review-file", str(review))
    run(
        cli,
        "export",
        "--menu-map",
        str(FIXTURES / "records/menu-map.json"),
        "--review-file",
        str(review),
        "--output-xlsx",
        str(workbook),
        "--manifest-output",
        str(manifest),
        "--with-summary",
    )
    verified = run(
        cli,
        "verify",
        "--workbook",
        str(workbook),
        "--manifest",
        str(manifest),
        "--review-file",
        str(review),
    )

    assert workbook.is_file()
    assert json.loads(verified.stdout)["verified"] is True
    delivery = json.loads(manifest.read_text(encoding="utf-8"))
    assert delivery["audit_direction"] == direction
    if options:
        book = load_workbook(workbook, read_only=True)
        try:
            sheet = book[delivery["sheets"][0]["sheet_name"]]
            assert tuple(next(sheet.values)) == (
                "页面层级", "系统中文", "系统英文", "AI 建议英文", "比对结论", "修改理由与业务依据",
            )
            assert book["_Consistency"]["C1"].value == "英文术语"
        finally:
            book.close()
    workflow = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert isinstance(yaml.safe_load(workflow.read_text(encoding="utf-8")), dict)
