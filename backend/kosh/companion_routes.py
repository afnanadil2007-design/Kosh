"""Explicit local product API. Writes are user actions, never model tools."""

import hashlib
import os
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from kosh import companion_contracts as cc
from kosh.common import DomainError, now
from kosh.companion_responses import (
    CompanionState,
    ExperimentRecord,
    GoalPreviewResponse,
    SourceRecord,
)
from kosh.companion_service import CompanionService, uid
from kosh.desk import DeskService
from kosh.experiments import run_experiment
from kosh.memory_erasure import apply_journal_erasure, write_erasure_receipt
from kosh.portfolio_lab import (
    load_price_csv,
    synthetic_dataset,
)
from kosh.portfolio_research import combined_demo_articles, install_combined_demo_articles
from kosh.price_moves import PriceMoveRequest, PriceMoveResult, price_move
from kosh.sources import canonical_csv_template
from kosh.storage import decode, encode
from kosh.strategy_dsl import READY, StrategyDefinition, builtins
from kosh.upstox_daily import normalize_daily


def companion_routes(desk: DeskService) -> APIRouter:
    service = CompanionService(desk)
    router = APIRouter(prefix="/api/companion")

    @router.get("", response_model=CompanionState)
    def state() -> dict[str, Any]:
        return service.state()

    @router.post("/setup", response_model=cc.Setup)
    def setup(payload: cc.SetupUpdate) -> cc.Setup:
        return service.update_setup(payload)

    @router.post("/setup/skip-source", response_model=CompanionState)
    def skip_source(payload: cc.SkipSource) -> dict[str, Any]:
        service.skip_source(payload.expected_revision)
        return service.state()

    @router.post("/sample", response_model=CompanionState)
    def sample(payload: cc.SampleRequest) -> dict[str, Any]:
        cache = os.getenv("KOSH_DEMO_NEWS_CACHE") if payload.persona == "combined" else None
        articles = combined_demo_articles(Path(cache)) if cache else []
        service.sample(
            payload.persona,
            payload.expected_revision,
            example_plan=payload.example_plan,
            open_overview=payload.open_overview,
        )
        if articles:
            install_combined_demo_articles(service, articles)
        return service.state()

    @router.post("/attach", response_model=CompanionState)
    def attach() -> dict[str, Any]:
        with service.store.transaction() as db:
            current = service.setup(db)
            if current.mode != "unselected":
                raise DomainError("A source choice has already been made for this book.")
            if not desk.facts(db):
                raise DomainError("No existing ledger records to attach.")
            current.mode, current.step = "existing", 2
            goals = service.current_goals(db)
            if goals:
                current.complete, current.goal_id = True, goals[0].id
            service.write(db, current)
        return service.state()

    @router.get("/source-template", response_class=PlainTextResponse)
    def source_template() -> str:
        return canonical_csv_template()

    @router.post("/sources", response_model=SourceRecord)
    def stage(payload: cc.SourceImport) -> dict[str, Any]:
        return service.stage(payload)

    @router.post("/sources/{batch_id}/approve", response_model=CompanionState)
    def approve_source(batch_id: str, payload: cc.ApproveSource) -> dict[str, Any]:
        service.approve_source(
            batch_id,
            payload.acknowledge_partial,
            confirm_complete_closes=payload.confirm_complete_closes,
        )
        return service.state()

    @router.post("/sources/{batch_id}/discard", response_model=CompanionState)
    def discard_source(batch_id: str) -> dict[str, Any]:
        service.discard_source(batch_id)
        return service.state()

    @router.get("/goals/draft")
    def goal_draft() -> dict[str, Any]:
        current = service.state()
        with closing(service.store.connect()) as db:
            row = db.execute("SELECT * FROM companion_goal_drafts WHERE id=1").fetchone()
        base = current["active_goal"]["id"] if current["active_goal"] else None
        return {
            "revision": row["revision"] if row else 0,
            "base_goal_id": base,
            "plan": decode(row["payload"]) if row and row["base_goal_id"] == base else None,
        }

    @router.post("/goals/draft")
    def save_goal_draft(payload: cc.GoalDraftSave) -> dict[str, Any]:
        with service.store.transaction() as db:
            setup = service.setup(db)
            if not setup.complete:
                raise DomainError("Use the existing setup draft until onboarding is complete.")
            if setup.goal_id != payload.base_goal_id:
                raise DomainError(
                    "Goal changed since this draft opened. Review current approval first."
                )
            row = db.execute("SELECT revision FROM companion_goal_drafts WHERE id=1").fetchone()
            revision = row[0] if row else 0
            if revision != payload.expected_draft_revision:
                raise DomainError("Another window saved a newer goal draft. Reopen before saving.")
            db.execute(
                "INSERT INTO companion_goal_drafts VALUES(1,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET revision=excluded.revision, "
                "base_goal_id=excluded.base_goal_id,payload=excluded.payload",
                (revision + 1, payload.base_goal_id, encode(payload.plan.model_dump())),
            )
        return {
            "revision": revision + 1,
            "base_goal_id": payload.base_goal_id,
            "plan": payload.plan.model_dump(),
        }

    @router.post("/goals/preview", response_model=GoalPreviewResponse)
    def preview(payload: cc.ScenarioRequest) -> dict[str, Any]:
        return service.scenario(
            payload.plan,
            payload.weights,
            payload.kind,
            compare_saved=payload.compare_saved,
            expected_revision=payload.base_revision,
        )

    @router.post("/prices/preview", response_model=PriceMoveResult)
    def preview_prices(payload: PriceMoveRequest) -> PriceMoveResult:
        """A what-if on recorded balances. It reads the book and stores nothing."""
        current = service.state(assistant=True)
        if current["setup"]["revision"] != payload.base_revision:
            raise DomainError("This book changed. Reload it before exploring a price move.")
        return price_move(current, payload.moves)

    @router.post("/goals/approve", response_model=CompanionState)
    def approve_goal(payload: cc.GoalApproval) -> dict[str, Any]:
        service.approve_goal(payload)
        return service.state()

    @router.post("/finish", response_model=CompanionState)
    def finish(payload: cc.ProfileApproval) -> dict[str, Any]:
        with service.store.transaction() as db:
            current = service.setup(db)
            same_confirmation = (
                current.complete
                and current.goal_id is None
                and current.revision == payload.expected_revision + 1
                and current.profile == payload.profile
            )
            if not same_confirmation:
                service.check(current, payload.expected_revision)
                if current.complete or current.step != 5 or current.profile != payload.profile:
                    raise DomainError("Save and review your profile before opening the portfolio.")
                service.confirm_initial_profile(db, current)
                service.write(db, current)
        return service.state()

    @router.post("/profile", response_model=CompanionState)
    def profile(payload: cc.ProfileApproval) -> dict[str, Any]:
        with service.store.transaction() as db:
            current = service.setup(db)
            service.check(current, payload.expected_revision)
            if not current.complete:
                raise DomainError("Confirm the initial profile with your goal first.")
            db.execute(
                "INSERT INTO profile_versions VALUES(?,?,?,?)",
                (uid(), now(), current.goal_id, encode(payload.profile.model_dump())),
            )
            current.profile = payload.profile
            service.write(db, current)
        return service.state()

    def store_scenario(payload: cc.ScenarioRequest) -> str:
        baseline = service.state()
        result = service.scenario(payload.plan, payload.weights, payload.kind, compare_saved=True)
        identity = uid()
        with service.store.transaction() as db:
            expected = baseline["setup"]["revision"]
            if payload.base_revision is not None and payload.base_revision != expected:
                raise DomainError("The preview context changed. Refresh before asking about it.")
            service.check(service.setup(db), expected)
            if service.portfolio(db) != baseline["portfolio"]:
                raise DomainError(
                    "Sources changed during this preview. Review current values again."
                )
            service.snapshot(
                db,
                identity,
                "scenario",
                {
                    "kind": payload.kind,
                    "name": payload.name,
                    "plan": payload.plan.model_dump(),
                    "weights": payload.weights,
                    "result": result,
                    "status": "proposal_only",
                    "baseline_goal_id": (baseline["active_goal"] or {}).get("id"),
                    "baseline": baseline["goal_status"],
                },
            )
        return identity

    @router.post("/scenarios", response_model=CompanionState)
    def save_scenario(payload: cc.ScenarioRequest) -> dict[str, Any]:
        store_scenario(payload)
        return service.state()

    @router.post("/scenarios/context", response_model=cc.ScenarioReference)
    def scenario_context(payload: cc.ScenarioRequest) -> cc.ScenarioReference:
        return cc.ScenarioReference(id=store_scenario(payload))

    @router.post("/journal", response_model=CompanionState)
    def journal(payload: cc.JournalNote) -> dict[str, Any]:
        current = service.state()
        goal = next((g for g in current["goals"] if g["id"] == payload.goal_id), None)
        if payload.goal_id and not goal:
            raise DomainError("Goal does not belong to this book.")
        if payload.experiment_id and not any(
            r["id"] == payload.experiment_id for r in current["runs"]
        ):
            raise DomainError("Experiment does not belong to this book.")
        identity = f"journal-{payload.request_id}" if payload.request_id else uid()
        values = payload.model_dump(exclude={"include_snapshot", "request_id"})
        with service.store.transaction() as db:
            previous = db.execute(
                "SELECT kind,payload FROM companion_snapshots WHERE id=?", (identity,)
            ).fetchone()
            if previous:
                saved = decode(previous["payload"])
                if (
                    previous["kind"] != "journal"
                    or (saved.get("portfolio_snapshot") is not None) != payload.include_snapshot
                    or any(saved.get(key) != value for key, value in values.items())
                ):
                    raise DomainError("This entry changed. Reopen it before saving.")
            else:
                service.snapshot(
                    db,
                    identity,
                    "journal",
                    {
                        **values,
                        "portfolio_snapshot": current["portfolio"]
                        if payload.include_snapshot
                        else None,
                        "goal_snapshot": goal,
                    },
                )
        return service.state()

    @router.post("/journal/{identity}/edit", response_model=CompanionState)
    def journal_edit(identity: str, payload: cc.JournalEdit) -> dict[str, Any]:
        changes = payload.model_dump(exclude={"expected_revision"})
        with service.store.transaction() as db:
            row = db.execute(
                "SELECT payload FROM companion_snapshots WHERE id=? AND kind='journal'", (identity,)
            ).fetchone()
            if not row:
                raise DomainError("This journal entry is no longer available.")
            saved = decode(row["payload"])
            revision = saved.get("revision", 0)
            if revision != payload.expected_revision:
                if not (
                    revision == payload.expected_revision + 1
                    and all(saved.get(key) == value for key, value in changes.items())
                ):
                    raise DomainError("This entry changed. Reopen it before editing.")
            else:
                saved.update(changes, revision=revision + 1, updated_at=now())
                db.execute(
                    "UPDATE companion_snapshots SET payload=? WHERE id=?", (encode(saved), identity)
                )
        return service.state()

    @router.post("/journal/{identity}/reflection", response_model=cc.JournalReflection)
    def journal_reflection(
        identity: str, payload: cc.JournalReflectionRequest
    ) -> cc.JournalReflection:
        if len(identity) > 100:
            raise DomainError("This journal entry is unavailable.")
        selected = [cc.JournalVersion(id=identity, revision=payload.expected_revision)]
        if payload.related:
            if payload.related.id == identity:
                raise DomainError("Choose a different entry to compare.")
            selected.append(payload.related)
        sources: list[cc.JournalExcerpt] = []
        with closing(service.store.connect()) as db:
            # Both excerpts belong to one read snapshot, including their erasure state.
            db.execute("BEGIN")
            for reference in selected:
                row = db.execute(
                    "SELECT created_at,payload FROM companion_snapshots "
                    "WHERE id=? AND kind='journal'",
                    (reference.id,),
                ).fetchone()
                saved = decode(row["payload"]) if row else {}
                if not row or saved.get("revision", 0) != reference.revision:
                    raise DomainError("This entry changed or was deleted. Reopen the journal.")
                if sources and (row["created_at"], reference.id) > (
                    sources[0].created_at,
                    sources[0].id,
                ):
                    raise DomainError("Select an earlier entry to compare.")
                sources.append(
                    cc.JournalExcerpt(
                        **reference.model_dump(),
                        created_at=row["created_at"],
                        quote=saved["text"][:180],
                    )
                )
        question = (
            "What would you keep or reconsider after reading these entries together?"
            if len(sources) > 1
            else "What evidence would help you revisit this thought?"
        )
        return cc.JournalReflection(sources=sources, question=question)

    @router.post("/journal/{identity}/delete", response_model=CompanionState)
    def journal_delete(identity: str, payload: cc.JournalDelete) -> dict[str, Any]:
        with service.store.transaction() as db:
            row = db.execute(
                "SELECT kind,payload FROM companion_snapshots WHERE id=? AND kind IN "
                "('journal','journal_deleted')",
                (identity,),
            ).fetchone()
            if row and row["kind"] == "journal":
                if decode(row["payload"]).get("revision", 0) != payload.expected_revision:
                    raise DomainError("This entry changed. Reopen it before deleting.")
                receipt = {
                    "id": uid(),
                    "book_id": service.setup(db).book_id,
                    "created_at": now(),
                    "fields": [],
                    "conversations": False,
                    "journal_id": identity,
                }
                write_erasure_receipt(service.store, receipt)
                apply_journal_erasure(db, receipt)
        return service.state()

    @router.get("/datasets")
    def datasets() -> dict[str, Any]:
        def listed(dataset: dict[str, Any]) -> dict[str, Any]:
            covers = sorted({bar["instrument"] for bar in dataset["bars"]})
            return {**dataset, "bars": None, "instruments": covers}

        with closing(service.store.connect()) as db:
            imported = [
                {**listed(record), "source_id": record["id"], "id": r["id"]}
                for r in db.execute("SELECT id,payload FROM companion_datasets")
                for record in [decode(r["payload"])]
            ]
        sample = synthetic_dataset(["KOSH-EQUITY", "KOSH-GOLD"])
        return {"sample": listed(asdict(sample)), "imported": imported}

    @router.post("/datasets/upstox/preview")
    def preview_daily_provider(payload: cc.DailyProviderPreview) -> dict[str, Any]:
        return normalize_daily(**payload.model_dump())

    @router.post("/datasets")
    def import_dataset(payload: cc.DatasetImport) -> dict[str, str]:
        if payload.provider_raw is not None:
            try:
                normalized = normalize_daily(
                    payload.provider_raw,
                    instrument_key=payload.manifest["instrument_key"],
                    sessions=payload.manifest["sessions"],
                    captured_at=payload.manifest["captured_at"],
                    action_affected=payload.manifest.get("action_affected", False),
                )
            except KeyError as exc:
                raise DomainError(
                    "Supply provider instrument identity, sessions and capture time."
                ) from exc
            if normalized["csv"] != payload.csv:
                raise DomainError(
                    "Provider preview changed; inspect the same raw edition before accepting."
                )
        dataset = load_price_csv(payload.csv, payload.manifest)
        identity = hashlib.sha256(encode(asdict(dataset)).encode()).hexdigest()
        with service.store.transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO companion_datasets VALUES(?,?,?)",
                (identity, now(), encode(asdict(dataset))),
            )
            service.snapshot(
                db,
                uid(),
                "dataset_source",
                {
                    "dataset_id": identity,
                    "manifest": payload.manifest,
                    "csv": payload.csv,
                    "provider_raw": payload.provider_raw,
                },
            )
        return {"id": identity}

    @router.post("/experiments", response_model=ExperimentRecord)
    async def experiment(payload: cc.RunInput) -> dict[str, Any]:
        return await run_experiment(service, payload)

    @router.get("/experiments/{identity}", response_model=ExperimentRecord)
    def saved_experiment(identity: str) -> dict[str, Any]:
        """One test in full. The state reply lists tests by their short reports only."""
        with closing(service.store.connect()) as db:
            run = service.run(db, identity)
        if run is None:
            raise DomainError("That test is not in this book.")
        return run

    @router.get("/strategies")
    def strategies() -> dict[str, Any]:
        return {
            key: {
                "name": READY[key],
                "definition": value,
                "interpretation": StrategyDefinition.from_dict(value).describe(),
                "plain": StrategyDefinition.from_dict(value).explain(),
                "warmup": StrategyDefinition.from_dict(value).warmup,
                "source": {
                    "id": f"kosh:daily-rule:v1:{key}",
                    "title": "Kosh daily rule definitions",
                    "available_on": "2026-10-29",
                    "license": "MIT",
                },
            }
            for key, value in builtins().items()
        }

    @router.get("/strategies/versions")
    def strategy_versions() -> list[dict[str, Any]]:
        with closing(service.store.connect()) as db:
            return [
                {
                    "id": r["id"],
                    **record,
                    "plain": StrategyDefinition.from_dict(record["definition"]).explain(),
                    "warmup": StrategyDefinition.from_dict(record["definition"]).warmup,
                }
                for r in db.execute(
                    "SELECT * FROM companion_snapshots WHERE kind='strategy' ORDER BY rowid DESC"
                )
                for record in [decode(r["payload"])]
            ]

    @router.post("/strategies/approve")
    def approve_strategy(payload: cc.StrategyApproval) -> dict[str, Any]:
        StrategyDefinition.from_dict(payload.definition)
        identity = "strategy:" + payload.request_id
        with service.store.transaction() as db:
            saved = db.execute(
                "SELECT payload FROM companion_snapshots WHERE id=?", (identity,)
            ).fetchone()
            request = payload.model_dump()
            if saved:
                previous = decode(saved[0])
                if previous["request"] != request:
                    raise DomainError(
                        "Strategy approval identity already names another definition."
                    )
                return {"id": identity, **previous}
            version = 1
            if payload.previous_id:
                row = db.execute(
                    "SELECT payload FROM companion_snapshots WHERE kind='strategy' AND id=?",
                    (payload.previous_id,),
                ).fetchone()
                if not row:
                    raise DomainError("Previous strategy version does not belong to this book.")
                version = decode(row[0])["version"] + 1
            approved = {
                "name": payload.name,
                "version": version,
                "definition": payload.definition,
                "request": request,
                "interpretation": StrategyDefinition.from_dict(payload.definition).describe(),
                "approved_at": now(),
            }
            db.execute(
                "INSERT INTO companion_snapshots VALUES(?,?,?,?)",
                (identity, "strategy", now(), encode(approved)),
            )
        return {"id": identity, **approved}

    @router.post("/strategies/inspect")
    def inspect_strategy(payload: dict[str, Any]) -> dict[str, Any]:
        rule = StrategyDefinition.from_dict(payload)
        return {
            "interpretation": rule.describe(),
            "plain": rule.explain(),
            "warmup": rule.warmup,
            "definition": payload,
        }

    @router.get("/risk")
    def risk() -> dict[str, Any]:
        from kosh.downside import risk_report

        return risk_report(
            synthetic_dataset(["KOSH-EQUITY", "KOSH-GOLD"]),
            {"KOSH-EQUITY": "0.7", "KOSH-GOLD": "0.3"},
        )

    return router
