"""Prepare review inputs and verify citations against their frozen corpus snapshot."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

from lingual_audit.contracts import (
    CONTRACT_VERSION,
    ContractValidationError,
    normalize_audit_direction,
    validate_payload,
)
from lingual_audit.retrieval import (
    load_authority_policy,
    normalize_text,
    read_index,
    resolve_retrieval_options,
    retrieve_for_page,
    snapshot_hash,
    supports_translation,
)
from lingual_audit.sanitize import is_forbidden_secret_path
from lingual_audit.state import atomic_write_json


def _page_paths(records_dir: Path) -> dict[Path, dict[str, Any] | None]:
    root = records_dir.resolve()
    on_disk = sorted((root / "pages").glob("*.json"))
    menu_map_path = root / "menu-map.json"
    paths: dict[Path, dict[str, Any] | None] = {}
    if menu_map_path.exists():
        menu_map = _read_json(menu_map_path)
        if errors := validate_payload("menu_map", menu_map):
            raise ContractValidationError(errors)
        for menu in menu_map["menus"]:
            relative = menu.get("page_record_path")
            if not relative:
                if menu.get("page_id"):
                    raise ValueError(f"{menu['menu_id']}: missing page_record_path")
                continue
            path = root / relative
            if path in paths or not path.is_file():
                raise ValueError(f"Duplicate or missing declared page: {relative}")
            paths[path] = menu
        if orphans := set(on_disk) - paths.keys():
            raise ValueError(f"Orphan page outside menu-map.json: {min(orphans).name}")
    else:
        paths = dict.fromkeys(on_disk)
    for path in paths:
        resolved = path.resolve()
        if (not resolved.is_relative_to(root) or path.suffix != ".json"
                or is_forbidden_secret_path(path) or is_forbidden_secret_path(resolved)):
            raise ValueError(f"Unsafe page record path: {path.name}")
    return paths


def _read_page(path: Path, menu: dict[str, Any] | None) -> dict[str, Any]:
    page = _read_json(path)
    if errors := validate_payload("page_inventory", page):
        raise ContractValidationError(errors)
    if menu and (page["menu_id"] != menu["menu_id"]
                 or (menu.get("page_id") and page["page_id"] != menu["page_id"])):
        raise ValueError(f"{path.name}: page identity differs from menu-map.json")
    return page


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def prepare_review_packets(
    db_path: Path,
    records_dir: Path,
    output_path: Path,
    target_region: str | None = None,
    target_locale: str | None = None,
    policy_path: Path | None = None,
    mode: str = "glossary_fts",
    direction: str | None = None,
    workspace: Path | None = None,
) -> dict[str, Any]:
    """Write all observed items and their controlled evidence atomically."""
    direction, target_region, target_locale, policy_path = resolve_retrieval_options(
        workspace, direction, target_region, target_locale, policy_path
    )
    policy = load_authority_policy(policy_path, target_region)
    with read_index(db_path) as db:
        snapshot = snapshot_hash(db)
    paths = _page_paths(records_dir)
    packets = []
    for path, menu in paths.items():
        page = _read_page(path, menu)
        bundles = retrieve_for_page(
            db_path,
            path,
            target_region,
            target_locale,
            policy_path,
            mode=mode,
            direction=direction,
        )
        for item, bundle in zip(page["items"], bundles, strict=True):
            if bundle["corpus_snapshot_hash"] != snapshot:
                raise ValueError("Corpus snapshot changed while preparing review packets")
            if (
                item["item_id"] != bundle["item_id"]
                or any(
                    item[field] != bundle["query"][field]
                    for field in ("en_text", "zh_text", "hierarchy_path", "control_type")
                )
                or page["domain_tag"] != bundle["query"]["domain_tag"]
            ):
                raise ValueError(f"Page inventory changed while preparing review packets: {path}")
            packets.append(
                {
                    "page_id": page["page_id"],
                    "menu_id": page["menu_id"],
                    "domain_tag": page["domain_tag"],
                    "ui_item": item,
                    "evidence_bundle": bundle,
                }
            )
    atomic_write_json(
        output_path,
        {
            "contract_version": CONTRACT_VERSION,
            "audit_direction": direction,
            "corpus_snapshot_hash": snapshot,
            "policy_version": policy["policy_version"],
            "items": packets,
        },
    )
    return {
        "page_count": len(paths),
        "item_count": len(packets),
        "output_path": str(output_path),
        "corpus_snapshot_hash": snapshot,
        "policy_version": policy["policy_version"],
    }


def lookup_citation(db: sqlite3.Connection, ref: Any) -> sqlite3.Row | None:
    """Resolve a citation by its complete identity, using support from the index."""
    columns = ("evidence_id", "doc_id", "doc_version", "excerpt_hash")
    if not isinstance(ref, dict) or not all(isinstance(ref.get(field), str) for field in columns):
        return None
    identity = tuple(ref[column] for column in columns)
    for table, key in (("glossary_entries", "glossary_id"), ("document_chunks", "chunk_id")):
        row = db.execute(
            f"""
            SELECT e.support_type, d.language_scope FROM {table} AS e
            JOIN documents AS d ON e.doc_id = d.doc_id
            WHERE e.{key} = ? AND e.doc_id = ? AND e.doc_version = ? AND e.excerpt_hash = ?
            """,
            identity,
        ).fetchone()
        if row is not None and ref.get("support_type", row["support_type"]) == row["support_type"]:
            return row
    return None


def _validation_result(
    errors: list[str],
    checked_reviews: int = 0,
    checked_citations: int = 0,
) -> dict[str, Any]:
    return {
        "valid": not errors,
        "error_count": len(errors),
        "errors": errors,
        "checked_reviews": checked_reviews,
        "checked_citations": checked_citations,
    }


def _observations(records_dir: Path, errors: list[str]) -> dict[str, list[dict[str, Any]]]:
    observed = defaultdict(list)
    try:
        paths = _page_paths(records_dir)
    except (OSError, ValueError) as exc:
        errors.append(str(exc))
        return observed
    for path, menu in paths.items():
        try:
            page = _read_page(path, menu)
        except (OSError, ValueError) as exc:
            errors.append(f"Failed to read {path}: {exc}")
            continue
        for item in page["items"]:
            observed[item["item_id"]].append({
                **item, "menu_id": page["menu_id"], "page_id": page["page_id"],
                "domain_tag": page["domain_tag"],
            })
    return observed


def validate_reviews_against_index(
    review_path: Path,
    db_path: Path,
    records_dir: Path | None = None,
    packets_path: Path | None = None,
) -> dict[str, Any]:
    """Verify the review schema, citation identities, and optionally the observed UI text."""
    try:
        review = _read_json(review_path)
    except (OSError, ValueError) as exc:
        return _validation_result([f"Failed to read {review_path}: {exc}"])
    errors = validate_payload("review", review)
    if errors:
        return _validation_result(errors)

    direction = normalize_audit_direction(review.get("audit_direction"))
    source, _ = direction.split("_to_")
    observed = _observations(records_dir, errors) if records_dir is not None else None
    if packets_path is not None and not packets_path.is_file():
        return _validation_result([f"Packets file does not exist: {packets_path}"])
    if packets_path is None and records_dir is not None:
        discovered_packets = records_dir / "packets.json"
        if discovered_packets.is_file():
            packets_path = discovered_packets

    packets = None
    identity_fields = ("evidence_id", "doc_id", "doc_version", "excerpt_hash")
    allowed_citations = {}
    authoritative_citations = {}
    semantic_allowed = set()
    if packets_path is not None:
        try:
            packets = _read_json(packets_path)
            if packets.get("audit_direction", "en_to_zh") != direction:
                errors.append("Prepared packets audit_direction differs from the review")
            if "policy_version" in packets and packets["policy_version"] != review["policy_version"]:
                errors.append("Prepared packets policy_version differs from the review")
            for packet in packets["items"]:
                bundle = packet["evidence_bundle"]
                if bundle.get("audit_direction", "en_to_zh") != direction:
                    errors.append(f"{bundle['item_id']}: evidence bundle audit_direction differs from the review")
                item_id = bundle["item_id"]
                if item_id in allowed_citations or (
                    "ui_item" in packet and packet["ui_item"]["item_id"] != item_id
                ):
                    errors.append(f"{item_id}: duplicate or mismatched packet item")
                if ("corpus_snapshot_hash" in bundle
                        and bundle["corpus_snapshot_hash"] != packets.get("corpus_snapshot_hash")):
                    errors.append(f"{item_id}: evidence bundle corpus_snapshot_hash differs from packets")
                candidates = {
                    tuple(c[field] for field in identity_fields): c for c in bundle["candidates"]
                }
                allowed_citations[item_id] = candidates.keys()
                authoritative_citations[item_id] = {
                    key for key, c in candidates.items() if supports_translation(c, direction)
                }
                if (bundle["conflict_flags"].get("no_authoritative_hit") is True
                        and not authoritative_citations[item_id]):
                    semantic_allowed.add(item_id)
        except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
            return _validation_result([f"Failed to read packets file {packets_path}: {exc}"])

    checked_citations = 0
    with read_index(db_path) as db:
        index_snapshot = snapshot_hash(db)
        if review["corpus_snapshot_hash"] != index_snapshot:
            errors.append("corpus_snapshot_hash does not match the index")
        if packets is not None and packets.get("corpus_snapshot_hash") != index_snapshot:
            errors.append("packets corpus_snapshot_hash does not match the index")
        for item in review["reviews"]:
            item_id = item["item_id"]
            bilingual_refs = set()
            if packets is not None and item_id not in allowed_citations:
                errors.append(f"{item_id}: item_id is missing from prepared packets")
            for ref in item["evidence_refs"]:
                checked_citations += 1
                identity = tuple(ref[field] for field in identity_fields)
                if packets is not None and identity not in allowed_citations.get(
                    item_id, set()
                ):
                    errors.append(
                        f"{item_id}: citation {ref['evidence_id']} is not in the item's prepared evidence bundle"
                    )
                citation = lookup_citation(db, ref)
                if citation is None:
                    errors.append(
                        f"{item_id}: citation {ref['evidence_id']} does not match index identity or support_type"
                    )
                elif (citation["support_type"] == "bilingual_equivalent"
                      and citation["language_scope"] == "bilingual_en_zh"):
                    bilingual_refs.add(identity)
                elif item["verdict"] == "建议修改":
                    errors.append(f"{item_id}: {source.upper()}-only or other monolingual/"
                                  "definition-only citations cannot authorize 建议修改")
            if item["verdict"] == "建议修改":
                if item.get("review_basis") == "llm_semantic_judgment":
                    if packets is not None and item_id not in semantic_allowed:
                        errors.append(f"{item_id}: LLM judgment requires no_authoritative_hit")
                elif packets is not None and not bilingual_refs.intersection(
                    authoritative_citations.get(item_id, ())
                ):
                    errors.append(f"{item_id}: 建议修改 requires an in_scope bilingual citation")

            if observed is not None:
                linked = observed.get(item_id, [])
                if len(linked) != 1:
                    reason = "ambiguous" if linked else "missing"
                    errors.append(f"{item_id}: {reason} item_id in page inventories")
                else:
                    fields = ["en_text", "zh_text", "menu_id", "page_id", "hierarchy_path"]
                    if "domain_tag" in item:
                        fields.append("domain_tag")
                    for field in fields:
                        if item[field] != linked[0][field]:
                            errors.append(f"{item_id}: {field} differs from the observed text")
    return _validation_result(errors, len(review["reviews"]), checked_citations)


def _distinct_terms(items: list[tuple[dict[str, Any], str]]) -> list[str]:
    terms: dict[str, str] = {}
    for _, term in items:
        terms.setdefault(normalize_text(term), term)
    return list(terms.values())


def check_cross_menu_consistency(review_path: Path) -> dict[str, Any]:
    """Report terminology drift within a domain and polysemy across explicit domains."""
    review = _read_json(review_path)
    errors = validate_payload("review", review)
    if errors:
        raise ContractValidationError(errors)

    source, target = normalize_audit_direction(review.get("audit_direction")).split("_to_")
    by_concept = defaultdict(list)
    by_source = defaultdict(list)
    for item in review["reviews"]:
        verdict = item["verdict"]
        term = (item[f"suggested_{target}"] if verdict in {"建议修改", "缺译", "来源冲突"}
                else item[f"{target}_text"])
        if verdict in {"单语限制", "待核对"} or not normalize_text(term):
            continue
        source_text = normalize_text(item[f"{source}_text"])
        concept = item.get("concept_id") or source_text
        domain = item.get("domain_tag")
        if concept:
            by_concept[concept, domain].append((item, term))
        if source_text and domain:
            by_source[source_text].append((item, term))

    findings = []
    for (concept, domain), items in sorted(
        by_concept.items(),
        key=lambda entry: (
            entry[0][0],
            entry[0][1] or "",
        ),
    ):
        terms = _distinct_terms(items)
        if len(terms) >= 2:
            findings.append(
                {
                    "concept_key": concept,
                    "domain_tag": domain or "unspecified",
                    f"distinct_{target}_terms": terms,
                    "item_ids": [item["item_id"] for item, _ in items],
                    "severity": "conflict",
                }
            )
    conflict_count = len(findings)

    for source_text, items in sorted(by_source.items()):
        domains = sorted({item["domain_tag"] for item, _ in items})
        terms = _distinct_terms(items)
        if len(domains) >= 2 and len(terms) >= 2:
            findings.append(
                {
                    "concept_key": source_text,
                    "domain_tag": domains[0],
                    f"distinct_{target}_terms": terms,
                    "item_ids": [item["item_id"] for item, _ in items],
                    "severity": "advisory_polysemy",
                    "note": ", ".join(domains),
                }
            )
    return {
        "finding_count": len(findings),
        "conflict_count": conflict_count,
        "advisory_count": len(findings) - conflict_count,
        "findings": findings,
    }
