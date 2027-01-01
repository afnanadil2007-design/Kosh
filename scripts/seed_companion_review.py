"""Create a NEW synthetic companion review book; refuses any existing directory."""

import argparse
import csv
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from kosh.companion_contracts import GoalApproval, Plan, Profile, SetupUpdate, SourceImport  # noqa: E402
from kosh.companion_service import CompanionService  # noqa: E402
from kosh.desk import DeskService  # noqa: E402
from kosh.portfolio_research import combined_demo_articles, install_combined_demo_articles  # noqa: E402
from kosh.sources import CSV_FIELDS  # noqa: E402
from kosh.storage import SQLiteStore  # noqa: E402


def performance_source() -> SourceImport:
    """A closed fictional account with a 10% rise and a 5% fall between transfers."""
    csv_text = io.StringIO()
    writer = csv.DictWriter(csv_text, fieldnames=CSV_FIELDS)
    writer.writeheader()

    def row(day: str, kind: str, **values: str) -> None:
        writer.writerow(
            {
                "version": "kosh-observation-v1",
                "account_id": "practice",
                "original_id": f"{day}-{kind}-{values.get('instrument', '')}",
                "kind": kind,
                "effective_at": day,
                "currency": "INR",
                **values,
            }
        )

    for day, price, cash in (
        ("2026-09-30", "800", "10000"),
        ("2026-10-15", "900", "30000"),
        ("2026-10-27", "835", "25000"),
    ):
        row(day, "holding", instrument="KOSH-EQUITY", quantity="100", price=price)
        row(day, "holding", instrument="KOSH-GOLD", quantity="20", price="500")
        row(day, "cash", amount=cash)
    row("2026-10-15", "deposit", amount="20000")
    row("2026-10-27", "withdrawal", amount="5000")
    return SourceImport(
        text=csv_text.getvalue(),
        provider="kosh-sample",
        source_id="Fictional history · closing prices and transfers",
        account_id="practice",
        captured_at="2026-10-27T16:00:00Z",
    )


def seed(directory: Path, *, news_cache: Path | None = None, performance: bool = False) -> None:
    if directory.exists():
        raise SystemExit("Refusing an existing directory. Choose a new synthetic review path.")
    if performance and news_cache:
        raise SystemExit("Choose one fictional book type at a time.")
    articles = combined_demo_articles(news_cache) if news_cache else []
    companion = CompanionService(DeskService(SQLiteStore(directory)))
    state = companion.state()
    if performance:
        batch = companion.stage(performance_source(), sample=True)
        companion.approve_source(batch["id"], True, confirm_complete_closes=True)
    else:
        companion.sample("combined" if news_cache else "regular", state["setup"]["revision"])
    if articles:
        install_combined_demo_articles(companion, articles)
    state = companion.state()
    profile = Profile(
        purpose="education",
        pattern="unsure" if performance else "confirmed",
        contribution="unsure" if performance else "regular",
        liquidity="separate",
        note="Scripted synthetic review; not personal preferences.",
    )
    for step in (3, 4, 5):
        plan = (
            Plan(assignments={"KOSH-EQUITY": "100"})
            if performance
            else Plan.model_validate(state["setup"]["draft"])
        )
        plan.title = "Education fund · sample"
        companion.update_setup(
            SetupUpdate(
                expected_revision=state["setup"]["revision"], step=step, profile=profile, draft=plan
            )
        )
        state = companion.state()
    companion.approve_goal(
        GoalApproval(
            expected_revision=state["setup"]["revision"],
            profile=profile,
            plan=plan,
            acknowledge_stale=True,
            request_id="synthetic-review-seed-v1",
        )
    )
    print(f"Created synthetic review book: {directory.resolve()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--combined-news-cache", type=Path, help="Previously verified Infosys metadata"
    )
    parser.add_argument(
        "--performance",
        action="store_true",
        help="Confirmed fictional closing balances and external flows",
    )
    options = parser.parse_args()
    seed(options.directory, news_cache=options.combined_news_cache, performance=options.performance)
