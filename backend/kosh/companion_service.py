"""One local companion book: approval, observations, reservations and reproducible reads."""

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

from kosh import contracts as c
from kosh import strategy_report
from kosh.common import (
    DomainError,
    add_months,
    book_date,
    day,
    decimal,
    figure,
    money,
    now,
    today,
)
from kosh.companion_contracts import (
    GoalApproval,
    Plan,
    SamplePersona,
    SampleRequest,
    Setup,
    SetupUpdate,
    SourceImport,
)
from kosh.companion_finance import allocation_comparison, preview
from kosh.desk import DeskService
from kosh.instruments import instrument_name, verified_names
from kosh.ledger import Fact, valuation
from kosh.period_return import measure_closes
from kosh.sources import (
    Observation,
    ObservationProvenance,
    merge_observations,
    overlap_problem,
    parse_observation_csv,
    provider_status,
)
from kosh.storage import decode, encode


def uid() -> str:
    return uuid4().hex


def observation(value: dict[str, Any]) -> Observation:
    return Observation(**{**value, "provenance": ObservationProvenance(**value["provenance"])})


class CompanionService:
    def __init__(self, desk: DeskService) -> None:
        self.desk = desk
        self.store = desk.store
        self._reports: dict[str, dict[str, Any]] = {}

    def setup(self, db: sqlite3.Connection) -> Setup:
        row = db.execute("SELECT payload FROM companion_setup WHERE id=1").fetchone()
        if row:
            return Setup.model_validate(decode(row[0]))
        state = Setup(book_id=uid())
        db.execute("INSERT INTO companion_setup VALUES(1,?)", (encode(state.model_dump()),))
        return state

    def write(self, db: sqlite3.Connection, state: Setup) -> None:
        state.revision += 1
        db.execute("UPDATE companion_setup SET payload=? WHERE id=1", (encode(state.model_dump()),))

    def check(self, state: Setup, expected: int) -> None:
        if state.revision != expected:
            raise DomainError(
                "This book changed in another window. Refresh and review before saving."
            )

    def confirm_initial_profile(self, db: sqlite3.Connection, state: Setup) -> None:
        state.complete = True
        db.execute(
            "INSERT INTO profile_versions VALUES(?,?,?,?)",
            (uid(), now(), None, encode(state.profile.model_dump())),
        )

    def observations(self, db: sqlite3.Connection) -> list[Observation]:
        return [
            observation(decode(r[0]))
            for r in db.execute("SELECT payload FROM account_observations ORDER BY rowid")
        ]

    def portfolio(self, db: sqlite3.Connection) -> dict[str, Any]:
        records = self.observations(db)
        if not records:
            return self.desk.portfolio(db).model_dump()
        accounts = {
            (o.provenance.provider, o.provenance.account_id)
            for o in records
            if o.kind in {"holding", "cash"}
        }
        holdings: dict[tuple[str, str, str], Observation] = {}
        cash: dict[tuple[str, str], Observation] = {}
        quotes: dict[str, Observation] = {}
        unsupported: list[str] = []
        for o in sorted(records, key=lambda o: o.provenance.effective_at):
            p = o.provenance
            if o.currency != "INR":
                unsupported.append(f"{o.currency}: FX conversion is unsupported.")
                continue
            if o.kind == "holding":
                holdings[(p.provider, p.account_id, o.instrument or "")] = o
            if o.kind == "cash":
                cash[(p.provider, p.account_id)] = o
            if o.instrument and o.price is not None:
                quotes[o.instrument] = o
        totals: dict[str, dict[str, Any]] = {}
        for (_, _, instrument), record in holdings.items():
            total = totals.setdefault(
                instrument,
                {"quantity": Decimal(0), "basis": Decimal(0), "dates": [], "sources": []},
            )
            total["quantity"] += decimal(record.quantity or "0")
            total["basis"] = (
                (total["basis"] + decimal(record.basis))
                if (total["basis"] is not None and record.basis is not None)
                else None
            )
            total["dates"].append(book_date(record.provenance.effective_at))
            total["sources"].append(record.provenance.source_hash)
        facts = [
            Fact(
                f"snapshot:{instrument}",
                today().isoformat(),
                "opening_holding",
                instrument,
                str(value["quantity"]),
                "",
                "0",
                "INR",
                str(value["basis"]) if value["basis"] is not None else "",
                "",
                ",".join(value["sources"]),
            )
            for instrument, value in totals.items()
            if value["quantity"] > 0
        ]
        known_cash = bool(accounts) and accounts <= cash.keys()
        cash_value = sum((decimal(o.amount or "0") for o in cash.values()), Decimal(0))
        facts.insert(
            0,
            Fact(
                "snapshot:cash",
                today().isoformat(),
                "opening_cash",
                "",
                "",
                str(cash_value) if known_cash else "",
                "0",
                "INR",
                "",
                "",
                ",".join(o.provenance.source_hash for o in cash.values()),
            ),
        )
        marks = {
            key: (value.price or "", book_date(value.provenance.effective_at))
            for key, value in quotes.items()
        }
        result = cast(dict[str, Any], valuation(facts, marks, today().isoformat()))
        result["method_version"] = "kosh-ledger-1"
        result["ledger"] = []
        result["approved_entries"] = len(records)
        result["account"] = "Observed positions and cash · INR scope"
        for h in result["holdings"]:
            h["name"] = instrument_name(h["instrument"])
            h["observed_at"] = min(totals[h["instrument"]]["dates"])
        result["unknowns"] = unsupported
        if unsupported:
            result["equity"] = figure(
                None,
                today().isoformat(),
                status="unsupported",
                method="observed-scope-no-fx-v1",
                sources=[o.provenance.source_hash for o in records],
                reason=(
                    "Non-INR observations are retained but cannot be combined "
                    "without supported dated FX."
                ),
            )

        for h in result["holdings"]:
            quote = quotes.get(h["instrument"])
            if quote:
                h["mark"]["method"] = "source-observed-unit-price-v1"
                h["mark"]["sources"] = [quote.provenance.source_hash]
                h["mark"]["reason"] = (
                    "Dated price supplied by the accepted source; not independently verified."
                )
                h["market_value"]["sources"] = [
                    quote.provenance.source_hash,
                    *totals[h["instrument"]]["sources"],
                ]
                h["market_value"]["method"] = "observed-units-times-dated-price-v1"
        if cash:
            cash_date = min(book_date(o.provenance.effective_at) for o in cash.values())
            result["cash"]["as_of"] = cash_date
            if result["cash"]["value"] is not None and (today() - day(cash_date)).days > 4:
                result["cash"]["status"] = "stale"
                result["cash"]["reason"] = "Last-known source cash; no current balance is verified."
        for h in result["holdings"]:
            units_date = h["observed_at"]
            if (today() - day(units_date)).days > 4 and h["market_value"]["value"] is not None:
                h["market_value"]["status"] = "stale"
                h["market_value"]["reason"] = (
                    f"Units last observed on {units_date}; no current holding refresh."
                )
                if h["unrealized"]["value"] is not None:
                    h["unrealized"]["status"] = "stale"
                    h["unrealized"]["reason"] = h["market_value"]["reason"]
        if (
            any(h["market_value"]["status"] == "stale" for h in result["holdings"])
            or result["cash"]["status"] == "stale"
        ):
            for key in ("equity", "known_subtotal"):
                if result[key]["value"] is not None:
                    result[key]["status"] = "stale"
                    result[key]["reason"] = (
                        "Contains last-known units, cash or prices. Review source dates."
                    )

        def source_identity(value: Any) -> None:
            if isinstance(value, dict):
                if "sources" in value and isinstance(value["sources"], list):
                    if any(str(v).startswith("sample-eod") for v in value["sources"]):
                        value["sources"] = sorted({o.provenance.source_hash for o in records})
                for child in value.values():
                    source_identity(child)
            elif isinstance(value, list):
                for child in value:
                    source_identity(child)

        source_identity(result)
        result["realized"] = figure(
            None,
            today().isoformat(),
            method="snapshot-history-unavailable",
            sources=[],
            reason="Snapshots do not establish realized profit or loss.",
        )
        result["equity"]["sources"] = sorted({o.provenance.source_hash for o in records})
        result["known_subtotal"]["sources"] = result["equity"]["sources"]

        result["performance"]["reason"] = (
            "Current holdings and listed activity do not establish complete historical account "
            "valuations or flows. Account performance is unavailable."
        )
        result["period"] = None
        batch = records[0].provenance.import_batch
        approved = db.execute(
            "SELECT json_array_length(payload,'$.observations') FROM observation_batches "
            "WHERE id=? AND status='approved' "
            "AND json_extract(payload,'$.confirm_complete_closes')=1",
            (batch,),
        ).fetchone()
        if approved and approved[0] == len(records) and (period := measure_closes(records)):
            if period.closing == result["equity"]["value"]:
                result["period"] = period.model_dump()
                result["performance"] = figure(
                    decimal(period.return_pct),
                    period.end,
                    unit="%",
                    reason=(
                        f"Time-weighted return from {period.start} to {period.end}. "
                        "Linked changes exclude confirmed end-of-day transfers. "
                        "This period return is not annualized."
                    ),
                    sources=[records[0].provenance.source_hash],
                    method="confirmed-constant-units-post-flow-closes-v1",
                )
        return result

    def sources(self, db: sqlite3.Connection) -> list[dict[str, Any]]:
        return [
            {
                "id": r["id"],
                "status": r["status"],
                "created_at": r["created_at"],
                **{
                    key: value
                    for key, value in decode(r["payload"]).items()
                    if key != "sample_request"
                },
            }
            for r in db.execute("SELECT * FROM observation_batches ORDER BY created_at DESC")
        ]

    def stage(
        self, request: SourceImport, *, sample: bool = False, combined_demo: bool = False
    ) -> dict[str, Any]:
        batch = parse_observation_csv(
            request.text,
            provider=request.provider,
            source_id=request.source_id,
            captured_at=request.captured_at,
            import_batch=uid(),
            account_id=request.account_id,
            sample=sample,
            combined_demo=combined_demo,
        )
        source_key = encode([request.provider, request.source_id, request.account_id])
        with self.store.transaction() as db:
            state = self.setup(db)
            if self.desk.facts(db):
                raise DomainError(
                    "This existing book uses the versioned ledger. Use a separate book for "
                    "canonical observations until its source migration is reviewed."
                )
            if state.mode == "sample" and not sample:
                raise DomainError(
                    "Use a separate local book for real sources; this book is synthetic."
                )
            if not sample and any(
                o.instrument and o.instrument.startswith("KOSH-") for o in self.observations(db)
            ):
                raise DomainError("Synthetic and real sources require separate local books.")
            prior = db.execute(
                "SELECT id FROM observation_batches WHERE source_hash=? AND source_key=?",
                (batch.source_hash, source_key),
            ).fetchone()
            if prior:
                return next(b for b in self.sources(db) if b["id"] == prior[0])
            existing = self.observations(db)
            merged = merge_observations(existing, batch.observations)
            payload = {
                **asdict(batch),
                "sample": sample,
                "history_eligible": not existing and bool(measure_closes(list(batch.observations))),
                "confirm_complete_closes": False,
                "source_id": request.source_id,
                "provider": request.provider,
                "account_id": request.account_id,
                "duplicates": len(merged.duplicates),
                "conflicts": [asdict(o) for o in merged.conflicts],
                "blocked": overlap_problem(existing, merged.additions),
            }
            db.execute(
                "INSERT INTO observation_batches VALUES(?,?,?,?,?,?,?)",
                (
                    batch.id,
                    batch.source_hash,
                    source_key,
                    now(),
                    "staged",
                    request.text,
                    encode(payload),
                ),
            )
            return {"status": "staged", **payload}

    def discard_source(self, batch_id: str) -> None:
        with self.store.transaction() as db:
            result = db.execute(
                "DELETE FROM observation_batches WHERE id=? AND status='staged'", (batch_id,)
            )
            if result.rowcount != 1:
                raise DomainError("Only an unapproved preview in this book can be discarded.")

    def approve_source(
        self,
        batch_id: str,
        acknowledge: bool,
        *,
        sample_request: SampleRequest | None = None,
        confirm_complete_closes: bool = False,
    ) -> None:
        with self.store.transaction() as db:
            row = db.execute("SELECT * FROM observation_batches WHERE id=?", (batch_id,)).fetchone()
            if not row:
                raise DomainError("Source was not found in this local book.")
            payload = decode(row["payload"])
            state = self.setup(db)
            if row["status"] == "approved":
                if confirm_complete_closes != payload.get("confirm_complete_closes", False):
                    raise DomainError("The approved source already has a different history scope.")
                if sample_request and payload.get("sample_request") != sample_request.receipt():
                    raise DomainError("This sample is already loaded. Review the current book.")
                return
            if sample_request:
                self.check(state, sample_request.expected_revision)
                if not payload["sample"] or not self.can_open_sample(db, state):
                    raise DomainError("Use a separate empty book for a sample.")
                payload["sample_request"] = sample_request.receipt()
            permitted_mode = "sample" if payload["sample"] else "import"
            if state.mode not in {"unselected", "empty", permitted_mode} or self.desk.facts(db):
                raise DomainError(
                    "The book changed after this source was staged. Keep sample, real "
                    "observations and legacy ledgers in separate books."
                )
            pending = [observation(o) for o in payload["observations"]]
            existing = self.observations(db)
            if confirm_complete_closes:
                if existing or not measure_closes(pending):
                    raise DomainError(
                        "The balances, prices and flows do not support a period return."
                    )
                payload["confirm_complete_closes"] = True
            merged = merge_observations(existing, pending)
            if merged.conflicts:
                raise DomainError(
                    "Conflicting source records need correction at the source. No rows accepted."
                )
            if not acknowledge:
                raise DomainError(
                    "Acknowledge the source coverage before accepting these observations."
                )
            if problem := overlap_problem(existing, merged.additions):
                raise DomainError(problem)
            for o in merged.additions:
                db.execute(
                    "INSERT INTO account_observations VALUES(?,?,?,?)",
                    (o.identity, batch_id, o.payload_hash, encode(asdict(o))),
                )
            db.execute(
                "UPDATE observation_batches SET status='approved',payload=? WHERE id=?",
                (encode(payload), batch_id),
            )
            state = self.setup(db)
            if state.mode in {"unselected", "empty"}:
                state.mode = "sample" if payload["sample"] else "import"
            if not state.complete:
                state.step = max(state.step, 2)
            if sample_request and sample_request.example_plan:
                regular = sample_request.persona != "irregular"
                assignments = (
                    {"KOSH-EQUITY": "250", "ISIN:INE009A01021": "20"}
                    if sample_request.persona == "combined"
                    else {"KOSH-EQUITY": "300"}
                )
                state.draft = (
                    Plan(
                        target="2500000",
                        target_date="2034-10-27",
                        assignments=assignments,
                    )
                    if regular
                    else Plan(
                        title="Home deposit · sample",
                        target="800000",
                        target_date="2029-10-27",
                        monthly="0",
                        assignments={"KOSH-GOLD": "260"},
                    )
                )
                state.profile.purpose = "wealth" if regular else "home"
                state.profile.contribution = "regular" if regular else "irregular"
                if not regular:
                    state.profile.liquidity = "separate"
                    state.profile.interests = "liquidity"
            if sample_request and sample_request.open_overview:
                state.step = 5
                self.confirm_initial_profile(db, state)
            self.write(db, state)

    def can_open_sample(self, db: sqlite3.Connection, state: Setup) -> bool:
        return (
            not state.complete
            and state.mode in {"unselected", "empty"}
            and not self.desk.facts(db)
            and not self.observations(db)
            and db.execute(
                "SELECT 1 FROM source_documents UNION ALL "
                "SELECT 1 FROM observation_batches WHERE json_extract(payload,'$.sample') IS NOT 1 "
                "UNION ALL SELECT 1 FROM extraction_tasks "
                "WHERE state NOT IN ('failed','cancelled') LIMIT 1"
            ).fetchone()
            is None
        )

    def sample(
        self,
        persona: SamplePersona,
        expected: int,
        *,
        example_plan: bool = True,
        open_overview: bool = False,
    ) -> None:
        if open_overview and (persona != "combined" or example_plan):
            raise DomainError("Open the combined sample directly without an example goal.")
        source = f"Synthetic {persona} example"
        sample_request = SampleRequest(
            persona=persona,
            expected_revision=expected,
            example_plan=example_plan,
            open_overview=open_overview,
        )
        with self.store.transaction() as db:
            state = self.setup(db)
            if state.mode == "sample":
                prior = db.execute(
                    "SELECT payload FROM observation_batches WHERE status='approved'"
                ).fetchone()
                if (
                    prior
                    and decode(prior["payload"]).get("sample_request") == sample_request.receipt()
                ):
                    return
            self.check(state, expected)
            if not self.can_open_sample(db, state):
                raise DomainError(
                    "This book already has sources. Open a separate empty book for a sample."
                )
        import csv
        import io

        from kosh.sources import CSV_FIELDS

        stream = io.StringIO()
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
        writer.writeheader()
        date = "2026-10-27"

        def row(original: str, kind: str, **values: str) -> None:
            writer.writerow(
                {
                    "version": "kosh-observation-v1",
                    "original_id": original,
                    "account_id": "sample-account",
                    "effective_at": date,
                    "kind": kind,
                    "currency": "INR",
                    **values,
                }
            )

        regular = persona != "irregular"
        equity = (
            [("KOSH-EQUITY", "250", "600", "125000"), ("ISIN:INE009A01021", "20", "1500", "25000")]
            if persona == "combined"
            else [("KOSH-EQUITY", "300", "600", "150000")]
        )
        for instrument, units, price, basis in (
            [*equity, ("KOSH-GOLD", "30", "1000", "28000")]
            if regular
            else [("KOSH-EQUITY", "900", "600", ""), ("KOSH-GOLD", "260", "1000", "200000")]
        ):
            row(
                f"holding:{instrument}",
                "holding",
                instrument=instrument,
                quantity=units,
                basis=basis,
                price=price if regular or instrument != "KOSH-GOLD" else "",
            )
        row("cash", "cash", amount="25000" if regular else "50000")
        for i, amount in enumerate(["15000"] * 4 if regular else ["60000", "25000", "10000"]):
            row(f"flow:{i}", "deposit", amount=amount, effective_at=add_months(date, -3 + i))
        if regular:
            row("schedule", "sip", instrument="KOSH-EQUITY", amount="15000")
        else:
            row(
                "stale:quote",
                "quote",
                instrument="KOSH-GOLD",
                price="1000",
                effective_at=add_months(date, -1),
            )
        batch = self.stage(
            SourceImport(
                text=stream.getvalue(),
                provider="kosh-sample",
                source_id=source,
                account_id="sample-account",
                captured_at=now(),
            ),
            sample=True,
            combined_demo=persona == "combined",
        )
        self.approve_source(batch["id"], True, sample_request=sample_request)

    def skip_source(self, expected: int) -> None:
        with self.store.transaction() as db:
            state = self.setup(db)
            if not state.complete and state.mode == "empty" and state.step == 2:
                if state.revision == expected + 1:
                    return
            self.check(state, expected)
            if state.complete or state.step != 1 or state.mode not in {"unselected", "empty"}:
                raise DomainError("Go to the source choice before starting without records.")
            if self.desk.facts(db) or self.observations(db):
                raise DomainError("This book already has investment records to review.")
            state.mode, state.step = "empty", 2
            self.write(db, state)

    def update_setup(self, request: SetupUpdate) -> Setup:
        with self.store.transaction() as db:
            state = self.setup(db)
            if (
                not state.complete
                and state.revision == request.expected_revision + 1
                and state.step == request.step
                and state.profile == request.profile
                and state.draft == request.draft
            ):
                return state
            self.check(state, request.expected_revision)
            if state.complete:
                raise DomainError("Setup is complete. Use a deliberate plan or profile revision.")
            if request.step > state.step + 1:
                raise DomainError("Complete the current setup decision before continuing.")
            if (
                request.step >= 2
                and state.mode != "empty"
                and not self.portfolio(db)["approved_entries"]
            ):
                raise DomainError("Accept a supported source before continuing.")
            state.step, state.profile, state.draft = request.step, request.profile, request.draft
            self.write(db, state)
            return state

    def current_goals(self, db: sqlite3.Connection) -> list[c.Goal]:
        latest: dict[str, c.Goal] = {}
        for goal in reversed(self.desk.goals(db)):
            if goal.approved_at:
                latest[goal.root_id or goal.id] = goal
        return list(latest.values())

    def approve_goal(self, request: GoalApproval) -> str:
        with self.store.transaction() as db:
            state = self.setup(db)
            request_hash = hashlib.sha256(
                json.dumps(
                    {"plan": request.plan.model_dump(), "profile": request.profile.model_dump()},
                    sort_keys=True,
                ).encode()
            ).hexdigest()
            old = db.execute(
                "SELECT goal_id,request_hash FROM companion_approvals WHERE request_id=?",
                (request.request_id,),
            ).fetchone()
            if old:
                if old["request_hash"] != request_hash:
                    raise DomainError(
                        "This approval request ID belongs to a different proposal. Review "
                        "and use a new request ID."
                    )
                return str(old[0])
            self.check(state, request.expected_revision)
            if not state.complete and state.step != 5:
                raise DomainError("Review the goal and profile before Set goal.")
            portfolio = self.portfolio(db)
            result = preview(request.plan, portfolio, today().isoformat())
            if not result["calculation"] or result["current"] is None:
                raise DomainError(
                    "A future deadline and priced assigned assets are needed to set this goal."
                )
            if result["warnings"] and not request.acknowledge_stale:
                raise DomainError(
                    "Review and acknowledge the last-known prices before setting the goal."
                )
            if not request.plan.assignments and decimal(request.plan.cash) == 0:
                raise DomainError("Assign some observed units or known cash to this goal.")
            self.check_reservations(db, request.plan, portfolio)
            root = request.plan.root_id or uid()
            prior = [g for g in self.desk.goals(db) if g.root_id == root]
            if request.plan.root_id and not prior:
                raise DomainError("The goal being revised does not belong to this book.")
            snapshot_id = uid()
            self.snapshot(
                db,
                snapshot_id,
                "goal_approval",
                {
                    "portfolio": portfolio,
                    "profile": request.profile.model_dump(),
                    "plan": request.plan.model_dump(),
                    "preview": result,
                },
            )
            goal = c.Goal(
                id=uid(),
                root_id=root,
                version=len(prior) + 1,
                created_at=now(),
                approved_at=now(),
                title=request.plan.title,
                target=request.plan.target,
                target_date=request.plan.target_date,
                monthly=request.plan.monthly,
                annual_return=request.plan.annual_return,
                inflation="0",
                assignments=request.plan.assignments,
                assigned_cash=request.plan.cash,
                approval_snapshot_id=snapshot_id,
                scope="Explicit assigned units and cash; not broker segregation",
                as_of=today().isoformat(),
                calculation=c.GoalCalculation.model_validate(result["calculation"]),
                valuation=c.Figure.model_validate(
                    figure(
                        decimal(result["current"]),
                        today().isoformat(),
                        status="stale" if result["warnings"] else "supported",
                        method="kosh-unit-reservation-1",
                        sources=[snapshot_id],
                    )
                ),
            )
            db.execute(
                "INSERT INTO goal_versions VALUES(?,?,?,?,?,?)",
                (
                    goal.id,
                    root,
                    goal.version,
                    goal.created_at,
                    goal.approved_at,
                    encode(goal.model_dump()),
                ),
            )
            db.execute(
                "INSERT INTO profile_versions VALUES(?,?,?,?)",
                (uid(), now(), goal.id, encode(request.profile.model_dump())),
            )
            db.execute(
                "INSERT INTO companion_approvals VALUES(?,?,?)",
                (request.request_id, goal.id, request_hash),
            )
            state.complete, state.goal_id, state.profile = True, goal.id, request.profile
            state.draft = request.plan.model_copy(update={"root_id": root})
            self.write(db, state)
            return goal.id

    def check_reservations(
        self, db: sqlite3.Connection, plan: Plan, portfolio: dict[str, Any]
    ) -> None:
        units = {key: decimal(value, nonnegative=True) for key, value in plan.assignments.items()}
        cash = decimal(plan.cash, nonnegative=True)
        available = {h["instrument"]: decimal(h["quantity"]) for h in portfolio["holdings"]}
        for other in self.current_goals(db):
            if other.root_id == plan.root_id:
                continue
            if other.assignments is None:
                raise DomainError(
                    "An older whole-book goal needs explicit asset assignment before another goal."
                )
            for key, value in other.assignments.items():
                units[key] = units.get(key, Decimal(0)) + decimal(value)
            cash += decimal(other.assigned_cash)
        if any(value > available.get(key, Decimal(0)) for key, value in units.items()):
            raise DomainError(
                "These units are already assigned to another active goal, or exceed holdings."
            )
        known = portfolio["cash"]["value"]
        if cash and (known is None or cash > decimal(known)):
            raise DomainError("Assigned cash across goals exceeds known cash.")

    def snapshot(self, db: sqlite3.Connection, identity: str, kind: str, payload: Any) -> None:
        db.execute(
            "INSERT INTO companion_snapshots VALUES(?,?,?,?)",
            (identity, kind, now(), encode(payload)),
        )

    def run(self, db: sqlite3.Connection, identity: str | None) -> dict[str, Any] | None:
        """One strategy test with its frozen inputs and full result."""
        row = db.execute("SELECT * FROM companion_runs WHERE id=?", (identity,)).fetchone()
        return row and {
            "id": row["id"],
            "status": row["status"],
            "created_at": row["created_at"],
            "specification": decode(row["specification"]),
            "result": decode(row["result"]) if row["result"] else None,
            "error": row["error"],
        }

    def runs(self, db: sqlite3.Connection) -> list[dict[str, Any]]:
        """Every strategy test, newest first, each with a short report of its result."""
        return [
            {
                **{key: row[key] for key in ("id", "status", "created_at", "error")},
                "report": self.report(db, row["id"]) if row["status"] == "completed" else None,
            }
            for row in db.execute(
                "SELECT id,status,created_at,error FROM companion_runs ORDER BY rowid DESC"
            ).fetchall()
        ]

    def report(self, db: sqlite3.Connection, identity: str) -> dict[str, Any] | None:
        """A completed test never changes, so its report is worked out once."""
        if identity not in self._reports:
            run = self.run(db, identity)
            if run is None or run["result"] is None:
                return None
            saved = db.execute(
                "SELECT json_extract(payload,'$.name') FROM companion_snapshots "
                "WHERE kind='strategy' AND id=?",
                (run["specification"].get("strategy_id"),),
            ).fetchone()
            try:
                summary = strategy_report.report(
                    run["specification"], run["result"], saved and saved[0]
                )
            except (DomainError, LookupError, TypeError, ValueError, ArithmeticError):
                # A result stored by an older engine must not stop the whole book from opening.
                return None
            self._reports[identity] = summary.model_dump()
        return self._reports[identity]

    def state(
        self, *, assistant: bool = False, run_id: str | None = None, scenario_id: str | None = None
    ) -> dict[str, Any]:
        """Assistant snapshots exclude journals and unrelated historical results."""
        with self.store.transaction() as db:
            state = self.setup(db)
            portfolio = self.portfolio(db)
            records = self.observations(db)
            goals = self.desk.goals(db)
            active = next((g for g in goals if g.id == state.goal_id), None)
            if not active and state.mode == "existing":
                active = next((g for g in goals if g.approved_at), None)
            plan = (
                Plan(
                    title=active.title,
                    target=active.target,
                    target_date=active.target_date,
                    monthly=active.monthly,
                    annual_return=active.annual_return,
                    assignments=active.assignments or {},
                    cash=active.assigned_cash,
                    root_id=active.root_id,
                )
                if active
                else state.draft
            )
            goal_status = None
            if active and active.assignments is not None:
                try:
                    goal_status = preview(plan, portfolio, today().isoformat())
                except DomainError as exc:
                    goal_status = {
                        "state": "needs_review",
                        "warnings": [str(exc)],
                        "points": [],
                        "current": None,
                        "calculation": None,
                        "gap": None,
                    }
            activity = [
                {
                    "kind": o.kind,
                    "amount": o.amount,
                    "fee": o.fee,
                    "instrument": o.instrument,
                    "date": book_date(o.provenance.effective_at),
                    "source": o.provenance.source_id,
                }
                for o in records
                if o.kind in {"deposit", "withdrawal", "buy", "sell", "fee", "distribution"}
            ]
            if not records:
                activity = [
                    {
                        "kind": f.type,
                        "amount": f.amount,
                        "fee": f.fee,
                        "instrument": f.instrument,
                        "date": f.date,
                        "source": f.source,
                    }
                    for f in self.desk.facts(db)
                    if f.type not in {"opening_cash", "opening_holding"}
                ]
            deposits = [o for o in records if o.kind == "deposit"]
            pattern = None
            if len(deposits) >= 3:
                pattern = {
                    "value": "regular" if len({o.amount for o in deposits}) == 1 else "irregular",
                    "evidence": [o.provenance.original_id for o in deposits],
                    "reason": (
                        "Observed external deposits; this does not establish affordability"
                        " or risk tolerance."
                    ),
                }
            parts = [
                {
                    "instrument": h["instrument"],
                    "name": h["name"],
                    "value": h["market_value"]["value"],
                    "status": h["market_value"]["status"],
                    "as_of": h["mark"]["as_of"],
                }
                for h in portfolio["holdings"]
            ]
            parts.append(
                {
                    "instrument": "Cash",
                    "name": "Cash",
                    "value": portfolio["cash"]["value"],
                    "status": portfolio["cash"]["status"],
                    "as_of": portfolio["cash"]["as_of"],
                }
            )
            denominator = portfolio["equity"]["value"]
            for part in parts:
                part["share_pct"] = (
                    money(decimal(part["value"]) / decimal(denominator) * 100)
                    if (
                        part["value"] is not None
                        and denominator is not None
                        and decimal(denominator) > 0
                    )
                    else None
                )
            return {
                "allocation": parts,
                "portfolio_version": hashlib.sha256(encode(portfolio).encode()).hexdigest(),
                "setup": state.model_dump(),
                "portfolio": portfolio,
                "sources": self.sources(db),
                "goals": [g.model_dump() for g in goals],
                "active_goal": active.model_dump() if active else None,
                "goal_status": goal_status,
                "plan": plan.model_dump(),
                "activity": activity,
                "pattern": pattern,
                "schedules": [asdict(o) for o in records if o.kind == "sip"],
                "provider": provider_status(),
                "names": verified_names(),
                "sample": state.mode == "sample",
                "has_legacy": bool(self.desk.facts(db)),
                "profiles": [
                    {"id": r["id"], "created_at": r["created_at"], "profile": decode(r["payload"])}
                    for r in db.execute("SELECT * FROM profile_versions ORDER BY rowid DESC")
                ],
                "scenarios": [
                    {"id": r["id"], "created_at": r["created_at"], **decode(r["payload"])}
                    for r in db.execute(
                        "SELECT * FROM companion_snapshots WHERE kind='scenario' AND id=?"
                        if assistant
                        else "SELECT * FROM companion_snapshots WHERE kind='scenario' "
                        "ORDER BY rowid DESC",
                        (scenario_id,) if assistant else (),
                    )
                ],
                # A list of short reports, or for the assistant the one full test it asked about.
                "runs": [run for run in [self.run(db, run_id)] if run]
                if assistant
                else self.runs(db),
                "journal": []
                if assistant
                else [
                    {"id": r["id"], "created_at": r["created_at"], **decode(r["payload"])}
                    for r in db.execute(
                        "SELECT * FROM companion_snapshots WHERE kind='journal' "
                        "ORDER BY created_at DESC, id DESC"
                    )
                ],
                "as_of": today().isoformat(),
            }

    def scenario(
        self,
        plan: Plan,
        weights: dict[str, str],
        kind: str = "goal",
        *,
        compare_saved: bool = False,
        expected_state: dict[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with closing(self.store.connect()) as db:
            db.execute("BEGIN")
            if expected_revision is not None:
                self.check(self.setup(db), expected_revision)
            portfolio = self.portfolio(db)
            as_of = today().isoformat()
            if expected_state is not None:
                self.check(self.setup(db), expected_state["setup"]["revision"])
                if as_of != expected_state["as_of"] or portfolio != expected_state["portfolio"]:
                    raise DomainError(
                        "Portfolio data changed. Review the current exploration again."
                    )
            if kind == "allocation":
                return {
                    "target_date": None,
                    "current": portfolio["equity"]["value"],
                    "calculation": None,
                    "gap": None,
                    "points": [],
                    "state": "ready",
                    "warnings": ["Allocation-only comparison; no goal or return path was assumed."],
                    "allocation": allocation_comparison(weights, portfolio),
                }
            result = preview(plan, portfolio, as_of)
            result["allocation"] = allocation_comparison(weights, portfolio)
            if compare_saved:
                result["saved_delta"] = None
                setup = self.setup(db)
                approved = self.current_goals(db)
                goal = next((g for g in approved if g.id == setup.goal_id), None)
                if goal is None and setup.mode == "existing":
                    goal = next(iter(approved), None)
                if goal and goal.assignments is None:
                    result["warnings"].append(
                        "A legacy whole-book goal has no recorded unit assignments for comparison."
                    )
                elif goal:
                    saved = Plan(
                        title=goal.title,
                        target=goal.target,
                        target_date=plan.target_date,
                        monthly=goal.monthly,
                        annual_return=goal.annual_return,
                        assignments=goal.assignments or {},
                        cash=goal.assigned_cash,
                    )
                    try:
                        baseline = preview(saved, portfolio, as_of)
                    except DomainError:
                        result["warnings"].append(
                            "The saved assignments cannot be valued for comparison."
                        )
                    else:
                        result["saved_path"] = baseline["points"]
                        result["saved_gap"] = baseline["gap"]
                        left = (baseline["calculation"] or {}).get("scenario_value")
                        right = (result["calculation"] or {}).get("scenario_value")
                        if left is not None and right is not None:
                            result["saved_delta"] = money(decimal(right) - decimal(left))
            return result
