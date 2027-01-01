"""Source contracts use authored rows and no network or personal account data."""

import csv
import io
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import pytest
from kosh.common import DomainError
from kosh.sources import (
    CSV_FIELDS,
    INDMONEY,
    AuthorizationAttempt,
    TokenLease,
    canonical_csv_template,
    consume_callback,
    merge_observations,
    observation_from_dict,
    parse_observation_csv,
    prepare_authorization,
    provider_status,
)

CAPTURE = "2026-10-27T12:00:00+00:00"
NOW = datetime(2026, 10, 27, 12, tzinfo=UTC)


def parse(text: str | None = None, **overrides: object):
    options = {
        "provider": "synthetic",
        "source_id": "sample-csv",
        "captured_at": CAPTURE,
        "import_batch": "sample-batch",
        "sample": True,
        "today": date(2026, 10, 27),
    }
    options.update(overrides)
    return parse_observation_csv(text or canonical_csv_template(sample=True), **options)


def csv_rows(rows: list[dict[str, str]]) -> str:
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                "version": "kosh-observation-v1",
                "account_id": "sample-account",
                "effective_at": "2026-10-26",
                "currency": "INR",
                **row,
            }
        )
    return stream.getvalue()


def test_snapshot_does_not_become_trade_or_deposit_and_unknown_basis_stays_unknown():
    batch = parse()
    holding, cash = batch.observations
    assert holding.kind == "holding" and holding.amount is None and holding.basis is None
    assert cash.kind == "cash" and cash.amount == "25000"
    assert not batch.coverage[0].complete_history
    assert batch.coverage[0].kinds == ("cash", "holding")
    assert holding.provenance.original_id == "holding-1"
    assert holding.provenance.captured_at == CAPTURE
    assert len(holding.provenance.row_hash) == len(batch.source_hash) == 64
    assert observation_from_dict(asdict(holding)) == holding


def test_repeat_import_does_not_add_and_changed_identity_becomes_conflict():
    old = parse()
    repeat = parse(import_batch="another-batch")
    merged = merge_observations(old.observations, repeat.observations)
    assert not merged.additions and len(merged.duplicates) == 2 and not merged.conflicts
    changed = parse(canonical_csv_template(sample=True).replace(",100,", ",101,"))
    result = merge_observations(old.observations, changed.observations)
    assert len(result.conflicts) == 1 and len(result.duplicates) == 1
    assert result.conflicts[0].existing.quantity == "100"
    assert result.conflicts[0].incoming.quantity == "101"


def test_overlap_only_uses_original_identity_and_account_never_similar_amounts():
    base = parse()
    api_same = parse(source_id="provider-api")
    assert len(merge_observations(base.observations, api_same.observations).duplicates) == 2
    another_account = parse(
        canonical_csv_template(sample=True).replace("sample-account", "second-account")
    )
    assert len(merge_observations(base.observations, another_account.observations).additions) == 2
    another_provider = parse(provider="other-provider")
    assert len(merge_observations(base.observations, another_provider.observations).additions) == 2
    weak_text = canonical_csv_template(sample=True).replace("holding-1", "").replace("cash-1", "")
    weak = parse(weak_text)
    weak_other = parse(weak_text, source_id="another-file")
    assert len(merge_observations(weak.observations, weak_other.observations).additions) == 2
    assert any("have no ID of their own" in warning for warning in weak.warnings)


def test_trade_cash_charges_and_non_inr_remain_separate_observations():
    batch = parse(
        csv_rows(
            [
                {"original_id": "dep", "kind": "deposit", "amount": "1000"},
                {
                    "original_id": "buy",
                    "kind": "buy",
                    "instrument": "KOSH-EQUITY",
                    "quantity": "2",
                    "amount": "500",
                    "fee": "5",
                },
                {
                    "original_id": "sell",
                    "kind": "sell",
                    "instrument": "KOSH-EQUITY",
                    "quantity": "1",
                    "amount": "300",
                    "fee": "3",
                },
                {"original_id": "cash-usd", "kind": "cash", "amount": "12", "currency": "USD"},
            ]
        )
    )
    rows = {o.kind: o for o in batch.observations}
    buy, sell = rows["buy"], rows["sell"]
    cash_after = Decimal("1000") - Decimal(buy.amount) - Decimal(buy.fee)
    cash_after += Decimal(sell.amount) - Decimal(sell.fee)
    assert cash_after == Decimal("792")
    assert len(batch.observations) == 4
    assert batch.coverage[0].currencies == ("INR", "USD")
    assert any("exchange rate" in warning for warning in batch.warnings)


