"""The parts of the interface the assistant may name, open or highlight.

The browser keeps a matching table keyed by the same types, so adding a page or an element here
without building it there fails the TypeScript build.
"""

from dataclasses import dataclass

from kosh.agent.contracts import ElementId, RouteId


@dataclass(frozen=True)
class Page:
    title: str
    aliases: tuple[str, ...]
    purpose: str
    simple: str
    elements: tuple[ElementId, ...]
    # For pages that have nothing to show until something is recorded.
    empty: str | None = None


@dataclass(frozen=True)
class Element:
    route: RouteId
    label: str
    detail: str
    steps: str
    aliases: tuple[str, ...]
    ask: str | None = None
    # Why it can't be used yet, for a control that needs something recorded first.
    empty: str | None = None


NO_START = "Nothing is recorded yet, and a goal starts from something you own."

PAGES: dict[RouteId, Page] = {
    "overview": Page(
        "Overview",
        ("overview", "portfolio", "home", "home page", "dashboard", "start page"),
        "Overview shows what your records add up to, how the total is split and how your goal is "
        "going.",
        "Overview shows what you have.",
        ("overview.allocation", "overview.value", "overview.goal"),
        "Nothing is recorded yet. Once you add a balance, your total, what you hold and your goal "
        "appear here.",
    ),
    "scenario": Page(
        "Explore",
        ("explore", "exploration", "scenarios", "simulator"),
        "Explore answers “what if?” questions. Your records and your saved plan stay as they are.",
        "Explore lets you try things out safely.",
        ("explore.prices", "explore.mix", "explore.goal"),
        "Nothing is recorded yet. Once you add a balance, you can change its price, the mix or "
        "a goal here and see what happens.",
    ),
    "lab": Page(
        "Strategy Studio",
        ("strategy studio", "studio", "strategy", "strategies", "lab", "laboratory", "backtesting"),
        "Strategy Studio tests a trading rule on past prices and compares it with simply holding. "
        "It never places an order.",
        "Strategy Studio tries out a rule on old prices.",
        ("lab.compare", "lab.rules", "lab.prices"),
    ),
    "journal": Page(
        "Journal",
        ("journal", "diary", "dairy", "decision log"),
        "Journal keeps your decisions and the reasons behind them. I can’t read your entries.",
        "Journal is your private notebook.",
        ("journal.compose",),
    ),
    "ai": Page(
        "Kosh AI",
        ("kosh ai", "ai workspace", "full view", "full screen", "full chat", "conversations"),
        "Kosh AI is this conversation with more room, plus your earlier threads.",
        "This is the same chat, only bigger.",
        ("ai.threads",),
    ),
    "sources": Page(
        "Sources",
        ("sources", "statements", "imports"),
        "Sources holds the statements and documents Kosh works from. Every figure traces back to "
        "one of them.",
        "Sources is where your numbers come from.",
        ("sources.add", "sources.records", "sources.documents", "sources.research"),
    ),
    "profile": Page(
        "Settings",
        ("settings", "profile", "preferences", "ai settings"),
        "Settings covers how answers are written, what Kosh remembers and whether hosted AI is on.",
        "Settings changes how Kosh talks to you.",
        ("profile.preferences", "profile.ai", "profile.memory"),
    ),
    "paper": Page(
        "Paper Practice",
        (
            "paper practice",
            "paper trading",
            "paper",
            "practice account",
            "practice trading",
            "practise trading",
            "practice",
        ),
        "Paper Practice lets you try an order with pretend money. It stays separate from your "
        "portfolio.",
        "Paper Practice is trading with pretend money.",
        ("paper.order", "paper.account", "paper.orders"),
    ),
}

