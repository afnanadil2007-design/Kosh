"""Explicit identity boundary. ISIN input never aliases an authored sample instrument."""

import re

SAMPLES = {
    "KOSH-EQUITY": "Sample broad equity fund",
    "KOSH-BOND": "Sample short-duration bond fund",
    "KOSH-GOLD": "Sample gold fund",
    "KOSH-UNPRICED": "Sample unpriced holding",
}


def verified_name(identifier: str) -> bool:
    from kosh.news_sources import ISSUERS

    return identifier in ISSUERS or identifier in SAMPLES or identifier == "Cash"


def short_name(identifier: str) -> str:
    """A name that fits in a sentence. An unverified identifier stays an identifier."""
    from kosh.news_sources import ISSUERS

    if identifier in ISSUERS:
        return re.sub(r"\s+(?:Limited|Ltd\.?)$", "", str(ISSUERS[identifier]["name"]))
    return SAMPLES.get(identifier, identifier.removeprefix("ISIN:"))


def verified_names() -> dict[str, str]:
    """Every identifier Kosh can put a name to. All others are shown as they are."""
    from kosh.news_sources import ISSUERS

    return {identifier: short_name(identifier) for identifier in (*SAMPLES, *ISSUERS)}


def supported_identity(identifier: str) -> bool:
    if identifier in SAMPLES:
        return True
    if not re.fullmatch(r"ISIN:IN[A-Z0-9]{9}[0-9]", identifier):
        return False
    digits = "".join(str(ord(c) - 55) if c.isalpha() else c for c in identifier[5:])
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if index % 2 else 1)
        total += value // 10 + value % 10
    return total % 10 == 0


def instrument_name(identifier: str) -> str:
    from kosh.news_sources import ISSUERS

    if identifier in ISSUERS:
        return str(ISSUERS[identifier]["name"]) + " · ordinary shares"
    return SAMPLES.get(identifier, f"{identifier} · name not verified")
