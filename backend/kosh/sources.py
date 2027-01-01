"""Canonical source observations and the unconnected read-only broker contract.

Observations describe what a source reported. They are not ledger postings: a refreshed
holding, position or cash snapshot must never manufacture a purchase or deposit.
"""

import base64
import csv
import hashlib
import io
import json
import re
import secrets
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode, urlparse

from kosh.common import DomainError, book_date, day, decimal, format_inr, long_date
from kosh.instruments import short_name, supported_identity

SCHEMA_VERSION = "kosh-observation-v1"
# Records someone typed themselves, rather than read from a file.
TYPED = "manual-entry"
CSV_FIELDS = (
    "version",
    "original_id",
    "account_id",
    "effective_at",
    "kind",
    "instrument",
    "quantity",
    "amount",
    "fee",
    "currency",
    "basis",
    "price",
)
MAX_BYTES = 500_000
MAX_ROWS = 2_000
KINDS = frozenset(
    {
        "holding",
        "position",
        "cash",
        "quote",
        "deposit",
        "withdrawal",
        "buy",
        "sell",
        "fee",
        "distribution",
        "sip",
    }
)
ObservationKind = Literal[
    "holding",
    "position",
    "cash",
    "quote",
    "deposit",
    "withdrawal",
    "buy",
    "sell",
    "fee",
    "distribution",
    "sip",
]


