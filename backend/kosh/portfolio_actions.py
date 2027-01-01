"""Reviewable analytical next steps derived from the same dated portfolio/goal snapshot."""

import hashlib
from contextlib import closing
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter

from kosh.common import DomainError, decimal, format_inr, now
from kosh.companion_service import CompanionService
from kosh.contracts import Contract
from kosh.storage import encode


class RecommendedAction(Contract):
    id: str
    title: str
    category: Literal["data", "analysis", "scenario", "research", "strategy"]
    observation: str
    why: str
    limitation: str
    next_step: str
    source_date: str
    calculation_date: str
    source_refs: list[str]
    context: dict[str, str]
    status: Literal["open", "reviewed", "dismissed", "snoozed"] = "open"
    snoozed_until: str | None = None


class ActionList(Contract):
    actions: list[RecommendedAction]
    stale_reviews: int
    insights_enabled: bool
    evidence_version: str


class ActionReview(Contract):
    status: Literal["reviewed", "dismissed", "snoozed", "open"]


class InsightPreference(Contract):
    enabled: bool


def action_snapshot(service: CompanionService) -> ActionList:
    state = service.state()
    goal = state["active_goal"]
    basis = {
        "portfolio": state["portfolio"],
        "goal": goal,
        "profile": state["profiles"][0]["id"] if state["profiles"] else None,
    }
    version = hashlib.sha256(encode(basis).encode()).hexdigest()
    context = {"goal_id": goal["id"]} if goal else {}
    actions: list[RecommendedAction] = []

    def add(
        kind: str,
        category: Any,
        title: str,
        observation: str,
        why: str,
        limitation: str,
        step: str,
        selected: dict[str, str],
        evidence: object,
    ) -> None:
        identity = encode([state["setup"]["book_id"], kind, evidence])
        actions.append(
            RecommendedAction(
                id=hashlib.sha256(identity.encode()).hexdigest(),
                title=title,
                category=category,
                observation=observation,
                why=why,
                limitation=limitation,
                next_step=step,
                source_date=min(
                    (a["as_of"] for a in state["allocation"] if a["as_of"]), default=state["as_of"]
                ),
                calculation_date=state["as_of"],
                source_refs=[s["source_id"] for s in state["sources"] if s["status"] == "approved"][
                    :4
                ],
                context={**context, **selected},
            )
        )

    gaps = [
        h
        for h in state["portfolio"]["holdings"]
        if h["market_value"]["status"] != "supported" or h["basis"]["value"] is None
    ]
    if gaps:
        missing = (
            (sum(h["market_value"]["status"] != "supported" for h in gaps), "an old or no price"),
            (sum(h["basis"]["value"] is None for h in gaps), "no purchase cost"),
        )
        add(
            "coverage",
            "data",
            "Some holdings are missing details",
            " ".join(
                f"{count} {'holding has' if count == 1 else 'holdings have'} {what}."
                for count, what in missing
                if count
            ),
            "Gains need a purchase cost, and a goal needs a recent price for what it counts.",
            "A missing value stays unknown. Kosh never counts it as zero or estimates it.",
            "Add a newer statement in Sources if you have one.",
            {"instrument": gaps[0]["instrument"]},
            [
                {
                    "instrument": h["instrument"],
                    "observed_at": h.get("observed_at"),
                    "mark": h["mark"],
                    "value": h["market_value"]["value"],
                    "status": h["market_value"]["status"],
                    "sources": h["market_value"]["sources"],
                    "basis": {key: h["basis"][key] for key in ("value", "status", "sources")},
                }
                for h in sorted(gaps, key=lambda h: h["instrument"])
            ],
        )
    allocation = [
        a
        for a in state["allocation"]
        if a["instrument"] != "Cash"
        and a["share_pct"] is not None
        and decimal(a["share_pct"]) >= 60
    ]
    if allocation:
        a = allocation[0]
        add(
            "concentration",
            "analysis",
            "One holding is most of your portfolio",
            f"{a['name']} is {a['share_pct']}% of everything you have recorded.",
            "Its price decides most of what happens to your total, so check that you meant this.",
            "A large share is not wrong by itself, and Kosh can't see what a fund holds inside.",
            "Try a price change in Explore, or ask how it relates to your goal.",
            {"instrument": a["instrument"], "chart": "allocation"},
            a,
        )
    status = state.get("goal_status") or {}
    if status.get("gap") is not None and decimal(status["gap"]) > 0:
        add(
            "gap",
            "scenario",
            "Your plan ends short of the target",
            f"On the saved plan you would be {format_inr(decimal(status['gap']))} short.",
            "Trying another amount, date or growth rate shows which one closes the gap.",
            "The path is arithmetic on your assumptions. It can't predict returns.",
            "Open Explore and change one number at a time. Nothing is saved until you review it.",
            {"chart": "goal-path"},
            {
                "goal": goal,
                "current": status.get("current"),
                "calculation": status.get("calculation"),
                "gap": status["gap"],
            },
        )
    with closing(service.store.connect()) as db:
        rows = {r["id"]: dict(r) for r in db.execute("SELECT * FROM action_reviews")}
        setting = db.execute("SELECT enabled FROM insight_settings WHERE id=1").fetchone()
    for action in actions:
        r = rows.get(action.id)
        if r:
            action.status = r["status"]
            action.snoozed_until = r["snoozed_until"]
            if action.status == "snoozed" and (action.snoozed_until or "") <= now():
                action.status = "open"
    return ActionList(
        actions=actions,
        stale_reviews=len(set(rows) - {a.id for a in actions}),
        insights_enabled=bool(setting[0]) if setting else True,
        evidence_version=version,
    )


def action_routes(service: CompanionService) -> APIRouter:
    router = APIRouter(prefix="/api/companion/actions")

    @router.get("", response_model=ActionList)
    def inspect() -> ActionList:
        return action_snapshot(service)

    @router.post("/insights")
    def preference(payload: InsightPreference) -> dict[str, bool]:
        with service.store.transaction() as db:
            db.execute("INSERT OR REPLACE INTO insight_settings VALUES(1,?)", (payload.enabled,))
        return {"enabled": payload.enabled}

    @router.post("/{identity}")
    def review(identity: str, payload: ActionReview) -> dict[str, str]:
        if identity not in {a.id for a in action_snapshot(service).actions}:
            raise DomainError("This action is stale or belongs to another book. Refresh first.")
        until = (
            (datetime.now(UTC) + timedelta(days=7)).isoformat()
            if payload.status == "snoozed"
            else None
        )
        with service.store.transaction() as db:
            db.execute(
                "INSERT OR REPLACE INTO action_reviews VALUES(?,?,?,?)",
                (identity, payload.status, until, now()),
            )
        return {"status": payload.status}

    return router