def test_missing_charges_and_positions_expose_partial_scope():
    batch = parse(
        csv_rows(
            [
                {"kind": "buy", "instrument": "KOSH-EQUITY", "quantity": "2", "amount": "500"},
                {"kind": "position", "instrument": "KOSH-EQUITY", "quantity": "3"},
            ]
        )
    )
    assert batch.observations[0].fee is None
    assert any("what they cost in fees" in warning for warning in batch.warnings)
    assert any("kept apart from the holdings" in warning for warning in batch.warnings)


def test_real_isins_do_not_alias_sample_and_schema_alone_is_not_broker_support():
    assert canonical_csv_template() == ",".join(CSV_FIELDS) + "\n"
    with pytest.raises(DomainError, match="valid Indian ISIN"):
        parse(sample=False)
    text = canonical_csv_template(sample=True).replace("KOSH-EQUITY", "ISIN:INE009A01021")
    real = parse(text, sample=False)
    assert real.observations[0].instrument == "ISIN:INE009A01021"
    with pytest.raises(DomainError, match="Sample sources"):
        parse(text)
    with pytest.raises(DomainError, match="valid Indian ISIN"):
        parse(text.replace("INE009A01021", "INE009A01022"), sample=False)


@pytest.mark.parametrize(
    "row, message",
    [
        ({"kind": "cash", "amount": "NaN"}, "finite"),
        ({"kind": "cash", "amount": "-1"}, "positive"),
        ({"kind": "cash", "amount": "1.123456789"}, "eight"),
        ({"kind": "cash", "amount": "1", "currency": "inr"}, "currency"),
        ({"kind": "cash", "amount": "1", "effective_at": "2026-10-28"}, "after capture"),
        ({"kind": "cash", "amount": "1", "effective_at": "2026-10-27T13:00:00Z"}, "after capture"),
        ({"kind": "cash", "amount": "1", "effective_at": "2026-10-26T00:00:00"}, "timezone"),
        (
            {"kind": "holding", "instrument": "KOSH-EQUITY", "quantity": "1", "amount": "2"},
            "snapshots",
        ),
        ({"kind": "quote", "instrument": "KOSH-EQUITY", "price": "0"}, "positive"),
        (
            {"kind": "buy", "instrument": "KOSH-EQUITY", "quantity": "0", "amount": "1"},
            "positive units",
        ),
        ({"kind": "deposit", "amount": "1", "quantity": "1"}, "holding units"),
        ({"kind": "trade_magic", "amount": "1"}, "unsupported"),
    ],
)
def test_malformed_values_are_rejected_without_exposing_rows(row, message):
    with pytest.raises(DomainError, match=message):
        parse(csv_rows([row]))


def test_a_record_dated_today_is_accepted_just_after_midnight_in_india():
    # 01:30 on 28 October in India is still 27 October in UTC.
    text = canonical_csv_template(sample=True).replace("2026-10-26", "2026-10-28")
    early = {"captured_at": "2026-10-27T20:00:00Z", "today": date(2026, 10, 27)}
    dated = parse(text, **early)
    assert {o.provenance.effective_at for o in dated.observations} == {"2026-10-28"}
    with pytest.raises(DomainError, match="effective after capture"):
        parse(text.replace("2026-10-28", "2026-10-29"), **early)


