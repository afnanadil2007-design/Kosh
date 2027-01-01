"""Answer a question about one saved document with its own sentences and where they are.

The document is found by its title, never guessed. Without a model the matching sentences are quoted
as they stand. A hosted model may put them in plain words only when the approval names that
document's digest, which is how a made-up or public document is told from a private one.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from kosh.agent.briefs import TASK, WRITE, asking, size
from kosh.agent.claims import check
from kosh.agent.hosted import FRAMING, Limits, Model, Result, left_out
from kosh.agent.reply import Reply
from kosh.agent.wording import block
from kosh.assistant_runtime import AnswerBlock, AssistantAnswer, SourceSpan
from kosh.common import DomainError, long_date
from kosh.library import terms
from kosh.research_contracts import Citation, SearchInput, SearchResult, SourceDocument

KINDS = frozenset(
    "document documents note policy factsheet report filing article memo pdf page brochure letter "
    "statement prospectus guide".split()
)
# Words that say how to answer and not what to look for.
ASKED = frozenset(
    "say says said tell cite page supporting support require requires according quote source where "
    "what whats inside in there mean means explain find need exactly wording".split()
)
SENTENCE = re.compile(r"(?<=[.!?])\s+")
MOST = 3


@dataclass(frozen=True)
class Found:
    document: SourceDocument
    citation: Citation | SourceSpan
    sentences: tuple[str, ...]
    # Whether it uses the question's own words, or the question was about all of it.
    match: Literal["answers", "whole", "missing", "source"] = "answers"

    @property
    def place(self) -> str:
        """Where the words are, for a person: page, edition and date."""
        page = re.search(r"\bpage \d+", self.citation.locator, re.I)
        where = f"{page[0].capitalize()} of edition" if page else "Edition"
        dated = (
            f", published {long_date(self.document.published)}" if self.document.published else ""
        )
        return f"{where} {self.document.edition}{dated}."


def _stems(text: str) -> set[str]:
    """Enough to match “fees” with “fee”. Not a real stemmer, and it doesn't need to be."""
    return {re.sub(r"(?:es|s)$", "", word) if len(word) > 3 else word for word in terms(text, 1000)}


def named(question: str, documents: Sequence[SourceDocument]) -> SourceDocument | None:
    """The one document whose title the question uses."""
    asked = _stems(question)
    kinds = _stems(" ".join(KINDS))
    best: list[tuple[int, SourceDocument]] = []
    for document in documents:
        title = _stems(document.title)
        shared = title & asked
        # One title word is enough beside a word like “note”. Otherwise it takes two.
        if len(shared - kinds) >= 2 or (shared - kinds and asked & kinds):
            best.append((len(shared), document))
    most = max((score for score, _ in best), default=0)
    top = [document for score, document in best if score == most]
    return top[0] if len(top) == 1 else None


ABOUT_SOURCE = frozenset(
    "page edition version source claim passage published cite citation quote wording "
    "document".split()
)


def source_of(
    question: str, last: AssistantAnswer | None, documents: Sequence[SourceDocument]
) -> Found | None:
    """What the last answer quoted, when the question is about where that came from."""
    if last is None or last.agent is None or last.agent.frame != "document" or not last.citations:
        return None
    if not _stems(question) & _stems(" ".join(ABOUT_SOURCE)):
        return None
    span = last.citations[0]
    document = next((d for d in documents if span.passage_id.startswith(f"{d.id}:")), None)
    if document is None:
        return None
    return Found(document, span, tuple(SENTENCE.split(span.text)[:MOST]), "source")


def find(
    question: str,
    as_of: str,
    documents: Sequence[SourceDocument],
    search: Callable[[SearchInput], SearchResult],
) -> Found | None:
    document = named(question, documents)
    if document is None:
        return None
    result = search(SearchInput(query=question[:600], as_of=as_of, document_id=document.id))
    if not result.citations:
        return None
    wanted = _stems(question) - _stems(" ".join([*ASKED, *KINDS]))
    subject = wanted - _stems(document.title)
    ranked = [
        (len(_stems(sentence) & subject), -place, -number, sentence, citation)
        for place, citation in enumerate(result.citations)
        for number, sentence in enumerate(SENTENCE.split(citation.text))
    ]
    top = max(ranked, key=lambda row: row[:3])
    if not top[0]:
        # The document is the right one, but nothing in it uses the words of the question.
        every = SENTENCE.split(result.citations[0].text)
        sentences = every[:MOST]
        match: Literal["answers", "whole", "missing"] = (
            "missing" if wanted - _stems(document.title) else "whole"
        )
        if match == "whole" and len(every) <= MOST and len(result.citations) == 1:
            match = "answers"
        return Found(document, result.citations[0], tuple(sentences), match)
    citation = top[4]
    near = [row for row in ranked if row[4] is citation and row[0] >= max(1, top[0] - 1)]
    kept = sorted(near, key=lambda row: -row[0])[:MOST]
    return Found(document, citation, tuple(row[3] for row in sorted(kept, key=lambda row: -row[2])))


def quoted(found: Found) -> Reply:
    """The document's own words, with nothing added to them."""
    title = found.document.title
    intro = {
        "answers": f"“{title}” says this.",
        "whole": f"“{title}” begins like this.",
        "source": f"That came from “{title}”.",
        "missing": f"Nothing in “{title}” uses those words. This is how it begins.",
    }[found.match]
    words = AnswerBlock(
        category="education",
        text=" ".join(found.sentences)[:2400],
        citation_ids=[found.citation.passage_id],
    )
    where = block("education", found.place)
    return Reply("document", [block("education", intro), words, where], routing="local_lookup")


async def explained(question: str, found: Found, model: Model, limits: Limits) -> Result:
    """One request with the quoted sentences and nothing else from the book."""
    sentences = list(found.sentences)
    room = limits.asking - FRAMING - limits.writing_reply
    source = {"title": found.document.title, "place": found.place}
    while True:
        results = {"document": source, "quoted": sentences}
        content = {"task": TASK, "question": question, "results": results}
        messages = asking(WRITE, content)
        if size(messages, []) <= room:
            break
        if len(sentences) < 2:
            raise DomainError("That passage is too long for the AI allowance.")
        sentences.pop()
    reply = await model.converse(messages, [], limits.writing_reply, effort=limits.effort)
    evidence = " ".join([found.document.title, found.place, *sentences])
    checked = check(reply.text, evidence=evidence, question=question)
    result = Result(
        quoted(found).blocks,
        input_tokens=reply.input_tokens,
        output_tokens=reply.output_tokens,
        cost=reply.cost,
        model=reply.model,
    )
    if not checked.text:
        result.failure = "The AI’s answer couldn’t be matched to the document, so it isn’t shown."
        return result
    result.written = True
    words = AnswerBlock(
        category="education", text=checked.text, citation_ids=[found.citation.passage_id]
    )
    # Asked to cite the page, the model has often said it already.
    cited = found.place.split(",")[0].lower() in checked.text.lower()
    where = [] if cited else [block("education", found.place)]
    result.blocks = [words, *where, *([left_out()] if checked.left_out else [])]
    return result
