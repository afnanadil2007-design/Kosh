"""Application operations and transaction boundaries for one local research book."""

import hashlib
import sqlite3
import uuid
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from kosh import contracts as c
from kosh import desk_insights as views
from kosh.common import DomainError, day, decimal, figure, now, today
from kosh.goals import calculate_goal
from kosh.lab import Bar, Specification, experiment
from kosh.ledger import (
    INSTRUMENTS,
    Fact,
    fact_dict,
    parse_snapshot,
    parse_statement,
    reconcile,
    replay,
    valuation,
)
from kosh.research_contracts import ResearchAnswer
from kosh.storage import SQLiteStore, decode, encode

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def new_id() -> str:
    return uuid.uuid4().hex


class DeskService:
    def __init__(self, store: SQLiteStore, fixtures: Path = FIXTURES) -> None:
        self.store = store
        self.fixtures = fixtures
        raw = (fixtures / "dataset-v1.json").read_bytes()
        self.dataset_hash = hashlib.sha256(raw).hexdigest()
        self.dataset: dict[str, Any] = decode(raw.decode())

    def facts(self, db: sqlite3.Connection) -> list[Fact]:
        return [
            Fact(**decode(row[0]))
            for row in db.execute("SELECT payload FROM ledger_entries ORDER BY sequence")
        ]

    def portfolio(self, db: sqlite3.Connection) -> c.Portfolio:
        facts = self.facts(db)
        marks = {key: (item["close"], item["date"]) for key, item in self.dataset["marks"].items()}
        as_of = today().isoformat()
        value = valuation(facts, marks, as_of)
        portfolio = c.Portfolio.model_validate(
            {**value, "ledger": [fact_dict(f) for f in facts], "approved_entries": len(facts)}
        )
        disputed: set[str] = set()
        for row in db.execute("SELECT payload FROM import_batches WHERE status='approved'"):
            observations = reconcile(decode(row[0])["snapshot"], facts)
            disputed.update(r["instrument"] for r in observations if r["status"] == "conflicting")
        if disputed:
            affected = [portfolio.equity, portfolio.known_subtotal]
            if "Cash" in disputed:
                affected.append(portfolio.cash)
            for holding in portfolio.holdings:
                if holding.instrument in disputed:
                    affected.extend([holding.market_value, holding.unrealized])
            for monetary_value in affected:
                if monetary_value.value is not None:
                    monetary_value.status = "conflicting"
                monetary_value.reason = (
                    (
                        "Approved facts differ from independent snapshot evidence; inspect "
                        "reconciliation. "
                    )
                    + monetary_value.reason
                ).strip()
        return portfolio

    def batches(self, db: sqlite3.Connection) -> list[c.Batch]:
        facts = self.facts(db)
        owners = {
            row["event_id"]: row["batch_id"]
            for row in db.execute("SELECT event_id,batch_id FROM ledger_entries")
        }
        result: list[c.Batch] = []
        for row in db.execute("SELECT * FROM import_batches ORDER BY created_at DESC"):
            payload = decode(row["payload"])
            rows = payload["rows"]
            for item in rows:
                owner = owners.get(item["fact"]["event_id"]) if item["fact"] else None
                item["approved"] = owner == row["id"]
                item["can_approve"] = bool(item["fact"]) and owner is None
                if owner is not None and owner != row["id"]:
                    item["issues"].append(
                        "Event ID belongs to another approved source; this row cannot be posted."
                    )
            proposed = facts + [
                Fact(**item["fact"])
                for item in rows
                if item["fact"] and item["fact"]["event_id"] not in owners
            ]
            replay_error = None
            try:
                reconciliation = reconcile(payload["snapshot"], proposed)
            except DomainError as exc:
                reconciliation = []
                replay_error = str(exc)
            result.append(
                c.Batch.model_validate(
                    {
                        "id": row["id"],
                        "name": payload["name"],
                        "source_hash": row["source_hash"],
                        "snapshot_hash": row["snapshot_hash"],
                        "created_at": row["created_at"],
                        "status": row["status"],
                        "rows": rows,
                        "reconciliation": reconciliation,
                        "replay_error": replay_error,
                        "acknowledgments": decode(row["acknowledgments"]),
                    }
                )
            )
        return result

    @staticmethod
    def _require_ledger_book(db: sqlite3.Connection) -> None:
        if db.execute("SELECT 1 FROM account_observations LIMIT 1").fetchone():
            raise DomainError(
                "This book uses dated observation sources. Legacy ledger imports require "
                "a separate book until an explicit migration is reviewed."
            )

    def stage(self, request: c.ImportRequest) -> c.Batch:
        source_hash = hashlib.sha256(request.statement.encode()).hexdigest()
        snapshot_hash = hashlib.sha256(request.snapshot.encode()).hexdigest()
        rows = parse_statement(request.statement, source_hash)
        # The identity namespace is the isolation boundary, not the UI label.
        requested = {r.fact.instrument for r in rows if r.fact and r.fact.instrument}
        with closing(self.store.connect()) as identity_db:
            self._require_ledger_book(identity_db)
            existing = {f.instrument for f in self.facts(identity_db) if f.instrument}
            workspace = identity_db.execute(
                "SELECT payload FROM workspace_state WHERE id=1"
            ).fetchone()
        identities = requested | existing
        if any(i.startswith("ISIN:") for i in identities) and any(
            i.startswith("KOSH-") for i in identities
        ):
            raise DomainError("Real identities and synthetic instruments require separate books.")
        mode = decode(workspace[0]).get("mode") if workspace else None
        if mode == "import" and any(i.startswith("KOSH-") for i in requested):
            raise DomainError(
                "This import book accepts explicit ISIN identities, not sample funds."
            )
        if mode == "demo" and any(i.startswith("ISIN:") for i in requested):
            raise DomainError("A demo book cannot accept real instrument records.")

        parse_snapshot(request.snapshot)
        with self.store.transaction() as db:
            previous = db.execute(
                "SELECT id,snapshot_hash FROM import_batches WHERE source_hash=?", (source_hash,)
            ).fetchone()
            if previous:
                if previous["snapshot_hash"] != snapshot_hash:
                    raise DomainError(
                        "This statement is already staged with different snapshot evidence. "
                        "Preserve the original batch."
                    )
                return next(batch for batch in self.batches(db) if batch.id == previous["id"])
            batch_id = new_id()
            self.store.retain(source_hash, request.statement)
            self.store.retain(snapshot_hash, request.snapshot)
            payload = {
                "name": request.name,
                "rows": [asdict(item) for item in rows],
                "snapshot": request.snapshot,
            }
            db.execute(
                (
                    "INSERT INTO "
                    "import_batches(id,source_hash,snapshot_hash,created_at,status,payload)"
                    " VALUES(?,?,?,?,?,?)"
                ),
                (batch_id, source_hash, snapshot_hash, now(), "staged", encode(payload)),
            )
            return next(batch for batch in self.batches(db) if batch.id == batch_id)

    def approve(self, batch_id: str, request: c.ApprovalRequest) -> c.Batch:
        with self.store.transaction() as db:
            self._require_ledger_book(db)
            batch = next((b for b in self.batches(db) if b.id == batch_id), None)
            if batch is None:
                raise DomainError("Import batch was not found.")
            chosen = [item for item in batch.rows if item.row in set(request.rows)]
            if len(chosen) != len(set(request.rows)) or any(item.fact is None for item in chosen):
                raise DomainError("Only eligible, explicitly selected rows can be approved.")
            if any(item.issues for item in chosen) and not request.acknowledge:
                raise DomainError(
                    "Acknowledge the selected rows' missing-data consequences before approval."
                )
            current = self.facts(db)
            approved_ids = {fact.event_id for fact in current}
            additions = [
                Fact(**item.fact.model_dump())
                for item in chosen
                if item.fact and item.fact.event_id not in approved_ids
            ]
            # A retry of this batch is idempotent; reused IDs in other sources refuse.
            for item in chosen:
                if item.fact and item.fact.event_id in approved_ids:
                    old = db.execute(
                        "SELECT batch_id FROM ledger_entries WHERE event_id=?",
                        (item.fact.event_id,),
                    ).fetchone()
                    if old[0] != batch_id:
                        raise DomainError(
                            "Event ID belongs to another approved source. Nothing was posted."
                        )
            if current and any(f.date < current[-1].date for f in additions):
                raise DomainError(
                    "Backdated posting would change history. Use an append-only dated correction."
                )
            replay(current + additions)
            payload = decode(
                db.execute("SELECT payload FROM import_batches WHERE id=?", (batch_id,)).fetchone()[
                    0
                ]
            )
            differences = reconcile(payload["snapshot"], current + additions)
            unresolved = [
                r
                for r in differences
                if r["status"] != "matched" and r["id"] not in batch.acknowledgments
            ]
            if unresolved:
                raise DomainError(
                    "Acknowledge each unmatched snapshot observation with a reason before"
                    " approval. The discrepancy remains visible."
                )
            for item in chosen:
                if item.fact and item.fact.event_id not in approved_ids:
                    db.execute(
                        (
                            "INSERT INTO "
                            "ledger_entries(event_id,batch_id,source_row,effective_date,recorded_at"
                            ",payload) VALUES(?,?,?,?,?,?)"
                        ),
                        (
                            item.fact.event_id,
                            batch_id,
                            item.row,
                            item.fact.date,
                            now(),
                            encode(item.fact.model_dump()),
                        ),
                    )
            db.execute("UPDATE import_batches SET status='approved' WHERE id=?", (batch_id,))
            return next(batch for batch in self.batches(db) if batch.id == batch_id)

    def acknowledge(self, batch_id: str, request: c.AcknowledgeRequest) -> c.Batch:
        with self.store.transaction() as db:
            batch = next((b for b in self.batches(db) if b.id == batch_id), None)
            if batch is None or request.issue_id not in {r.id for r in batch.reconciliation}:
                raise DomainError("Snapshot observation was not found.")
            acknowledgments = dict(batch.acknowledgments)
            previous = acknowledgments.get(request.issue_id)
            annotation = f"{now()} · {request.note}"
            acknowledgments[request.issue_id] = (
                f"{previous}\n{annotation}" if previous else annotation
            )
            db.execute(
                "UPDATE import_batches SET acknowledgments=? WHERE id=?",
                (encode(acknowledgments), batch_id),
            )
            return next(batch for batch in self.batches(db) if batch.id == batch_id)

    def goals(self, db: sqlite3.Connection) -> list[c.Goal]:
        result: list[c.Goal] = []
        for row in db.execute("SELECT * FROM goal_versions ORDER BY created_at DESC"):
            payload = decode(row["payload"])
            # Approved versions retain their calculation/evidence; draft versions do too.
            result.append(c.Goal.model_validate({**payload, "approved_at": row["approved_at"]}))
        return result

    def create_goal(self, request: c.GoalInput) -> c.Goal:
        with self.store.transaction() as db:
            return self.create_goal_in_transaction(db, request)

    def create_goal_in_transaction(self, db: sqlite3.Connection, request: c.GoalInput) -> c.Goal:
        portfolio = self.portfolio(db)
        if (
            request.expected_sequence is not None
            and request.expected_sequence != portfolio.approved_entries
            or request.expected_dataset_hash is not None
            and request.expected_dataset_hash != self.dataset_hash
        ):
            raise DomainError(
                "The book changed during exploration. Refresh the scenario before saving a draft."
            )
        root = request.root_id or new_id()
        existing = [g for g in self.goals(db) if g.root_id == root]
        if request.root_id and not existing:
            raise DomainError("Goal to revise was not found.")
        calc = calculate_goal(
            target=request.target,
            target_date=request.target_date,
            monthly=request.monthly,
            annual_return=request.annual_return,
            inflation=request.inflation,
            as_of=portfolio.as_of,
            current=portfolio.equity.value,
        )
        goal = c.Goal(
            **{**request.model_dump(), "root_id": root},
            id=new_id(),
            version=len(existing) + 1,
            created_at=now(),
            approved_at=None,
            scope=portfolio.account,
            as_of=portfolio.as_of,
            calculation=c.GoalCalculation.model_validate(calc),
            valuation=portfolio.equity,
        )
        db.execute(
            "INSERT INTO goal_versions VALUES(?,?,?,?,?,?)",
            (goal.id, root, goal.version, goal.created_at, None, encode(goal.model_dump())),
        )
        return goal

    def approve_goal(self, goal_id: str) -> c.Goal:
        with self.store.transaction() as db:
            if not db.execute("SELECT id FROM goal_versions WHERE id=?", (goal_id,)).fetchone():
                raise DomainError("Goal version was not found.")
            db.execute(
                "UPDATE goal_versions SET approved_at=COALESCE(approved_at,?) WHERE id=?",
                (now(), goal_id),
            )
            return next(g for g in self.goals(db) if g.id == goal_id)

    def research(self, db: sqlite3.Connection) -> list[c.Research]:
        return [
            c.Research.model_validate(decode(row[0]))
            for row in db.execute("SELECT payload FROM research_notes ORDER BY created_at DESC")
        ]

    def create_research(self, request: c.ResearchInput) -> c.Research:
        published, accessed = day(request.published), day(request.accessed)
        if published > accessed or accessed > today():
            raise DomainError(
                "Publication must be on or before access; access cannot be future dated."
            )
        parsed = urlparse(request.url)
        if request.url != "/api/sample-report" and (
            parsed.scheme != "https" or not parsed.hostname
        ):
            raise DomainError("Use an inspectable HTTPS citation URL. Kosh does not fetch it.")
        note = c.Research(**request.model_dump(), id=new_id(), created_at=now())
        with self.store.transaction() as db:
            db.execute(
                "INSERT INTO research_notes VALUES(?,?,?)",
                (note.id, note.created_at, encode(note.model_dump())),
            )
        return note

    def experiments(self, db: sqlite3.Connection) -> list[c.Experiment]:
        return [
            c.Experiment(
                id=row["id"],
                created_at=row["created_at"],
                status=row["status"],
                specification=c.FrozenSpecification.model_validate(decode(row["specification"])),
                result=c.ExperimentResult.model_validate(decode(row["result"]))
                if row["result"]
                else None,
                error=row["error"],
            )
            for row in db.execute("SELECT * FROM experiments ORDER BY created_at DESC")
        ]

    def freeze(self, spec: c.ExperimentInput) -> c.Experiment:
        with self.store.transaction() as db:
            count = db.execute(
                "SELECT COUNT(*) FROM experiments WHERE status='completed'"
            ).fetchone()[0]
            frozen = c.FrozenSpecification(
                **spec.model_dump(),
                dataset_hash=self.dataset_hash,
                dataset_version=self.dataset["version"],
                frozen_at=now(),
                previous_held_out_runs=count,
            )
            run = c.Experiment(
                id=new_id(),
                created_at=now(),
                status="frozen",
                specification=frozen,
                result=None,
                error=None,
            )
            db.execute(
                "INSERT INTO experiments VALUES(?,?,?,?,?,?)",
                (run.id, run.created_at, run.status, encode(frozen.model_dump()), None, None),
            )
            return run

    def run(self, run_id: str) -> c.Experiment:
        with self.store.transaction() as db:
            run = next((r for r in self.experiments(db) if r.id == run_id), None)
            if run is None:
                raise DomainError("Frozen experiment was not found.")
            if run.status != "frozen":
                return run
            if run.specification.dataset_hash != self.dataset_hash:
                error, result = "Pinned dataset no longer matches its checksum.", None
            else:
                try:
                    spec = Specification(
                        **run.specification.model_dump(
                            exclude={
                                "dataset_hash",
                                "dataset_version",
                                "frozen_at",
                                "previous_held_out_runs",
                            }
                        )
                    )
                    value = experiment(
                        spec, [Bar(**b) for b in self.dataset["bars"]], self.dataset["sessions"]
                    )
                    result = c.ExperimentResult.model_validate(value)
                    error = None
                except DomainError as exc:
                    error, result = str(exc), None
            db.execute(
                "UPDATE experiments SET status=?,result=?,error=? WHERE id=?",
                (
                    "failed" if error else "completed",
                    encode(result.model_dump()) if result else None,
                    error,
                    run_id,
                ),
            )
            return next(r for r in self.experiments(db) if r.id == run_id)

    def journal(self, db: sqlite3.Connection) -> list[c.Journal]:
        return [
            c.Journal.model_validate(decode(row[0]))
            for row in db.execute("SELECT payload FROM journal_entries ORDER BY created_at DESC")
        ]

    def create_decision(self, request: c.JournalInput) -> c.Journal:
        if (
            day(request.review_date) < day(request.decision_date)
            or day(request.decision_date) > today()
        ):
            raise DomainError(
                "Decision cannot be future dated; review must follow the decision date."
            )
        with self.store.transaction() as db:
            goal = next((g for g in self.goals(db) if g.id == request.goal_id), None)
            research = next((r for r in self.research(db) if r.id == request.research_id), None)
            run = next((r for r in self.experiments(db) if r.id == request.experiment_id), None)
            if request.goal_id and (goal is None or not goal.approved_at):
                raise DomainError("Link an explicitly approved goal version.")
            if request.research_id and research is None or request.experiment_id and run is None:
                raise DomainError("Linked evidence was not found.")
            if run and run.status != "completed":
                raise DomainError("Only a completed experiment can support an interpretation.")
            answer_row = (
                db.execute(
                    "SELECT payload FROM research_answers WHERE id=?", (request.answer_id,)
                ).fetchone()
                if request.answer_id
                else None
            )
            answer = ResearchAnswer.model_validate(decode(answer_row[0])) if answer_row else None
            if request.answer_id and (
                answer is None or answer.mode not in {"deterministic", "model"}
            ):
                raise DomainError(
                    "Choose a preserved evidence answer before recording its interpretation."
                )
            if not run and not answer and (goal is None or research is None):
                raise DomainError(
                    "A portfolio decision requires an approved goal and a cited research note."
                )
            portfolio = self.portfolio(db)
            if request.decision_date < portfolio.as_of:
                raise DomainError(
                    "Current evidence cannot be backdated as knowledge at an earlier "
                    "decision date. Use today's date."
                )
            entry = c.Journal(
                **request.model_dump(),
                id=new_id(),
                created_at=now(),
                portfolio_snapshot=portfolio,
                goal_snapshot=goal,
                research_snapshot=research,
                experiment_snapshot=run,
                answer_snapshot=answer,
            )
            db.execute(
                "INSERT INTO journal_entries VALUES(?,?,?)",
                (entry.id, entry.created_at, encode(entry.model_dump())),
            )
            return entry

    def desk(self) -> c.Desk:
        with closing(self.store.connect()) as db:
            db.execute("BEGIN")
            portfolio = self.portfolio(db)
            watch = []
            for instrument, observation in self.dataset["marks"].items():
                stale = (day(portfolio.as_of) - day(observation["date"])).days > 4
                mark = figure(
                    decimal(observation["close"]),
                    observation["date"],
                    status="stale" if stale else "supported",
                    reason="Older than four calendar days."
                    if stale
                    else "Authored synthetic EOD observation.",
                    method="Versioned synthetic EOD close; no live market connection.",
                    sources=[f"{self.dataset['version']}:{instrument}:{observation['date']}"],
                )
                watch.append(
                    c.WatchItem(
                        instrument=instrument,
                        name=INSTRUMENTS[instrument],
                        mark=c.Figure.model_validate(mark),
                    )
                )
            return c.Desk(
                portfolio=portfolio,
                composition=views.composition(self, db, portfolio),
                review=views.review(self, db, portfolio),
                imports=self.batches(db),
                goals=self.goals(db),
                research=self.research(db),
                journal=self.journal(db),
                experiments=self.experiments(db),
                watchlist=watch,
                dataset_hash=self.dataset_hash,
                dataset_version=self.dataset["version"],
                calendar=self.dataset["calendar"],
            )