def _timestamp(value: str, label: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise DomainError(f"{label} must be an ISO timestamp with timezone.") from exc
    if result.tzinfo is None:
        raise DomainError(f"{label} must include a timezone.")
    return result.astimezone(UTC)


def _effective(value: str, captured: datetime) -> str:
    if len(value) == 10:
        when = day(value)
        # A plain date is a day in the book, which starts five and a half hours before UTC's.
        if when.isoformat() > book_date(captured.isoformat()):
            raise DomainError("An observation cannot be effective after capture.")
        return when.isoformat()
    instant = _timestamp(value, "Effective time")
    if instant > captured:
        raise DomainError("An observation cannot be effective after capture.")
    return instant.isoformat()


def _label(value: str, label: str, *, optional: bool = False) -> str:
    result = value.strip()
    if (not result and not optional) or len(result) > 160 or any(ord(c) < 32 for c in result):
        raise DomainError(f"{label} must be a short, plain identifier.")
    return result


def _optional_number(value: str) -> str | None:
    return format(decimal(value, nonnegative=True), "f") if value else None


@dataclass(frozen=True)
class ObservationProvenance:
    provider: str
    source_id: str
    account_id: str
    captured_at: str
    effective_at: str
    import_batch: str
    original_id: str | None
    source_hash: str
    row_hash: str
    rights: str
    identity_strength: Literal["source_record", "content_only"]


@dataclass(frozen=True)
class Observation:
    kind: str
    instrument: str | None
    quantity: str | None
    amount: str | None
    fee: str | None
    currency: str
    basis: str | None
    price: str | None
    provenance: ObservationProvenance

    @property
    def identity(self) -> str:
        p = self.provenance
        # Cross-source overlap requires the same claimed provider account and original
        # source record. Similar dates/amounts never establish record identity.
        key = [p.provider, p.account_id, self.kind, p.original_id or p.row_hash]
        return hashlib.sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()

    @property
    def payload_hash(self) -> str:
        content = {
            "kind": self.kind,
            "instrument": self.instrument,
            "quantity": self.quantity,
            "amount": self.amount,
            "fee": self.fee,
            "currency": self.currency,
            "basis": self.basis,
            "price": self.price,
            "effective_at": self.provenance.effective_at,
        }
        return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class ObservationCoverage:
    account_id: str
    kinds: tuple[str, ...]
    first_effective_at: str
    last_effective_at: str
    currencies: tuple[str, ...]
    complete_history: bool = False
    note: str = "Rows do not establish complete transaction or cash-flow coverage."


@dataclass(frozen=True)
class ObservationBatch:
    id: str
    source_hash: str
    observations: tuple[Observation, ...]
    coverage: tuple[ObservationCoverage, ...]
    warnings: tuple[str, ...]
    parser_version: str = SCHEMA_VERSION


@dataclass(frozen=True)
class ObservationConflict:
    identity: str
    existing: Observation
    incoming: Observation
    reason: str = "The same source record identity reports different values; review is required."


@dataclass(frozen=True)
class ObservationMerge:
    additions: tuple[Observation, ...]
    duplicates: tuple[Observation, ...]
    conflicts: tuple[ObservationConflict, ...]


def parse_observation_csv(
    text: str,
    *,
    provider: str,
    source_id: str,
    captured_at: str,
    import_batch: str,
    account_id: str | None = None,
    rights: str = "user-supplied",
    sample: bool = False,
    combined_demo: bool = False,
    today: date | None = None,
) -> ObservationBatch:
    """Parse the published canonical CSV; no broker-specific layout is implied.

    Blank numbers remain unknown. Only INR can currently enter the financial ledger;
    other ISO currency observations are retained for a visibly unsupported FX state.
    """
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_BYTES or "\x00" in text:
        raise DomainError("Use a UTF-8 CSV no larger than 500 KB, without NUL bytes.")
    captured = _timestamp(captured_at, "Capture time")
    if captured.date() > (today or datetime.now(UTC).date()):
        raise DomainError("Capture time cannot be in the future.")
    provider = _label(provider, "Provider")
    source_id = _label(source_id, "Source")
    import_batch = _label(import_batch, "Import batch")
    rights = _label(rights, "Usage rights")
    supplied_account = _label(account_id, "Account") if account_id else None
    source_hash = hashlib.sha256(text.encode()).hexdigest()
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), strict=True)
    if reader.fieldnames != list(CSV_FIELDS):
        raise DomainError(
            "The columns don’t match Kosh’s template. Download it and copy your values in."
        )
    observations: list[Observation] = []
    warnings: set[str] = set()
    try:
        for index, raw in enumerate(reader, 2):
            if len(observations) >= MAX_ROWS:
                raise DomainError("One source import supports at most 2,000 rows.")
            if None in raw or any(value is None for value in raw.values()):
                raise DomainError(f"Row {index} has the wrong number of columns.")
            row = {key: value.strip() for key, value in raw.items()}
            if row["version"] != SCHEMA_VERSION:
                raise DomainError(f"Row {index} uses an unsupported schema version.")
            kind = row["kind"]
            if kind not in KINDS:
                raise DomainError(f"Row {index} has an unsupported observation kind.")
            row_account = _label(row["account_id"], "Account", optional=True) or supplied_account
            if not row_account:
                raise DomainError(f"Row {index} needs an account alias.")
            if supplied_account and row_account != supplied_account:
                raise DomainError(
                    f"The file calls this account “{row_account}”. Use the same nickname here."
                )
            original = _label(row["original_id"], "Original record", optional=True) or None
            effective = _effective(row["effective_at"], captured)
            currency = row["currency"]
            if not re.fullmatch(r"[A-Z]{3}", currency):
                raise DomainError(f"Row {index} needs a three-letter uppercase currency.")
            instrument = row["instrument"] or None
            if instrument:
                if sample:
                    if not re.fullmatch(r"KOSH-[A-Z0-9-]{1,64}", instrument) and not (
                        combined_demo and instrument == "ISIN:INE009A01021"
                    ):
                        raise DomainError(
                            "Sample sources support only the KOSH- instrument namespace."
                        )
                elif not instrument.startswith("ISIN:") or not supported_identity(instrument):
                    raise DomainError(
                        "Real sources require a valid Indian ISIN; sample aliases are separate."
                    )
            quantity, amount, fee, basis, price = (
                _optional_number(row[key])
                for key in ("quantity", "amount", "fee", "basis", "price")
            )
            if kind in {"holding", "position", "buy", "sell", "quote"} and not instrument:
                raise DomainError(f"Row {index} requires an instrument identity.")
            if kind in {"holding", "position", "buy", "sell"} and quantity is None:
                raise DomainError(f"Row {index} requires a quantity.")
            if kind in {"buy", "sell"} and (decimal(quantity or "0") <= 0 or amount is None):
                raise DomainError(
                    f"Row {index} requires positive units and a nonnegative gross amount."
                )
            if kind in {"cash", "deposit", "withdrawal", "fee", "distribution", "sip"}:
                if amount is None:
                    raise DomainError(f"Row {index} requires an amount.")
                if kind != "sip" and (instrument or quantity is not None):
                    raise DomainError(f"Row {index} cash activity cannot contain holding units.")
            if kind == "quote" and (price is None or quantity is not None or amount is not None):
                raise DomainError(f"Row {index} quote requires a price and no units or amount.")
            if price is not None and decimal(price) <= 0:
                raise DomainError(f"Row {index} prices must be positive.")
            if kind in {"holding", "position"} and amount is not None:
                raise DomainError(
                    "Holding snapshots use quantity, optional basis and price; not cash amount."
                )
            if kind not in {"buy", "sell", "distribution"} and fee not in {None, "0"}:
                if decimal(fee) != 0:
                    raise DomainError(
                        f"Row {index} charges belong on a trade or a separate fee observation."
                    )
            if currency != "INR":
                warnings.add(
                    "Amounts in other currencies are kept but left out of your total. Kosh has no "
                    "exchange rate for them."
                )
            if not original:
                warnings.add(
                    "Some records have no ID of their own, so Kosh can’t tell whether another file "
                    "repeats them."
                )
            if kind in {"buy", "sell"} and fee is None:
                warnings.add(
                    "Some trades don’t say what they cost in fees, so the cash they used can’t be "
                    "worked out."
                )
            if kind == "position":
                warnings.add(
                    "Open broker positions are kept apart from the holdings in your demat account."
                )
            row_hash = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
            provenance = ObservationProvenance(
                provider,
                source_id,
                row_account,
                captured.isoformat(),
                effective,
                import_batch,
                original,
                source_hash,
                row_hash,
                rights,
                "source_record" if original else "content_only",
            )
            observations.append(
                Observation(
                    kind,
                    instrument,
                    quantity,
                    amount,
                    fee,
                    currency,
                    basis,
                    price,
                    provenance,
                )
            )
    except csv.Error as exc:
        raise DomainError("The CSV is malformed; check quoting and line endings.") from exc
    if not observations:
        raise DomainError("The source file has no observations.")
    merge = merge_observations((), tuple(observations))
    if merge.conflicts:
        raise DomainError("The file reuses a source record identity with conflicting values.")
    if merge.duplicates:
        warnings.add("Records that repeat inside this file are counted once.")
    observations = list(merge.additions)
    coverage = []
    for account in sorted({o.provenance.account_id for o in observations}):
        rows = [o for o in observations if o.provenance.account_id == account]
        dates = sorted(o.provenance.effective_at for o in rows)
        coverage.append(
            ObservationCoverage(
                account,
                tuple(sorted({o.kind for o in rows})),
                dates[0],
                dates[-1],
                tuple(sorted({o.currency for o in rows})),
            )
        )
    return ObservationBatch(
        import_batch, source_hash, tuple(observations), tuple(coverage), tuple(sorted(warnings))
    )


