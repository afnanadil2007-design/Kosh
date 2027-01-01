"""Invented examples. None of these numbers come from the person's records."""

from dataclasses import dataclass
from decimal import Decimal

from kosh.agent.contracts import ElementId, ExampleCard, ExampleCase, ExampleRow, RouteId
from kosh.common import money
from kosh.price_moves import percent_text, share

FUND_A, FUND_B = Decimal(60), Decimal(40)
DEFAULT_PERCENT = Decimal(-20)


@dataclass(frozen=True)
class Example:
    text: str
    simple: str


@dataclass(frozen=True)
class Concept:
    names: tuple[str, ...]
    meaning: str
    simple: str
    example: str


def price_case(percent: Decimal) -> ExampleCase:
    after = FUND_A * (1 + percent / 100)
    before_total, after_total = FUND_A + FUND_B, after + FUND_B
    change = share(after_total - before_total, before_total)
    assert change is not None
    return ExampleCase(
        label=f"Fund A {'falls' if percent < 0 else 'rises'} by {percent_text(abs(percent))}%",
        percent=percent_text(percent),
        rows=[
            ExampleRow(name="Fund A", before=money(FUND_A), after=money(after)),
            ExampleRow(name="Fund B", before=money(FUND_B), after=money(FUND_B)),
        ],
        total_before=money(before_total),
        total_after=money(after_total),
        change=money(after_total - before_total),
        change_pct=change,
    )


def price_example(percents: list[Decimal]) -> ExampleCard:
    return ExampleCard(title="₹100 in two funds", cases=[price_case(p) for p in percents[:2]])


PAGE_EXAMPLES: dict[RouteId, Example] = {
    "overview": Example(
        "Say you hold ₹60 in one fund and ₹40 in another. Overview shows ₹100 in total, split 60% "
        "and 40%. If the second fund had no recorded price, it would be listed as missing and "
        "never counted as zero.",
        "Two funds, ₹60 and ₹40. Overview adds them up to ₹100.",
    ),
    "lab": Example(
        "Say your rule is to buy when the 5-day average price rises above the 20-day average and "
        "sell when it drops back. The Studio follows that rule through old prices, takes off "
        "trading costs and shows the result next to simply holding.",
        "You pick a rule, like “buy when the price starts rising”. The Studio pretends you "
        "followed it last year and shows how it went.",
    ),
    "journal": Example(
        "Say you decide to keep investing through a fall. You write down the decision, your reason "
        "and what would change your mind. Months later you can compare that with what happened.",
        "Write “I kept investing because…” today. Read it again next year.",
    ),
    "ai": Example(
        "Say you ask which holding is largest and then “what if it fell by 10%?”. The thread is "
        "kept, so “it” means the holding just named.",
        "Ask a question, then a follow-up. You don’t have to repeat yourself.",
    ),
    "sources": Example(
        "Say your statement lists 10 units priced at ₹50 on 1 March. You enter one row with those "
        "facts. Kosh previews a value of ₹500, and nothing is saved until you approve it.",
        "Type in 10 units at ₹50. Kosh shows ₹500 and asks before saving.",
    ),
    "profile": Example(
        "Say you prefer short explanations. Choose that once in Settings and answers start short. "
        "You can still ask for more detail in any chat.",
        "Tell Kosh you like short answers and it keeps them short.",
    ),
    "paper": Example(
        "Say you buy 2 units at ₹100 with a ₹1 fee. Your practice cash falls by ₹201 and you hold "
        "2 units. No real order is sent.",
        "Spend ₹201 of pretend money and get 2 pretend units.",
    ),
}

GOAL_EXAMPLE = Example(
    "Say you need ₹1,20,000 in 2 years and have ₹24,000 to start with. Adding ₹3,000 a month puts "
    "in ₹72,000 more, so you reach ₹96,000 and are ₹24,000 short. At ₹4,000 a month you get there.",
    "You need ₹100 and have ₹40. Add ₹10 a month, and you get there in 6 months.",
)
ELEMENT_EXAMPLES: dict[ElementId, Example] = {
    "overview.goal": GOAL_EXAMPLE,
    "explore.goal": GOAL_EXAMPLE,
}

