"""Build a deterministic synthetic review from prepared evidence packets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from lingual_audit.contracts import (
    CONTRACT_VERSION,
    ContractValidationError,
    normalize_audit_direction,
    validate_payload,
)
from lingual_audit.evaluate import predict_from_bundle
from lingual_audit.state import atomic_write_json

RATIONALES = {
    "建议修改": "现有{language}与权威证据中的业务术语不一致，建议按证据统一表述。",
    "缺译": "界面当前缺少可用{language}译文，应补充对应业务术语。",
    "单语限制": "该内容来自单语内嵌区域，当前无法确认可靠的中英文对应关系。",
    "待核对": "现有证据不足以支持确定译法，需要业务人员进一步核对。",
    "来源冲突": "同一适用范围内的权威来源存在不同译法，暂取排名首位的译名，请业务人员确认。",
    "保留": "",
}

# Provisional translations by demo domain and label, used only without bilingual support.
DEMO_INFERRED_ZH = {
    ("fx", "Counterparty"): "交易对手方",
    ("fx", "Value Date"): "起息日",
    ("fx", "Margin"): "客户点差",
    ("fx", "Settlement Instruction"): "清算指令",
    ("fx", "=SpotRate + Margin"): "=即期汇率 + 客户点差",
    ("fx", "External Rate Feed"): "外部汇率行情源",
    ("risk_management", "Margin"): "保证金",
    ("risk_management", "Netting"): "净额结算",
    ("risk_management", "Counterparty"): "交易对手方",
    ("risk_management", "Synthetic Credit Overlay"): "合成信用保护叠加层",
}

# Use the observed Chinese label, or the inventory's Chinese context when it is unavailable.
DEMO_INFERRED_EN = {
    ("fx", "反对党"): "Opposition Party",
    ("fx", "起息日"): "Value Date",
    ("fx", "保证金"): "Margin",
    ("fx", "清算指令"): "Settlement Instruction",
    ("fx", "=即期汇率 + 保证金"): "=Spot Rate + Margin",
    ("fx", "行情源标题"): "Rate Feed",
    ("risk_management", "保证金"): "Margin",
    ("risk_management", "净额计算"): "Netting",
    ("risk_management", "交易对手方"): "Counterparty",
    ("risk_management", "综合信用覆盖"): "Composite Credit Coverage",
}


def build_review(packets: dict[str, Any]) -> dict[str, Any]:
    direction = normalize_audit_direction(packets.get("audit_direction"))
    source, target = direction.split("_to_")
    inferred = DEMO_INFERRED_EN if target == "en" else DEMO_INFERRED_ZH
    suggestion_field = f"suggested_{target}"
    reviews = []
    for packet in packets["items"]:
        item = packet["ui_item"]
        prediction = predict_from_bundle(item, packet["evidence_bundle"])
        verdict = prediction["verdict"]
        source_status = item.get(f"{source}_status")
        target_status = item.get(f"{target}_status")
        if target_status == "single_language_embedded":
            verdict = "单语限制"
        elif target_status == "missing_or_raw_key":
            verdict = "缺译"
        elif source == "zh" and source_status != "observed":
            verdict = "单语限制" if source_status == "single_language_embedded" else "待核对"

        suggested = None if verdict == "保留" else prediction[suggestion_field]
        rationale = RATIONALES[verdict].format(language="英文" if target == "en" else "中文")
        if verdict != "保留" and not suggested:
            source_label = item.get(f"{source}_text")
            if source == "zh" and source_status != "observed":
                source_label = item["hierarchy_path"].rsplit(">", 1)[-1].strip()
            label = (packet["domain_tag"], source_label)
            suggested = inferred.get(label)
            if not suggested:
                raise ValueError(f"{item['item_id']}: missing demo translation for {label!r}")
            source_language = "中文" if source == "zh" else "英文"
            rationale += f"【推测】建议译文依据{source_language}和界面上下文拟定。"
        reviews.append(
            {
                "item_id": item["item_id"],
                "menu_id": packet["menu_id"],
                "page_id": packet["page_id"],
                "hierarchy_path": item["hierarchy_path"],
                "domain_tag": packet["domain_tag"],
                "concept_id": item.get("concept_id"),
                "en_text": item.get("en_text"),
                "zh_text": item.get("zh_text"),
                suggestion_field: suggested,
                "verdict": verdict,
                "business_rationale": rationale,
                "evidence_refs": prediction["evidence_refs"],
                "human_review_status": "pending",
            }
        )

    review = {
        "contract_version": CONTRACT_VERSION,
        **({"audit_direction": direction} if direction == "zh_to_en" else {}),
        "run_id": "RUN-20260101-0001-demo",
        "corpus_snapshot_hash": packets["corpus_snapshot_hash"],
        "policy_version": packets["policy_version"],
        "reviews": reviews,
        "consistency_findings": [],
    }
    if errors := validate_payload("review", review):
        raise ContractValidationError(errors)
    return review


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packets_json", type=Path)
    parser.add_argument("output_review_json", type=Path)
    args = parser.parse_args()

    packets = json.loads(args.packets_json.read_text(encoding="utf-8"))
    atomic_write_json(args.output_review_json, build_review(packets))


if __name__ == "__main__":
    main()