def test_parser_bounds_headers_accounts_duplicates_and_future_capture():
    text = canonical_csv_template(sample=True)
    with pytest.raises(DomainError, match="columns"):
        parse(text.replace("original_id", "id"))
    with pytest.raises(DomainError, match="500 KB"):
        parse("a" * 500_001)
    with pytest.raises(DomainError, match="future"):
        parse(captured_at="2026-10-28T00:00:00Z")
    with pytest.raises(DomainError, match="calls this account “sample-account”"):
        parse(account_id="wrong-account")
    conflict = text + text.splitlines()[1].replace(",100,", ",102,") + "\n"
    with pytest.raises(DomainError, match="conflicting"):
        parse(conflict)
    duplicate = parse(text + text.splitlines()[1] + "\n")
    assert len(duplicate.observations) == 2
    with pytest.raises(DomainError, match="2,000"):
        parse(
            csv_rows(
                [{"original_id": f"c-{i}", "kind": "cash", "amount": "1"} for i in range(2001)]
            )
        )


def test_provider_discovery_contract_never_claims_connected_or_starts_auth():
    status = provider_status()
    assert not status["available"] and INDMONEY.provider_read_only
    assert "registration" in str(status["reason"])
    with pytest.raises(DomainError, match="unavailable"):
        prepare_authorization(
            book_id="book", client_id="client", redirect_uri="http://127.0.0.1/cb", now=NOW
        )


def authorization() -> tuple[str, AuthorizationAttempt]:
    return prepare_authorization(
        book_id="book",
        client_id="synthetic-client",
        redirect_uri="http://127.0.0.1:5180/oauth/cb",
        now=NOW,
        registration_verified=True,
    )


def test_pending_authorization_pkce_state_book_issuer_redirect_and_replay():
    url, attempt = authorization()
    query = parse_qs(urlparse(url).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["resource"] == [INDMONEY.resource]
    assert query["scope"] == ["portfolio:read market:read"]
    assert "verifier" not in url and attempt.verifier not in repr(attempt)
    params = {
        "state": attempt.state,
        "book_id": "book",
        "redirect_uri": attempt.redirect_uri,
        "issuer": INDMONEY.issuer,
        "now": NOW,
    }
    for field, value in [
        ("state", "bad"),
        ("book_id", "other"),
        ("issuer", "https://evil.test"),
        ("redirect_uri", "http://127.0.0.1:9999/cb"),
    ]:
        with pytest.raises(DomainError, match="does not match"):
            consume_callback(attempt, **{**params, field: value})
    consume_callback(attempt, **params)
    with pytest.raises(DomainError, match="already used"):
        consume_callback(attempt, **params)
    with pytest.raises(DomainError, match="expired"):
        consume_callback(
            replace(attempt, consumed=False),
            **{
                **params,
                "now": NOW + timedelta(minutes=11),
            },
        )


@pytest.mark.parametrize(
    "redirect",
    [
        "http://example.com/cb",
        "https://user:pass@kosh.test/cb",
        "https://kosh.test/cb?token=x",
        "https://kosh.test/cb#x",
    ],
)
def test_callback_origin_restrictions(redirect):
    with pytest.raises(DomainError):
        prepare_authorization(
            book_id="book",
            client_id="client",
            redirect_uri=redirect,
            now=NOW,
            registration_verified=True,
        )


def test_expiry_disconnect_scope_and_book_guard_without_real_tokens():
    lease = TokenLease("book", NOW + timedelta(hours=1), ("portfolio:read",))
    lease.require_read(book_id="book", now=NOW)
    with pytest.raises(DomainError, match="no valid"):
        lease.require_read(book_id="other", now=NOW)
    with pytest.raises(DomainError, match="expired"):
        lease.require_read(book_id="book", now=NOW + timedelta(hours=2))
    with pytest.raises(DomainError, match="unverified permissions"):
        replace(lease, granted_scopes=("trade:write",)).require_read(book_id="book", now=NOW)
    with pytest.raises(DomainError, match="required read scope"):
        replace(lease, granted_scopes=("market:read",)).require_read(book_id="book", now=NOW)
    lease.disconnect()
    with pytest.raises(DomainError, match="disconnected"):
        lease.require_read(book_id="book", now=NOW)
