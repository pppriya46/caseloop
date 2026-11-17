"""Deterministic checks: plain Python, no model. Run when an attempt starts.

They decide every required_field and required_document item, and the
model_check items whose outcome is already known without reading anything:

| model_check situation                              | result              |
|----------------------------------------------------|---------------------|
| the form field it compares is empty                | not_applicable      |
| no document of the compared types in the snapshot  | not_applicable      |
| a compared document is unreadable (no_text/failed) | not_checked         |
| otherwise                                          | (the agent decides) |

"not_applicable" means there was nothing to check: it never resolves an issue
and never sends the case to a human. The empty field or missing document is
already its own issue (required_field / required_document item).
"not_checked" for an unreadable document keeps earlier issues open and sends
the case to a human (DESIGN.md, "Resolution" and "When a case needs a human").
"""

from __future__ import annotations

from dataclasses import dataclass, field

from caseloop.core.schemas import CheckResult, StagedCheck, StagedFinding
from caseloop.domain.checklist import ChecklistDef, ItemKind
from caseloop.domain.review.snapshot import SnapshotDocument


@dataclass
class RuleOutput:
    checks: dict[str, StagedCheck] = field(default_factory=dict)
    findings: list[StagedFinding] = field(default_factory=list)
    agent_items: list[str] = field(default_factory=list)  # model_check items left to the agent


def _names(docs: list[SnapshotDocument]) -> str:
    return ", ".join(d.filename for d in docs)


def run_rules(
    checklist: ChecklistDef, application_fields: dict, documents: list[SnapshotDocument]
) -> RuleOutput:
    out = RuleOutput()
    labels = {f.id: f.label for f in checklist.fields}

    def check(item_id: str, result: CheckResult, note: str | None = None) -> None:
        out.checks[item_id] = StagedCheck(checklist_item=item_id, result=result, note=note)

    for item in checklist.items:
        if item.kind == ItemKind.REQUIRED_FIELD:
            value = application_fields.get(item.field)
            if value is None or not str(value).strip():
                check(item.id, CheckResult.ISSUE)
                out.findings.append(StagedFinding(
                    checklist_item=item.id, issue_type=item.issue_type, field=item.field,
                    summary=f"The application form has no {labels[item.field].lower()}.",
                ))
            else:
                check(item.id, CheckResult.CLEAR)

        elif item.kind == ItemKind.REQUIRED_DOCUMENT:
            present = [d for d in documents if d.doc_type in item.accepted_doc_types]
            if not present:
                check(item.id, CheckResult.ISSUE)
                out.findings.append(StagedFinding(
                    checklist_item=item.id, issue_type=item.issue_type, field=item.field,
                    summary=f"Missing document: {item.description.rstrip('.').lower()} "
                            f"(accepted: {', '.join(item.accepted_doc_types)}).",
                ))
            elif not any(d.readable for d in present):
                check(item.id, CheckResult.NOT_CHECKED,
                      f"Attached but unreadable: {_names(present)}")
            else:
                check(item.id, CheckResult.CLEAR)

        else:  # MODEL_CHECK
            compared = [d for d in documents if d.doc_type in item.compare_doc_types]
            unreadable = [d for d in compared if not d.readable]
            value = application_fields.get(item.field)
            if value is None or not str(value).strip():
                check(item.id, CheckResult.NOT_APPLICABLE,
                      f"The form has no {labels[item.field].lower()} to compare.")
            elif not compared:
                check(item.id, CheckResult.NOT_APPLICABLE,
                      "No document of the compared types to check against.")
            elif unreadable:
                check(item.id, CheckResult.NOT_CHECKED, f"Unreadable: {_names(unreadable)}")
            else:
                out.agent_items.append(item.id)
    return out
