"""Pure deterministic decision engine.

Evaluates structured RuleFindings in strict priority order (R01..R10, R99) to produce
an auditable decision (AUTO_APPROVED | NEEDS_REVIEW | REJECTED) and a plain-English
explanation grounded in the exact facts observed during the run.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from app.normalize import money_str
from app.pipeline.types import PipelineContext, RuleFinding

# Ordered rule precedence: first matching blocking rule determines the decision.
RULE_PRIORITY = [
    ("R01", "REJECTED"),       # File invalid / unreadable PDF
    ("R02", "REJECTED"),       # Exact duplicate (hash or normalized vendor+number)
    ("R03", "REJECTED"),       # Vendor unapproved or blocked
    ("R04", "NEEDS_REVIEW"),   # Missing critical fields
    ("R05", "NEEDS_REVIEW"),   # Arithmetic reconciliation mismatch
    ("R06", "NEEDS_REVIEW"),   # PO not found / cited PO missing
    ("R07", "NEEDS_REVIEW"),   # Multiple candidate POs (ambiguous)
    ("R08", "NEEDS_REVIEW"),   # Exceeds remaining PO balance beyond tolerance
    ("R09", "NEEDS_REVIEW"),   # Low extraction/OCR confidence or failed grounding
    ("R10", "NEEDS_REVIEW"),   # Near-duplicate (same vendor, date, total)
]


def evaluate_decision(ctx: PipelineContext) -> Tuple[str, str, str, List[Dict]]:
    """Return (decision, headline, explanation, fired_rules)."""
    by_rule: Dict[str, List[RuleFinding]] = {}
    for f in ctx.findings:
        if f.severity == "fail":
            by_rule.setdefault(f.rule_id, []).append(f)

    fired: List[RuleFinding] = []
    decision = "AUTO_APPROVED"

    for rule_id, outcome in RULE_PRIORITY:
        if rule_id in by_rule:
            fired.extend(by_rule[rule_id])
            if decision == "AUTO_APPROVED":
                decision = outcome
            elif decision == "NEEDS_REVIEW" and outcome == "REJECTED":
                decision = outcome

    # Build clear, human-readable headline and explanation
    if decision == "REJECTED":
        primary = fired[0]
        headline = f"Rejected — {primary.code.replace('_', ' ').title()}"
        parts = [f.message for f in fired]
        explanation = " ".join(parts)
    elif decision == "NEEDS_REVIEW":
        primary = fired[0]
        headline = f"Needs Human Review — {primary.code.replace('_', ' ').title()}"
        parts = [f.message for f in fired]
        if ctx.warnings:
            parts.append("Additional notes: " + " ".join(ctx.warnings))
        explanation = " ".join(parts)
    else:
        po = ctx.po_match or {}
        inv = ctx.normalized
        po_num = po.get("po_number", "PO")
        match_type = po.get("match_type", "explicit")
        var_pct = po.get("variance_pct", 0.0)
        tol_pct = po.get("tolerance_pct", 2.0)
        rem_before = po.get("remaining_before")
        util_after = po.get("utilisation_after_pct", 0.0)
        headline = f"Auto-Approved — Matched {po_num}"
        if var_pct > 0:
            amt_clause = (
                f"Invoice total {money_str(inv.total)} is within tolerance of remaining PO balance "
                f"{money_str(rem_before)} (variance +{var_pct:.2f}%, tolerance ≤{tol_pct:.1f}%)."
            )
        elif var_pct < 0:
            amt_clause = (
                f"Invoice total {money_str(inv.total)} fits within remaining PO balance "
                f"{money_str(rem_before)} (PO utilisation now {util_after:.1f}%)."
            )
        else:
            amt_clause = f"Invoice total {money_str(inv.total)} exactly matches remaining PO balance {money_str(rem_before)}."
        base = f"Matched {po_num} ({match_type}). {amt_clause} Vendor approved and no duplicate detected."
        if ctx.warnings:
            base += " Notes: " + " ".join(ctx.warnings)
        explanation = base
        fired = [
            RuleFinding(
                rule_id="R99",
                severity="pass",
                code="ALL_CHECKS_PASSED",
                message=base,
            )
        ]

    return decision, headline, explanation, [f.to_dict() for f in fired]