def merge_observations(
    existing: tuple[Observation, ...] | list[Observation],
    incoming: tuple[Observation, ...] | list[Observation],
) -> ObservationMerge:
    """Classify identity overlap without posting facts or overwriting observations."""
    seen = {item.identity: item for item in existing}
    additions, duplicates, conflicts = [], [], []
    for item in incoming:
        prior = seen.get(item.identity)
        if prior is None:
            additions.append(item)
            seen[item.identity] = item
        elif prior.payload_hash == item.payload_hash:
            if item.provenance.original_id is None and (
                item.provenance.source_id != prior.provenance.source_id
            ):
                # Weak IDs from different sources remain separate observations. A
                # downstream account view must flag their overlapping scope for review.
                additions.append(item)
            else:
                duplicates.append(item)
        else:
            conflicts.append(ObservationConflict(item.identity, prior, item))
    return ObservationMerge(tuple(additions), tuple(duplicates), tuple(conflicts))


def overlap_problem(saved: Sequence[Observation], new: Sequence[Observation]) -> str | None:
    """Why `new` can't join the records already in the book, or None when it can.

    The preview says this before anyone confirms. Saving checks again, because another file may
    have been saved in between. Someone who types a balance again for the same account and day is
    correcting their own figure, so the later one counts; two files that disagree stay a conflict.
    """
    known = {item.identity for item in saved}
    if repeated := sum(item.identity in known for item in new):
        records = "1 record" if repeated == 1 else f"{repeated} records"
        return (
            f"This file repeats {records} from another file, with no record number to tell them "
            "apart. Leave out the rows you already saved, or give each row its own original_id."
        )
    providers = {item.provenance.account_id: item.provenance.provider for item in saved}
    latest: dict[tuple[str, ...], Observation] = {}
    for position, item in enumerate((*saved, *new)):
        source = item.provenance
        if providers.setdefault(source.account_id, source.provider) != source.provider:
            return (
                f"Your book already uses the account nickname “{source.account_id}” for records "
                "that came another way. Use a different nickname for this account."
            )
        what = (item.instrument or "", item.currency, source.effective_at)
        keys: list[tuple[str, ...]] = []
        if item.instrument and item.price is not None:
            keys.append(("price", *what))
        if item.kind in {"holding", "cash", "quote"}:
            keys.append((item.kind, source.account_id, *what))
        for key in keys:
            old, latest[key] = latest.get(key), item
            if old is None or position < len(saved) or _corrects(old, item):
                continue
            stamp = source.effective_at
            on = long_date(book_date(stamp))
            name = short_name(item.instrument) if item.instrument else "cash"
            if key[0] == "price" and decimal(old.price or "0") != decimal(item.price or "0"):
                prices = [format_inr(decimal(o.price or "0")) for o in (old, item)]
                first, second = (price.removesuffix(".00") for price in prices)
                return (
                    f"There are two prices for {name} on {on}: {first} and {second}. Correct "
                    "the wrong one, or leave the price out."
                )
            if key[0] != "price" and old.payload_hash != item.payload_hash:
                return (
                    f"There are two different balances for {name} on {on}. Kosh can’t tell which "
                    "is right, so correct the wrong one or give the newer one a later date."
                )
    return None