CONCEPTS: dict[str, Concept] = {
    "benchmark": Concept(
        ("benchmark", "benchmarks"),
        "A benchmark is what you compare a result with, over the same dates.",
        "A benchmark is the thing you measure yourself against.",
        "Say your rule turned ₹100 into ₹108 while simply holding the fund turned ₹100 into ₹111. "
        "The fund is the benchmark, and your rule trailed it by ₹3.",
    ),
    "etf": Concept(
        ("etf", "etfs", "exchange traded fund"),
        "An exchange-traded fund (ETF) holds many investments, and its units trade on an exchange. "
        "The price can fall as well as rise.",
        "An ETF is a basket of investments you can buy in one go.",
        "Say an ETF holds 50 companies. One unit at ₹100 gives you a small slice of all 50. If "
        "most of them fall, your unit falls too.",
    ),
    "realized gain": Concept(
        ("realized gain", "realised gain", "unrealized gain", "unrealised gain"),
        "A gain is realized when you sell above your cost. Until then it is unrealized and can "
        "still disappear.",
        "A gain only counts as realized once you sell.",
        "Say you buy at ₹100 and the price reaches ₹120. That ₹20 is unrealized while you hold. "
        "Sell at ₹120 and it becomes realized, before fees and tax.",
    ),
    "diversification": Concept(
        ("diversification", "diversify", "diversified"),
        "Diversification spreads your money across investments that may behave differently. It can "
        "soften a loss, but it can’t prevent one.",
        "Don’t let one investment decide everything.",
        "Say you hold ₹100 in one share and it falls by 20%. You lose ₹20. Split the ₹100 equally "
        "across two shares, with only one falling by 20%, and you lose ₹10.",
    ),
    "expense ratio": Concept(
        ("expense ratio", "expense ratios"),
        "An expense ratio is the yearly fee a fund takes, as a share of its assets. It lowers your "
        "return in good years and bad ones.",
        "It is the yearly fee a fund takes for running.",
        "Say you hold ₹10,000 in a fund with a 1% expense ratio. The fund takes about ₹100 a year, "
        "whether it gains or loses.",
    ),
    "cost basis": Concept(
        ("cost basis",),
        "Cost basis is what you paid for an investment, including fees. It separates your gain "
        "from your own money.",
        "It is what you paid, including fees.",
        "Say you buy 10 units at ₹50 and pay a ₹5 fee. Your cost basis is ₹505. Selling for ₹600 "
        "leaves a ₹95 gain, before selling costs.",
    ),
    "drawdown": Concept(
        ("drawdown", "drawdowns"),
        "Drawdown is how far a value has dropped from its highest point.",
        "It is the drop from the highest point.",
        "Say an investment climbs to ₹120 and then falls to ₹90. The drawdown is ₹30, or 25% of "
        "the peak.",
    ),
    "moving average": Concept(
        ("moving average", "moving averages"),
        "A moving average is the average price over the last so many days, worked out again each "
        "day. It smooths out daily jumps, and it always reacts late.",
        "It is the average price over the last few days.",
        "Say a fund closed at ₹100, ₹102 and ₹104. Its 3-day average is ₹102. If it closes at ₹106 "
        "tomorrow, the oldest price drops out and the average becomes ₹104.",
    ),
    "backtest": Concept(
        ("backtest", "backtests"),
        "A backtest applies a rule to past prices to see how it would have behaved. A good result "
        "says little about the future, because the rule may only suit that period.",
        "It is a practice run of a rule on old prices.",
        "Say a rule buys whenever the price closes above its 20-day average. A backtest goes "
        "through old prices day by day, follows the rule and counts every fee.",
    ),
    "partial fill": Concept(
        ("partial fill", "partial fills", "part fill", "partially filled", "partly filled"),
        "A partial fill means only some of your order went through. The rest stays open until it "
        "fills or you cancel it.",
        "You asked for some units and got only part of them so far.",
        "Say you order 10 units and 4 are filled. You hold 4, and cash for the other 6 stays aside "
        "until they fill or you cancel them.",
    ),
    "filled": Concept(
        ("filled", "order fill", "fills"),
        "An order is filled when every unit in it has been bought or sold.",
        "Filled means done.",
        "Say you order 10 units at ₹100. When all 10 are bought, the order is filled and your cash "
        "is down by ₹1,000 and the fee.",
    ),
    "cash set aside": Concept(
        ("set aside", "cash set aside", "reserved cash", "held back"),
        "Cash set aside belongs to an open order. It is still yours, but a new order can’t use it.",
        "It is money waiting for an order to finish.",
        "Say you have ₹1,000 and an open order for ₹400. ₹400 is set aside, so a new order can use "
        "₹600. Cancel the first one and you can use all ₹1,000 again.",
    ),
    "lost reply": Concept(
        ("lost reply", "lose the reply", "reply lost", "reply got lost"),
        "A lost reply means an order was sent, but the answer never came back. Asking about the "
        "same order again is safe. Placing a new one could buy twice.",
        "You sent it and don’t know yet what happened. Ask again, don’t send another.",
        "Say you order 10 units and the connection drops. The broker may have bought them. If you "
        "order again you could end up with 20, so Kosh asks about the first order instead.",
    ),
    "risk and return": Concept(
        ("risk and return", "risk vs return", "risk versus return"),
        "Return is what you gain or lose. Risk is how uncertain that is. Taking more risk can pay "
        "more, but nothing guarantees it.",
        "A chance to earn more usually means a chance to lose more.",
        "Say one choice ends the year between ₹95 and ₹107 and another between ₹70 and ₹135. The "
        "second can earn more, and it can also lose far more.",
    ),
    "rebalancing": Concept(
        ("rebalancing", "rebalance"),
        "Rebalancing means selling a little of what grew and buying what lagged, to return to the "
        "split you chose. It keeps risk steady, and each trade has a cost.",
        "You put your split back to where you wanted it.",
        "Say you want half in each of two funds. One grows to ₹120 while the other stays at ₹100. "
        "Moving ₹10 across puts ₹110 in each.",
    ),
    "emergency fund": Concept(
        ("emergency fund", "emergency funds", "rainy day fund"),
        "An emergency fund is money kept easy to reach for a lost job or a sudden bill. It means "
        "you don’t have to sell investments at a bad time.",
        "It is money you can reach quickly when something goes wrong.",
        "Say you spend ₹30,000 a month. Six months of that is ₹1,80,000, kept where its value "
        "doesn’t swing.",
    ),
    "sip": Concept(
        ("sip", "sips", "systematic investment plan"),
        "An SIP, or systematic investment plan, puts a fixed amount into a fund on a set date, "
        "usually monthly. It builds a habit, but it doesn’t guarantee a return.",
        "The same amount goes in every month.",
        "Say you put in ₹1,000 a month. At ₹50 a unit you get 20 units, and at ₹40 you get 25. The "
        "amount stays the same while the units change.",
    ),
    "compounding": Concept(
        ("compounding", "compound interest", "compound growth"),
        "Compounding means your gains can earn gains of their own. It works slowly at first, and "
        "losses compound too.",
        "Growth on top of earlier growth.",
        "Say ₹100 grows by 10% to ₹110. Another 10% adds ₹11, not ₹10, because the first gain grew "
        "as well. That makes ₹121.",
    ),
    "volatility": Concept(
        ("volatility", "volatile"),
        "Volatility is how much a price swings up and down. Bigger swings make it less certain "
        "what you will have on a given day.",
        "It is how bumpy the ride is.",
        "Say two funds both end the year at ₹105. One moved between ₹98 and ₹107 and the other "
        "between ₹70 and ₹130. The second was more volatile.",
    ),
    "inflation": Concept(
        ("inflation",),
        "Inflation is prices rising over time, so the same money buys less. Kosh’s goal amounts "
        "are not adjusted for it.",
        "Things cost more later.",
        "Say a basket costs ₹100 today and prices rise by 6%. Next year it costs ₹106, so ₹100 no "
        "longer covers it.",
    ),
    "fund and stock": Concept(
        (
            "fund and stock",
            "fund and a stock",
            "stock and a fund",
            "stock and fund",
            "funds and stocks",
            "stocks and funds",
            "mutual fund",
            "mutual funds",
        ),
        "A stock is a part of one company. A fund pools money from many people and holds many "
        "investments, for a yearly fee.",
        "A stock is one company. A fund is a basket.",
        "Say one company’s price halves. ₹100 in its stock becomes ₹50. In a fund where that "
        "company is 5% of the basket, the same fall takes about ₹2.50 off ₹100.",
    ),
    "nav": Concept(
        ("nav", "net asset value"),
        "NAV, or net asset value, is what one unit of a fund is worth: everything the fund holds, "
        "less what it owes, divided by its units. Funds usually publish it once a day.",
        "It is the price of one unit of a fund.",
        "Say a fund holds ₹1,000 of investments and has 50 units. Each unit has a NAV of ₹20.",
    ),
    "stale price": Concept(
        ("stale", "stale price", "stale prices", "older price", "older prices"),
        "A stale price is an old one. Kosh still shows it with its date, because today’s value may "
        "be different.",
        "It is an old price.",
        "Say your last recorded price is ₹100 from October. Kosh keeps using ₹100 and shows that "
        "date until you add a newer one.",
    ),
}
CONCEPT_NAMES: dict[tuple[str, ...], str] = {
    tuple(name.split()): key for key, concept in CONCEPTS.items() for name in concept.names
}
