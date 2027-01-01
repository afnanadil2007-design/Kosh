"""What kinds of investment are like, in general terms and with nothing from the book.

These cover the questions people ask about something they may not hold. Each says what moves it, why
people use it and what can go wrong. ``swing`` only orders how much prices usually move, which is
the one ranking made here, and ``gives`` is what a comparison starts from. None says whether to buy.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class KindOf:
    name: str
    names: tuple[str, ...]
    about: str
    against: str
    gives: str
    swing: int


KINDS: dict[str, KindOf] = {
    kind.name: kind
    for kind in (
        KindOf(
            "fixed deposits",
            ("fixed deposit", "fixed deposits", "fd", "fds"),
            "A fixed deposit pays a rate agreed at the start, so you know what you will get back.",
            "Rising prices can outrun that rate, and taking the money out early usually costs you.",
            "pay a rate agreed at the start",
            1,
        ),
        KindOf(
            "bonds",
            ("bond", "bonds", "debt fund", "debt funds", "government securities"),
            "A bond is a loan that pays interest, to a government or a company.",
            "Its price falls when interest rates rise, and a weak borrower may not pay it back.",
            "pay interest and can change in price",
            2,
        ),
        KindOf(
            "property",
            ("property", "real estate", "land", "flat", "flats"),
            "Property can earn rent and can be worth more later.",
            "It takes a lot of money at once, costs money to keep and can take months to sell.",
            "can pay rent but takes months to sell",
            3,
        ),
        KindOf(
            "gold",
            ("gold",),
            "Gold pays no income, so its price is all there is. People often hold some because it "
            "can hold up when shares fall.",
            "It can also go nowhere for years, and nothing guarantees it rises when shares drop.",
            "pays nothing and is worth what buyers will pay",
            4,
        ),
        KindOf(
            "mutual funds",
            (
                "mutual fund",
                "mutual funds",
                "index fund",
                "index funds",
                "nifty",
                "sensex",
                "etf",
                "etfs",
            ),
            "A fund spreads your money over many investments, so one bad company hurts less.",
            "A share fund still falls when the whole market falls, and it charges a yearly fee.",
            "rise and fall with everything they hold",
            5,
        ),
        KindOf(
            "silver",
            ("silver",),
            "Silver pays no income. Its price follows investors, like gold, and also factories "
            "that use it.",
            "That makes it swing more than gold.",
            "pays nothing and follows both investors and factories",
            6,
        ),
        KindOf(
            "single shares",
            ("stock", "stocks", "equities", "single shares", "individual shares"),
            "A share is a part of one company, so it can grow a lot if the company does.",
            "One company can also fail, and then the share can lose all its value.",
            "rise and fall with one company",
            7,
        ),
        KindOf(
            "crypto",
            ("crypto", "cryptocurrency", "cryptocurrencies", "bitcoin", "btc", "ethereum"),
            "Crypto earns nothing by itself. Its price is what the next buyer will pay.",
            "It can lose most of its value within months, and lost or stolen coins are rarely "
            "recovered.",
            "pays nothing and is worth what the next buyer will pay",
            8,
        ),
    )
}
KIND_NAMES: dict[tuple[str, ...], str] = {
    tuple(name.split()): kind.name for kind in KINDS.values() for name in kind.names
}