ELEMENTS: dict[ElementId, Element] = {
    "overview.value": Element(
        "overview",
        "Check your total",
        "See the recorded total, its date and anything that has no price.",
        "The total is at the top of Overview, with its date beside it. Anything without a price "
        "is listed under it and never counted as zero.",
        ("total", "balance", "total value", "cash balance", "net worth"),
        "What is missing from my portfolio?",
        "Nothing is recorded yet, so there is no total to show.",
    ),
    "overview.allocation": Element(
        "overview",
        "See what you hold",
        "Switch between the mix, bars and a table. Select a holding to look closer.",
        "Choose Mix, Bars or Table above the chart, then select a holding to see its details.",
        (
            "allocation",
            "holdings",
            "investments",
            "chart",
            "charts",
            "graphs",
            "mix chart",
            "breakdown",
        ),
        "Which holding is largest?",
        "Nothing is recorded yet, so there are no holdings to show.",
    ),
    "overview.goal": Element(
        "overview",
        "Follow a goal",
        "Set an amount and a date, then see how far your plan gets.",
        "Set the amount, the date and what you put in each month. Kosh draws the path and nothing "
        "is saved until you confirm it.",
        ("goal", "goals", "target", "savings goal"),
        "How is my goal going?",
        NO_START,
    ),
    "overview.brief": Element(
        "overview",
        "Read the market brief",
        "Dated news that mentions something you hold.",
        "News appears here when a news source is set up. Each item shows its publisher and date.",
        ("market brief", "brief"),
        empty="The market brief is about what you own, and nothing is recorded yet.",
    ),
    "explore.prices": Element(
        "scenario",
        "Move a price",
        "Pick a holding, change its price by a percentage and see your new total.",
        "Choose a holding and drag its slider or type a percentage. The new total appears beside "
        "your recorded one.",
        ("price move", "price moves", "price change", "price fall", "price slider", "market fall"),
        "What if my largest investment fell by 10%?",
        "Nothing is recorded yet, so there is no price to move.",
    ),
    "explore.mix": Element(
        "scenario",
        "Try a different mix",
        "Enter new weights that add up to 100% and compare each holding.",
        "Type a percentage for each holding. When they add up to 100%, Kosh shows how much would "
        "move in and out of each one.",
        ("mix", "weights", "rebalance", "different mix", "allocation weights"),
        "What if cash was 30%?",
        empty="Nothing is recorded yet, so there is no mix to change.",
    ),
    "explore.goal": Element(
        "scenario",
        "Test your goal",
        "Change the monthly amount, the date or the return, then compare with your saved plan.",
        "Change one number at a time. The saved plan stays on the chart so you can see the "
        "difference.",
        ("monthly amount", "goal path", "deadline", "expected return", "contribution", "plan"),
        "What if I add ₹5,000 a month?",
        NO_START,
    ),
    "lab.compare": Element(
        "lab",
        "Compare a rule with holding",
        "Run a rule and simply holding over the same dates, with trading costs.",
        "Choose a rule, then press Run the comparison. The result shows it next to simply holding "
        "on the same dates.",
        ("comparison", "sample rules", "compare rules", "compare strategies", "run a comparison"),
    ),
    "lab.rules": Element(
        "lab",
        "Write your own rule",
        "Choose when to buy and sell, then check the wording before it runs.",
        "Open Write your own rule and set when to buy and when to sell. Kosh reads it back in "
        "plain words before you confirm it.",
        ("own rule", "own strategy", "rule editor", "rules", "build a strategy"),
    ),
    "lab.prices": Element(
        "lab",
        "Bring your own prices",
        "Add dated prices for the investments you want to test.",
        "Open Bring your own prices, choose a CSV you are allowed to use, then confirm its source "
        "and the days the market was closed.",
        ("historical prices", "price file", "import prices", "price data"),
    ),
    "lab.result": Element(
        "lab",
        "Read a result",
        "See a finished test day by day, next to simply holding.",
        "Pick a line in the table or a day on the chart to look closer.",
        ("test result", "result chart"),
    ),
    "journal.compose": Element(
        "journal",
        "Write down a decision",
        "Record what you decided, why, and what would change your mind.",
        "Write it in your own words. You can keep a copy of today’s total or your goal with it, "
        "and the entry will later show you what has changed. Open an entry to edit or delete it.",
        ("new entry", "journal entry", "entry", "decision", "decisions"),
    ),
    "sources.add": Element(
        "sources",
        "Add a statement",
        "Enter holdings by hand or import a CSV, then review it before anything is saved.",
        "Type them in or choose a CSV under Add records, then check the preview before you save "
        "it to your book.",
        ("statement", "import", "csv", "upload", "add investments", "broker statement"),
    ),
    "sources.records": Element(
        "sources",
        "See what your figures rest on",
        "Every balance in your book, with its date and where it came from.",
        "Your records are listed under In your book. Open one to see each balance, its date and "
        "the file it came from.",
        ("records", "saved records", "recorded balances"),
    ),
    "sources.documents": Element(
        "sources",
        "Keep reference documents",
        "Search factsheets and filings on this device, with page references.",
        "Choose a file under Documents and check its text before you add it. After that you can "
        "search it, and each passage shows its document and date.",
        ("document", "documents", "factsheet", "factsheets", "pdf", "excerpt"),
    ),
    "sources.research": Element(
        "sources",
        "Read about what you hold",
        "Dated news and guides, each with its publisher.",
        "Articles and news about what you hold are under Research in Sources. News is only "
        "checked when you ask for it there, and you see what would be sent first.",
        ("research", "articles", "reading list", "background reading", "news", "headlines"),
    ),
    "paper.order": Element(
        "paper",
        "Practise an order",
        "Buy or sell with pretend money. You see the cost and the fee before you place it.",
        "Under Practise an order, choose an investment and how many units. The cost and the fee "
        "appear as you type, and nothing happens until you place it.",
        ("practice order", "simulated order", "paper order", "pretend order"),
        "What would 10 units cost?",
    ),
    "paper.account": Element(
        "paper",
        "Check your practice account",
        "See your pretend cash, what the account holds and what fees have taken.",
        "Your practice account shows its pretend cash, what it holds and its open orders. Prices "
        "stay at one day, so only fees change the total.",
        ("practice account", "paper account", "practice balance", "pretend account"),
        "How much pretend money is left?",
    ),
    "paper.orders": Element(
        "paper",
        "Follow an order",
        "See what happened to each one, ask again about an open one or cancel the rest of it.",
        "Every order is listed with what happened to it. An open one has two buttons under it: "
        "check again, or cancel what is left.",
        ("practice orders", "paper orders", "open orders", "my orders", "order history"),
        "What happened to my last order?",
    ),
    "profile.preferences": Element(
        "profile",
        "Choose how answers read",
        "Pick short, familiar or detailed explanations.",
        "Choose a level under Your answers and save it. You can still ask for simpler or more "
        "detailed wording in any chat.",
        ("explanation level", "explanation depth", "answer style", "my answers", "preferences"),
    ),
    "profile.appearance": Element(
        "profile",
        "Change the colours",
        "Use light or dark colours, or match your device.",
        "Choose Light, Dark or Match device under Appearance.",
        ("appearance", "dark mode", "light mode", "dark theme", "light theme", "theme", "colours"),
    ),
    "profile.memory": Element(
        "profile",
        "Review what Kosh remembers",
        "See how your answers changed, download a copy or delete them and your chats.",
        "What Kosh remembers shows how your answers changed. Download a copy there, or choose what "
        "to delete and see exactly what goes before it does.",
        ("memory", "remember", "remembers", "erase data", "delete my data"),
    ),
    "profile.ai": Element(
        "profile",
        "Check the AI status",
        "See whether hosted AI is on, what it may see and how much is left today.",
        "AI connection says whether questions can leave this computer, why, and what would go with "
        "them. Choose Local only to keep every question here.",
        ("ai status", "hosted ai", "ai setup", "turn on ai", "enable ai", "live ai"),
    ),
    "ai.threads": Element(
        "ai",
        "Pick up an earlier thread",
        "Open a past conversation and carry on from there.",
        "Choose a thread from the list. New chat starts a separate one.",
        ("threads", "history", "earlier chats", "past conversations", "old chats"),
    ),
}


def _phrase(alias: str) -> tuple[str, ...]:
    return tuple(alias.split())


ROUTE_ALIASES: dict[tuple[str, ...], RouteId] = {
    _phrase(alias): route for route, page in PAGES.items() for alias in page.aliases
}
ELEMENT_ALIASES: dict[tuple[str, ...], ElementId] = {
    _phrase(alias): element for element, entry in ELEMENTS.items() for alias in entry.aliases
}


def words_for(element: ElementId) -> frozenset[str]:
    """Every word that can name one control."""
    return frozenset(word for alias in ELEMENTS[element].aliases for word in alias.split())


WORDS = frozenset(
    word for alias in (*ROUTE_ALIASES, *ELEMENT_ALIASES) for word in alias if len(word) > 3
)


def longest[T](words: tuple[str, ...], aliases: dict[tuple[str, ...], T]) -> T | None:
    """The target whose alias covers the most consecutive words."""
    for size in range(min(4, len(words)), 0, -1):
        for start in range(len(words) - size + 1):
            found = aliases.get(words[start : start + size])
            if found is not None:
                return found
    return None
