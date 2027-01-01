"""SQLite persistence adapter. Finance modules do not import this module."""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

MIGRATIONS = [
    """
    CREATE TABLE import_batches(id TEXT PRIMARY KEY, source_hash TEXT UNIQUE NOT NULL,
      snapshot_hash TEXT NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL,
      acknowledgments TEXT NOT NULL DEFAULT '{}', payload TEXT NOT NULL);
    CREATE TABLE ledger_entries(sequence INTEGER PRIMARY KEY AUTOINCREMENT,
      event_id TEXT UNIQUE NOT NULL, batch_id TEXT NOT NULL REFERENCES import_batches(id),
      source_row INTEGER NOT NULL, effective_date TEXT NOT NULL, recorded_at TEXT NOT NULL,
      payload TEXT NOT NULL, UNIQUE(batch_id,source_row));
    CREATE TRIGGER immutable_ledger_update BEFORE UPDATE ON ledger_entries BEGIN
      SELECT RAISE(ABORT,'Approved ledger facts are immutable'); END;
    CREATE TRIGGER immutable_ledger_delete BEFORE DELETE ON ledger_entries BEGIN
      SELECT RAISE(ABORT,'Approved ledger facts are immutable'); END;
    CREATE TABLE goal_versions(id TEXT PRIMARY KEY, root_id TEXT NOT NULL,
      version INTEGER NOT NULL, created_at TEXT NOT NULL, approved_at TEXT,
      payload TEXT NOT NULL, UNIQUE(root_id,version));
    CREATE TABLE research_notes(id TEXT PRIMARY KEY,
      created_at TEXT NOT NULL, payload TEXT NOT NULL);
    CREATE TABLE journal_entries(id TEXT PRIMARY KEY,
      created_at TEXT NOT NULL, payload TEXT NOT NULL);
    CREATE TABLE experiments(id TEXT PRIMARY KEY, created_at TEXT NOT NULL, status TEXT NOT NULL,
      specification TEXT NOT NULL, result TEXT, error TEXT);
    """,
    """
    CREATE TRIGGER immutable_research_update BEFORE UPDATE ON research_notes BEGIN
      SELECT RAISE(ABORT,'Evidence is immutable; create a new note'); END;
    CREATE TRIGGER immutable_research_delete BEFORE DELETE ON research_notes BEGIN
      SELECT RAISE(ABORT,'Evidence is immutable'); END;
    CREATE TRIGGER immutable_journal_update BEFORE UPDATE ON journal_entries BEGIN
      SELECT RAISE(ABORT,'Decisions are immutable; append a follow-up'); END;
    CREATE TRIGGER immutable_journal_delete BEFORE DELETE ON journal_entries BEGIN
      SELECT RAISE(ABORT,'Decisions are immutable'); END;
    """,
    """
    CREATE TABLE review_checkpoints(id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
      sequence INTEGER NOT NULL, dataset_hash TEXT NOT NULL, payload TEXT NOT NULL);
    CREATE TABLE source_documents(id TEXT PRIMARY KEY, source_key TEXT NOT NULL,
      edition TEXT NOT NULL, content_hash TEXT NOT NULL, created_at TEXT NOT NULL,
      payload TEXT NOT NULL, UNIQUE(source_key,edition));
    CREATE TABLE source_tombstones(source_key TEXT NOT NULL, edition TEXT NOT NULL,
      content_hash TEXT NOT NULL, deleted_at TEXT NOT NULL, payload TEXT NOT NULL,
      PRIMARY KEY(source_key,edition));
    CREATE TABLE source_passages(id TEXT PRIMARY KEY,
      document_id TEXT NOT NULL REFERENCES source_documents(id) ON DELETE CASCADE,
      ordinal INTEGER NOT NULL, payload TEXT NOT NULL);
    CREATE VIRTUAL TABLE passage_search USING fts5(passage_id UNINDEXED, text,
      tokenize='unicode61');
    CREATE TABLE research_answers(id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
      payload TEXT NOT NULL);
    CREATE TRIGGER immutable_answers_update BEFORE UPDATE ON research_answers BEGIN
      SELECT RAISE(ABORT,'Research answers are preserved; ask a new question'); END;
    CREATE TRIGGER immutable_answers_delete BEFORE DELETE ON research_answers BEGIN
      SELECT RAISE(ABORT,'Research answers preserve cited evidence'); END;
    """,
    """
    CREATE TABLE workspace_state(id INTEGER PRIMARY KEY CHECK(id=1),
      revision INTEGER NOT NULL, payload TEXT NOT NULL);
    """,
    """
    CREATE TABLE companion_setup(id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
    CREATE TABLE observation_batches(id TEXT PRIMARY KEY, source_hash TEXT NOT NULL,
      source_key TEXT NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL,
      raw_text TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(source_hash,source_key));
    CREATE TABLE account_observations(identity TEXT PRIMARY KEY, batch_id TEXT NOT NULL,
      fingerprint TEXT NOT NULL, payload TEXT NOT NULL);
    CREATE TRIGGER immutable_observations_update BEFORE UPDATE ON account_observations BEGIN
      SELECT RAISE(ABORT,'Source observations are immutable; import a new observation'); END;
    CREATE TRIGGER immutable_observations_delete BEFORE DELETE ON account_observations BEGIN
      SELECT RAISE(ABORT,'Source observations are preserved'); END;
    CREATE TABLE profile_versions(id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
      goal_id TEXT, payload TEXT NOT NULL);
    CREATE TABLE companion_snapshots(id TEXT PRIMARY KEY, kind TEXT NOT NULL,
      created_at TEXT NOT NULL, payload TEXT NOT NULL);
    CREATE TRIGGER immutable_snapshots_update BEFORE UPDATE ON companion_snapshots BEGIN
      SELECT RAISE(ABORT,'Review snapshots are immutable'); END;
    CREATE TRIGGER immutable_snapshots_delete BEFORE DELETE ON companion_snapshots BEGIN
      SELECT RAISE(ABORT,'Review snapshots are preserved'); END;
    CREATE TABLE companion_runs(id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
      created_at TEXT NOT NULL, status TEXT NOT NULL, specification TEXT NOT NULL,
      result TEXT, error TEXT);
    CREATE TABLE companion_answers(id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
      payload TEXT NOT NULL);
    CREATE TABLE companion_datasets(id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
      payload TEXT NOT NULL);
    CREATE TABLE companion_approvals(request_id TEXT PRIMARY KEY,
      goal_id TEXT NOT NULL, request_hash TEXT NOT NULL);
    """,
    """
    CREATE TRIGGER immutable_goal_payload BEFORE UPDATE OF payload ON goal_versions BEGIN
      SELECT RAISE(ABORT,'Goal approval payloads are immutable; append a revision'); END;
    CREATE TRIGGER immutable_goal_delete BEFORE DELETE ON goal_versions BEGIN
      SELECT RAISE(ABORT,'Goal history is preserved'); END;
    CREATE TRIGGER immutable_profile_update BEFORE UPDATE ON profile_versions BEGIN
      SELECT RAISE(ABORT,'Preferences are versioned; append a revision'); END;
    CREATE TRIGGER immutable_profile_delete BEFORE DELETE ON profile_versions BEGIN
      SELECT RAISE(ABORT,'Preference history is preserved'); END;
    CREATE TRIGGER immutable_companion_answers_update BEFORE UPDATE ON companion_answers BEGIN
      SELECT RAISE(ABORT,'Answers retain their provenance'); END;
    CREATE TRIGGER immutable_companion_answers_delete BEFORE DELETE ON companion_answers BEGIN
      SELECT RAISE(ABORT,'Answer history is preserved'); END;
    CREATE TRIGGER immutable_run_configuration
      BEFORE UPDATE OF specification ON companion_runs BEGIN
      SELECT RAISE(ABORT,'Experiment configuration is frozen'); END;
    CREATE TRIGGER completed_run_preserved BEFORE UPDATE ON companion_runs
      WHEN OLD.status IN ('completed','failed','cancelled') BEGIN
      SELECT RAISE(ABORT,'A finished experiment is immutable'); END;
    """,
    """
    CREATE TABLE paper_accounts(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
    CREATE TABLE paper_orders(id TEXT PRIMARY KEY, account_id TEXT NOT NULL
      REFERENCES paper_accounts(id), request_id TEXT UNIQUE NOT NULL,
      request_hash TEXT NOT NULL, status TEXT NOT NULL, filled_quantity TEXT NOT NULL,
      payload TEXT NOT NULL);
    CREATE TABLE paper_fills(id TEXT PRIMARY KEY, order_id TEXT NOT NULL
      REFERENCES paper_orders(id), payload TEXT NOT NULL);
    CREATE TABLE paper_events(id TEXT PRIMARY KEY, payload TEXT NOT NULL,
      delivered INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE paper_jobs(id TEXT PRIMARY KEY, kind TEXT NOT NULL,
      target TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'ready',
      due REAL NOT NULL DEFAULT 0, lease_until REAL NOT NULL DEFAULT 0,
      token TEXT, attempts INTEGER NOT NULL DEFAULT 0, error TEXT);
    CREATE TABLE paper_sim_orders(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
    CREATE TRIGGER immutable_paper_fill_update BEFORE UPDATE ON paper_fills BEGIN
      SELECT RAISE(ABORT,'Paper fills are immutable'); END;
    CREATE TRIGGER immutable_paper_fill_delete BEFORE DELETE ON paper_fills BEGIN
      SELECT RAISE(ABORT,'Paper fill history is preserved'); END;
    CREATE TRIGGER immutable_paper_intent BEFORE UPDATE OF payload ON paper_orders BEGIN
      SELECT RAISE(ABORT,'Paper intent is frozen'); END;
    CREATE TRIGGER immutable_paper_events BEFORE UPDATE OF payload ON paper_events BEGIN
      SELECT RAISE(ABORT,'Paper event evidence is immutable'); END;
    """,
    """
    CREATE TABLE companion_goal_drafts(id INTEGER PRIMARY KEY CHECK(id=1),
      revision INTEGER NOT NULL, base_goal_id TEXT, payload TEXT NOT NULL);
    """,
    """
    CREATE TABLE memory_proposals(id TEXT PRIMARY KEY, base_revision INTEGER NOT NULL,
      created_at TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL);
    CREATE TABLE model_allowances(id TEXT PRIMARY KEY, day TEXT NOT NULL,
      status TEXT NOT NULL, reserved_usd TEXT NOT NULL, reserved_tokens INTEGER NOT NULL,
      calls INTEGER NOT NULL DEFAULT 0, input_tokens INTEGER NOT NULL DEFAULT 0,
      output_tokens INTEGER NOT NULL DEFAULT 0, cost_usd TEXT NOT NULL DEFAULT '0');
    CREATE TABLE portfolio_articles(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
    CREATE TABLE research_refreshes(id TEXT PRIMARY KEY, day TEXT NOT NULL,
      scope TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
      payload TEXT NOT NULL);
    CREATE TRIGGER immutable_article BEFORE UPDATE ON portfolio_articles BEGIN
      SELECT RAISE(ABORT,'Article editions are immutable'); END;
    """,
    """
    CREATE TABLE action_reviews(id TEXT PRIMARY KEY, status TEXT NOT NULL,
      snoozed_until TEXT, reviewed_at TEXT NOT NULL);
    CREATE TABLE explanation_cache(key TEXT PRIMARY KEY, answer_id TEXT NOT NULL,
      created_at TEXT NOT NULL);
    CREATE TABLE memory_erasures(id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
      payload TEXT NOT NULL);
    CREATE TABLE insight_settings(id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL);
    """,
    """
    CREATE TABLE extraction_tasks(id TEXT PRIMARY KEY, state TEXT NOT NULL,
      created_at TEXT NOT NULL, payload TEXT NOT NULL);
    """,
    """
    CREATE TABLE IF NOT EXISTS library_identity(
      id INTEGER PRIMARY KEY CHECK(id=1),scope TEXT NOT NULL);
    INSERT OR IGNORE INTO library_identity VALUES(1,lower(hex(randomblob(16))));
    """,
    """
    CREATE TABLE assistant_jobs(id TEXT PRIMARY KEY,book TEXT NOT NULL,
      question_hash TEXT NOT NULL,state TEXT NOT NULL,created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL);
    CREATE INDEX assistant_jobs_active ON assistant_jobs(book,state);
    """,
    """
    DROP TRIGGER immutable_snapshots_update;
    DROP TRIGGER immutable_snapshots_delete;
    CREATE TRIGGER immutable_snapshots_update BEFORE UPDATE ON companion_snapshots
      WHEN OLD.kind != 'journal' OR NEW.kind NOT IN ('journal','journal_deleted') BEGIN
      SELECT RAISE(ABORT,'Review snapshots are immutable'); END;
    CREATE TRIGGER immutable_snapshots_delete BEFORE DELETE ON companion_snapshots BEGIN
      SELECT RAISE(ABORT,'Review snapshots are preserved'); END;
    """,
    """
    CREATE TABLE conversation_titles(
      book_id TEXT NOT NULL, conversation_id TEXT NOT NULL, title TEXT NOT NULL,
      PRIMARY KEY(book_id, conversation_id));
    """,
]


class SQLiteStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.directory, 0o700)
        self.sources = self.directory / "sources"
        self.sources.mkdir(exist_ok=True, mode=0o700)
        self.path = self.directory / "kosh.sqlite3"
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY)")
            applied = {row[0] for row in db.execute("SELECT version FROM schema_migrations")}
            for index, sql in enumerate(MIGRATIONS, 1):
                if index not in applied:
                    db.executescript(
                        f"BEGIN IMMEDIATE;\n{sql}\n"
                        f"INSERT INTO schema_migrations VALUES ({index});\nCOMMIT;"
                    )
        os.chmod(self.path, 0o600)
        from kosh.memory_erasure import apply_receipts

        apply_receipts(self)
        from kosh.document_erasure import apply

        apply(self)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def retain(self, digest: str, content: str) -> None:
        path = self.sources / f"{digest}.csv"
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as handle:
                handle.write(content)

    def backup(self, destination: Path) -> None:
        """SQLite backup API includes committed WAL pages; files are separately copied."""
        if destination.resolve().is_relative_to(self.directory):
            raise ValueError("Backup destination must be outside the source book.")
        if destination.exists():
            raise ValueError("Backup destination must not already exist.")
        # Reserve the writer while snapshotting files that document deletion may remove.
        with self.transaction():
            destination.mkdir(mode=0o700)
            with (
                closing(self.connect()) as source,
                closing(sqlite3.connect(destination / "kosh.sqlite3")) as target,
            ):
                source.backup(target)
            os.chmod(destination / "kosh.sqlite3", 0o600)
            import shutil

            shutil.copytree(self.sources, destination / "sources")
            from kosh.document_erasure import initialize, scope

            with closing(self.connect()) as db:
                has_documents = db.execute("SELECT 1 FROM source_documents").fetchone()
                has_deleted_documents = db.execute("SELECT 1 FROM source_tombstones").fetchone()
            if has_documents or has_deleted_documents:
                initialize(self)
                (destination / ".requires-document-policy").write_text(scope(self))
            from kosh.memory_erasure import receipt_directory

            with closing(self.connect()) as db:
                setup = db.execute("SELECT payload FROM companion_setup WHERE id=1").fetchone()
            if setup:
                receipts = receipt_directory(self, decode(setup[0])["book_id"])
                if receipts.exists():
                    shutil.copytree(receipts, destination / ".erasure-policy", dirs_exist_ok=True)


def encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def decode(value: str) -> Any:
    return json.loads(value)
