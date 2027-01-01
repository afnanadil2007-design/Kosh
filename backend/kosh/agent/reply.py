"""What one frame hands back: a few sentences, and what the next question can refer to."""

from dataclasses import dataclass, field

from kosh.agent.contracts import Focus, GoalInputs, Idea, Routing, ScenarioInputs, Suggestion
from kosh.assistant_runtime import AnswerBlock, GoalProposal


@dataclass
class Reply:
    frame: str
    blocks: list[AnswerBlock]
    routing: Routing = "local_guide"
    focus: Focus | None = None
    scenario: ScenarioInputs | None = None
    scenario_cleared: bool = False
    ways: list[GoalInputs] = field(default_factory=list)
    clarifying: bool = False
    # Worked out for one reading of vague words, and says so. A model may still do better.
    guessed: bool = False
    # The whole request was understood, whatever words were in it.
    certain: bool = False
    suggestions: list[Suggestion] = field(default_factory=list)
    goal_proposal: GoalProposal | None = None
    idea: Idea | None = None
    # The known question this was matched to, when the person used other words.
    read_as: str | None = None


def chip(label: str, ask: str | None = None) -> Suggestion:
    return Suggestion(label=label, ask=ask or label)