def _corrects(old: Observation, new: Observation) -> bool:
    before, after = old.provenance, new.provenance
    return (
        before.provider == after.provider == TYPED
        and before.account_id == after.account_id
        and before.import_batch != after.import_batch
    )


def observation_from_dict(value: dict[str, object]) -> Observation:
    """Restore only this explicit persisted contract, without dynamic object loading."""
    fields = dict(value)
    provenance = fields.pop("provenance")
    if not isinstance(provenance, dict):
        raise DomainError("Stored observation provenance is invalid.")
    return Observation(**fields, provenance=ObservationProvenance(**provenance))  # type: ignore[arg-type]


def canonical_csv_template(*, sample: bool = False) -> str:
    """A clearly synthetic example or a schema-only file for real-source preparation."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(CSV_FIELDS)
    if sample:
        writer.writerows(
            [
                [
                    SCHEMA_VERSION,
                    "holding-1",
                    "sample-account",
                    "2026-10-26",
                    "holding",
                    "KOSH-EQUITY",
                    "100",
                    "",
                    "",
                    "INR",
                    "",
                    "1000",
                ],
                [
                    SCHEMA_VERSION,
                    "cash-1",
                    "sample-account",
                    "2026-10-26",
                    "cash",
                    "",
                    "",
                    "25000",
                    "",
                    "INR",
                    "",
                    "",
                ],
            ]
        )
    return stream.getvalue()


@dataclass(frozen=True)
class ProviderContract:
    id: str
    label: str
    documentation: str
    verified_at: str
    provider_read_only: bool
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str
    revocation_endpoint: str
    issuer: str
    resource: str
    scopes: tuple[str, ...]
    available: bool = False
    reason: str = (
        "Connection unavailable: Kosh's own client registration, accepted redirect, "
        "account consent and private read schemas have not been verified."
    )


INDMONEY = ProviderContract(
    "indmoney",
    "INDmoney",
    "https://www.indmoney.com/mcp",
    "2026-10-27",
    True,
    "https://mcp.indmoney.com/authorize",
    "https://mcp.indmoney.com/token",
    "https://mcp.indmoney.com/register",
    "https://mcp.indmoney.com/revoke",
    "https://mcp.indmoney.com/",
    "https://mcp.indmoney.com/mcp",
    ("portfolio:read", "market:read"),
)


def get_provider_contract(provider: str = "indmoney") -> ProviderContract:
    if provider != "indmoney":
        raise DomainError("That provider has no verified read-only Kosh contract.")
    return INDMONEY


@dataclass
class AuthorizationAttempt:
    """Ephemeral server-side state; never serialize this object to a browser or logs."""

    book_id: str
    client_id: str
    redirect_uri: str
    state: str = field(repr=False)
    verifier: str = field(repr=False)
    expires_at: datetime
    consumed: bool = False


def prepare_authorization(
    *,
    book_id: str,
    client_id: str,
    redirect_uri: str,
    now: datetime,
    registration_verified: bool = False,
) -> tuple[str, AuthorizationAttempt]:
    """Prepare a URL only after a later authorized independent-client proof.

    This function performs no network request, registration or token exchange.
    """
    if not registration_verified:
        raise DomainError(INDMONEY.reason)
    if now.tzinfo is None:
        raise DomainError("Authorization clock must include a timezone.")
    parsed = urlparse(redirect_uri)
    loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
        raise DomainError("Use HTTPS or an explicitly registered loopback callback.")
    if parsed.username or parsed.password or parsed.fragment or parsed.query or not parsed.path:
        raise DomainError("Callback URL must be an exact registered URL without query or fragment.")
    attempt = AuthorizationAttempt(
        _label(book_id, "Book"),
        _label(client_id, "Client"),
        redirect_uri,
        secrets.token_urlsafe(32),
        secrets.token_urlsafe(48),
        now + timedelta(minutes=10),
    )
    challenge = base64.urlsafe_b64encode(hashlib.sha256(attempt.verifier.encode()).digest())
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": " ".join(INDMONEY.scopes),
            "state": attempt.state,
            "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
            "resource": INDMONEY.resource,
        }
    )
    return f"{INDMONEY.authorization_endpoint}?{query}", attempt


def consume_callback(
    attempt: AuthorizationAttempt,
    *,
    state: str,
    book_id: str,
    redirect_uri: str,
    issuer: str,
    now: datetime,
) -> None:
    if now.tzinfo is None:
        raise DomainError("Authorization clock must include a timezone.")
    if attempt.consumed or now >= attempt.expires_at:
        raise DomainError("Authorization expired or was already used; start again.")
    if (
        not secrets.compare_digest(attempt.state, state)
        or book_id != attempt.book_id
        or redirect_uri != attempt.redirect_uri
        or issuer != INDMONEY.issuer
    ):
        raise DomainError("Authorization callback does not match the pending request.")
    attempt.consumed = True


@dataclass
class TokenLease:
    """Non-secret token metadata. Credentials belong to a protected backend vault."""

    book_id: str
    expires_at: datetime
    granted_scopes: tuple[str, ...]
    disconnected: bool = False

    def require_read(
        self, *, book_id: str, now: datetime, required_scope: str = "portfolio:read"
    ) -> None:
        if now.tzinfo is None or self.expires_at.tzinfo is None:
            raise DomainError("Token expiry must include a timezone.")
        if self.disconnected or now >= self.expires_at:
            raise DomainError("Connection expired or disconnected; no account read was attempted.")
        if book_id != self.book_id or not self.granted_scopes:
            raise DomainError("This book has no valid read grant.")
        if not set(self.granted_scopes).issubset(INDMONEY.scopes):
            raise DomainError("The grant includes unverified permissions; it cannot be used.")
        if required_scope not in INDMONEY.scopes or required_scope not in self.granted_scopes:
            raise DomainError("The grant does not include the required read scope.")

    def disconnect(self) -> None:
        # The live adapter must additionally revoke at the provider and delete its vault
        # reference. Local invalidation always happens even if revocation is unavailable.
        self.disconnected = True


def provider_status() -> dict[str, object]:
    return asdict(INDMONEY)
