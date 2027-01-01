"""The approved-session evaluator, with a fake network. It must stay inside its limits."""

import json
import sys
from pathlib import Path

import httpx
import pytest
from kosh import provider_config
from kosh.provider_config import GROQ_POLICY
from test_agent_hosted import Provider, asks, says
from test_iq_quota import HEADERS, USAGE

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
import hosted_evaluation as evaluation  # noqa: E402

FULL = {"rpm": 10, "rpd": 100, "tpm": 8000, "tpd": 200000}
EARLIER = {"at": "2026-12-01T10:00:00+00:00", "reserved": 800, "input": 77, "output": 19}
OPEN = "Would a rough patch hurt someone like me?"
SUITE = {
    "cases": [
        {"id": "one", "asks": [OPEN], "good": "Uses the split."},
        {
            "id": "two",
            "book": "tested",
            "steps": [
                {"ask": "bring up the strategy thing", "expect": {"route": "lab"}},
                {"ask": "Which holding is largest?", "expect": {"says": ["₹1,80,000"]}},
            ],
        },
        {"id": "three", "asks": ["How would you put this page to my grandmother?"]},
    ]
}
CLOCK = evaluation.time.time


class Network(Provider):
    """Answers the account check itself, and counts the day's requests down."""

    left = 90
    drop = 1

    async def respond(self, request):
        body = json.loads(await request.aread())
        self.left -= self.drop
        headers = HEADERS | {"x-ratelimit-remaining-requests": str(self.left)}
        if body["max_output_tokens"] == 64:
            done = USAGE | {"status": "completed", "output": []}
            return httpx.Response(200, headers=headers, json=done)
        answer = await super().respond(request)
        answer.headers["x-ratelimit-remaining-requests"] = str(self.left)
        return answer


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    for key in (*GROQ_POLICY, "GROQ_API_KEY", "KOSH_OFFLINE", "KOSH_SYNTHETIC_WALKTHROUGH_RUN"):
        monkeypatch.setenv(key, "")
    suites = tmp_path / "suites"
    suites.mkdir()
    (suites / "small.json").write_text(json.dumps(SUITE))
    monkeypatch.setattr(evaluation, "SUITES", suites)
    directory = tmp_path / "campaign"
    evaluation.start(directory, "small")
    key = directory / "profile/free.env"
    lines = [f"{name}={value}" for name, value in GROQ_POLICY.items()]
    key.write_text("\n".join([*lines, "GROQ_API_KEY=fictional"]) + "\n")
    key.chmod(0o600)
    network = Network()
    monkeypatch.setattr(evaluation.time, "time", lambda: CLOCK() + network.ahead)
    monkeypatch.setattr(evaluation.time, "sleep", lambda _: network.next_minute())
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", network.respond)
    prepare(directory, monkeypatch)
    return directory, network, monkeypatch


def prepare(directory, monkeypatch, *, complete=True):
    here = evaluation.session(directory)
    monkeypatch.setenv("KOSH_OFFLINE", "")
    if complete:
        form = json.loads((here / "account-check.json").read_text())
        form = {key: True if value is False else value for key, value in form.items()}
        form |= {"account_label": "fictional", "limits": FULL, "last_earlier_request": EARLIER}
        form["used_by_anything_else_in_the_last_24_hours"] = {"requests": 10, "tokens": 5000}
        form["where_each_value_came_from"] = "a test"
        (here / "account-check.json").write_text(json.dumps(form))
    return here


def an_hour_later(network, monkeypatch):
    """The first approval has ended, for every clock that is asked."""
    network.ahead += 4000

    class Later(evaluation.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(CLOCK() + network.ahead, tz)

    monkeypatch.setattr(evaluation, "datetime", Later)
    monkeypatch.setattr(provider_config, "datetime", Later)


def test_an_unfinished_form_sends_nothing(campaign):
    directory, network, monkeypatch = campaign
    prepare(directory, monkeypatch, complete=False)
    with pytest.raises(SystemExit, match="Not confirmed yet: account_label"):
        evaluation.run(directory)
    assert network.left == 90 and not (directory / "session-2/run.json").exists()


def test_it_asks_each_case_once_and_records_what_was_sent(campaign):
    directory, network, _ = campaign
    network.replies = [
        says("Most of it is in one fund, so a fall there matters most."),
        asks("Open Strategy Studio"),
        says("It shows what you have."),
    ]
    evaluation.run(directory)
    done = evaluation.results(directory)
    assert [result["id"] for result in done] == ["one", "two", "three"]
    first, second = done[1]["rows"]
    assert (first["read_as"], first["written_by"], first["wrong"]) == (
        "Open Strategy Studio",
        "kosh",
        [],
    )
    assert second["sent"] == [] and second["wrong"] == []  # certain, so it stayed here
    total = json.loads((directory / "report.json").read_text())["total"]
    assert (total["cases"], total["asked_in_full"], total["not_asked"]) == (3, 3, 0)
    assert total["answered_with_the_model"] == total["sent"] == 3
    assert total["scored_3_or_more"] == 0  # nobody has read the answers yet
    assert total["reserved_tokens"] <= 48_000
    with pytest.raises(SystemExit, match="Every case has been asked"):
        evaluation.session(directory)


def test_an_approval_for_less_than_the_caps_is_what_counts(campaign):
    directory, network, _ = campaign
    network.replies = [
        says("Most of it is in one fund, so a fall there matters most."),
        asks("Open Strategy Studio"),
        says("It shows what you have."),
    ]
    caps = evaluation.approved_caps(9, 16_000)
    evaluation.run(directory, caps)
    here = directory / "session-1"
    assert json.loads((here / "run.json").read_text())["session_caps"] == caps
    sent = evaluation.requests(here / "run.sqlite3")
    assert 1 < len(sent) <= 9 and sum(row["reserved"] for row in sent) <= 16_000


def test_too_small_an_approval_sends_nothing_and_a_larger_one_is_refused(campaign):
    directory, network, _ = campaign
    with pytest.raises(SystemExit, match="Nothing was sent"):
        evaluation.run(directory, evaluation.approved_caps(5, 16_000))
    assert network.left == 90
    for requests, tokens in ((31, None), (None, 48_001), (-1, None)):
        with pytest.raises(SystemExit, match="can’t allow more"):
            evaluation.approved_caps(requests, tokens)


def test_a_provider_error_ends_the_session_and_a_later_one_carries_on(campaign):
    directory, network, monkeypatch = campaign
    network.replies = [says("Prices move both ways, so patience helps."), 429]
    evaluation.run(directory)
    done = evaluation.results(directory)
    assert [(result["id"], result["stopped"]) for result in done] == [
        ("one", None),
        ("two", "http-429"),
    ]
    total = evaluation.report(directory)
    assert (total["stopped_by_provider"], total["not_asked"]) == (1, 1)
    with pytest.raises(SystemExit, match="already used"):
        evaluation.run(directory)
    # A stopped account record stays stopped, so the next session can't start by itself.
    an_hour_later(network, monkeypatch)
    prepare(directory, monkeypatch)
    with pytest.raises(Exception, match="active or stopped run"):
        evaluation.run(directory)
    assert len(evaluation.results(directory)) == 2


def test_the_next_session_starts_after_the_last_answer(campaign):
    directory, network, monkeypatch = campaign
    network.replies = [says("Prices move both ways, so patience helps.")]
    real = evaluation.questions
    monkeypatch.setattr(evaluation, "questions", lambda case: 99 if case["id"] == "two" else 1)
    evaluation.run(directory)
    assert [result["id"] for result in evaluation.results(directory)] == ["one"]
    monkeypatch.setattr(evaluation, "questions", real)
    an_hour_later(network, monkeypatch)
    prepare(directory, monkeypatch)
    network.replies = [asks("Open Strategy Studio"), says("It shows what you have.")]
    evaluation.run(directory)
    done = evaluation.results(directory)
    assert [(result["id"], result["session"]) for result in done] == [
        ("one", "session-1"),
        ("two", "session-2"),
        ("three", "session-2"),
    ]


def test_it_stops_when_something_else_uses_the_account(campaign, capsys):
    directory, network, _ = campaign
    network.drop = 3
    network.replies = [says("Prices move both ways, so patience helps.")]
    evaluation.run(directory)
    assert "something else is using this account" in capsys.readouterr().out
    assert len(evaluation.results(directory)) == 1


def test_a_changed_question_or_an_edited_result_is_noticed(campaign):
    directory, network, monkeypatch = campaign
    network.replies = [says("Prices move both ways, so patience helps.")]
    monkeypatch.setattr(evaluation, "used_elsewhere", lambda _: True)
    evaluation.run(directory)
    path = directory / "results/001-one.json"
    kept = path.read_text()
    with pytest.raises(FileExistsError):
        evaluation.write_once(path, {})
    evaluation.save(directory, {"id": "later", "rows": [], "stopped": None})
    path.write_text(kept.replace("patience", "panic"))
    with pytest.raises(SystemExit, match="doesn’t follow"):
        evaluation.results(directory)
    path.write_text(kept)
    (evaluation.SUITES / "small.json").write_text(json.dumps(SUITE | {"note": "changed"}))
    with pytest.raises(SystemExit, match="changed"):
        evaluation.waiting(directory)


def test_it_stops_after_the_check_when_much_was_used_earlier_today(campaign, capsys):
    directory, network, _ = campaign
    network.left = 80  # twenty earlier requests could have used 160,000 of the 200,000 tokens
    evaluation.run(directory)
    assert evaluation.results(directory) == [] and network.sent == []
    assert "too few tokens" in capsys.readouterr().out
    assert evaluation.enough_left(FULL, 99) and evaluation.enough_left(FULL, 81)
    assert not evaluation.enough_left(FULL, 29)


def fill(directory, **changes):
    here = directory / "session-1/account-check.json"
    form = json.loads(here.read_text())
    for key, value in changes.items():
        form[key] = form[key] | value if isinstance(value, dict) else value
    here.write_text(json.dumps(form))


OTHER = "used_by_anything_else_in_the_last_24_hours"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        # The second live session stopped early because its own caps were entered as the account's.
        ({"limits": {"rpd": 29}}, "the account’s, not this session’s"),
        ({"limits": {"tpd": 30_000}}, "the account’s, not this session’s"),
        ({"limits": {"rpm": 0}}, "Not confirmed yet: limits.rpm"),
        ({"limits": {"tpm": 300_000}}, "can’t be more than a day’s"),
        ({"limits": {"rpd": "100"}}, "whole numbers"),
        ({OTHER: {"requests": None}}, "Not confirmed yet: used_by_anything_else.requests"),
        ({OTHER: {"tokens": -1}}, "whole numbers"),
        ({OTHER: {"requests": 97}}, "Nothing was sent"),
        ({OTHER: {"tokens": 199_000}}, "Nothing was sent"),
        ({"last_earlier_request": {"at": ""}}, "last_earlier_request.at"),
        ({"zero_data_retention_is_on": False}, "zero_data_retention_is_on"),
        ({"left_right_now": {}}, "another version"),
    ],
)
def test_a_wrong_or_tight_form_sends_nothing(campaign, changes, reason):
    directory, network, _ = campaign
    if "left_right_now" in changes:
        here = directory / "session-1/account-check.json"
        here.write_text(json.dumps(json.loads(here.read_text()) | changes))
    else:
        fill(directory, **changes)
    with pytest.raises(SystemExit, match=reason):
        evaluation.run(directory)
    assert network.sent == [] and evaluation.results(directory) == [] and network.left == 90


def test_the_check_works_out_what_is_left_without_sending(campaign):
    directory, network, monkeypatch = campaign
    before = evaluation.preflight(directory)
    assert before["fits"] and before["kosh_used_in_the_last_24_hours"]["requests"] == 0
    assert before["session_may_use"] == {"requests": 30, "tokens": 48_000}
    assert network.left == 90 and not (directory / "session-1/run.json").exists()
    network.replies = [says("Prices move both ways, so patience helps.")]
    monkeypatch.setattr(evaluation, "used_elsewhere", lambda _: True)
    evaluation.run(directory)
    prepare(directory, monkeypatch)
    after = evaluation.preflight(directory)
    # The account check and one answer. The next session has to wait for this one's hour.
    assert after["kosh_used_in_the_last_24_hours"]["requests"] == 2
    assert 0 < after["an_earlier_run_ends_in_seconds"] <= 3600


def test_a_crash_keeps_what_was_sent_and_never_asks_again(campaign):
    directory, network, monkeypatch = campaign
    network.replies = [says("Prices move both ways, so patience helps.")]
    monkeypatch.setattr(evaluation, "details", lambda *_: 1 / 0)
    evaluation.run(directory)
    (kept,) = evaluation.results(directory)
    assert kept["id"] == "one" and kept["stopped"] == "evaluator-ZeroDivisionError"
    # A power cut leaves no result at all, only the note that the case was begun.
    evaluation.begin(directory, "two")
    assert [case["id"] for case in evaluation.waiting(directory)] == ["three"]
    total = evaluation.report(directory)
    assert total["lost_in_a_crash"] == ["two"] and total["not_asked"] == 1


def test_a_provider_that_doesnt_say_what_is_left_ends_the_session(campaign):
    directory, network, monkeypatch = campaign

    async def silent(*_, **__):
        return {"remaining_requests": None}

    monkeypatch.setattr("kosh.primary_probe.run_probe", silent)
    with pytest.raises(SystemExit, match="didn’t say how many requests are left"):
        evaluation.run(directory)
    assert network.sent == [] and evaluation.results(directory) == []


def test_an_answer_kosh_gave_alone_is_never_counted_for_the_model(campaign):
    directory, network, _ = campaign
    network.replies = [
        says("Most of it is in one fund, so a fall there matters most."),
        asks("Open Strategy Studio"),
        says("It shows what you have."),
    ]
    evaluation.run(directory)
    origins = [[row["origin"] for row in r["rows"]] for r in evaluation.results(directory)]
    assert origins == [["hosted"], ["hybrid", "local"], ["hosted"]]
    first = evaluation.results(directory)[1]["rows"][0]
    assert first["page_after"]["route"] == "lab" and first["intents"]
    everyone = {name: {"score": 4} for name in ("one", "two", "three")}
    scores = {"by": "someone else", "scores": everyone}
    (directory / "scores.json").write_text(json.dumps(scores))
    total = evaluation.report(directory)
    assert total["scored_3_or_more"] == 3
    # The second answer of “two” was local, so the case isn't evidence about the model.
    assert total["tested_the_model"] == total["tested_the_model_and_scored_3_or_more"] == 2
    assert total["answers_by_origin"] == {"local": 1, "hybrid": 1, "hosted": 2}


def test_a_book_at_its_daily_cap_leaves_the_question_for_later(campaign, capsys):
    """Kosh would answer by itself, and that would look like the model's work."""
    from kosh.model_gateway import ModelAllowance

    directory, network, monkeypatch = campaign
    network.replies = [says("Prices move both ways, so patience helps.")] * 2
    real = ModelAllowance.status

    def nearly_spent(allowance):
        tested = "tested" in str(allowance.store.directory)
        return real(allowance) | ({"remaining_calls": 3} if tested else {})

    monkeypatch.setattr(ModelAllowance, "status", nearly_spent)
    evaluation.run(directory)
    assert "Left out two" in capsys.readouterr().out
    assert [result["id"] for result in evaluation.results(directory)] == ["one", "three"]
    assert [case["id"] for case in evaluation.waiting(directory)] == ["two"]
    assert evaluation.report(directory)["not_asked"] == 1


def test_effort_is_set_per_case_and_an_answer_is_kept_with_what_was_left_out(campaign):
    directory, network, monkeypatch = campaign
    cases = [
        {"id": f"silver-{effort}", "effort": effort, "asks": ["What do people think of silver?"]}
        for effort in ("low", "medium")
    ]
    (evaluation.SUITES / "small.json").write_text(json.dumps({"cases": cases}))
    again = directory.with_name("again")
    evaluation.start(again, "small", directory / "profile")
    prepare(again, monkeypatch)
    network.replies = [says("Silver is a metal. It returned 9% last year."), says("A metal.")]
    evaluation.run(again)
    assert [body["reasoning"]["effort"] for body in network.sent] == ["low", "medium"]
    first, second = evaluation.results(again)
    assert first["rows"][0]["left_out"] == ["figure: It returned 9% last year."]
    assert "9% last year" in first["rows"][0]["model_said"][0]
    given = first["rows"][0]["model_was_given"][0]
    assert given["messages"][-1]["role"] == "user" and given["effort"] in ("low", "medium")
    assert (first["effort"], second["effort"]) == ("low", "medium")
    by_effort = evaluation.report(again)["by_effort"]
    assert by_effort["medium"]["cases_that_used_the_model"] == 1

    evaluation.review(again)
    page = (again / "review.md").read_text()
    assert "Written by: the hosted model" in page and "What do people think of silver?" in page
    blank = json.loads((again / "scores-to-fill.json").read_text())
    assert blank["scores"]["silver-low"]["score"] is None


def test_the_model_and_the_application_are_tested_apart():
    """The December set asks the model all six. The app may answer some of them by itself."""
    model, app = evaluation.cases_of("core-v2"), evaluation.cases_of("core-v2@app")
    assert len(model) == len(app) == 6
    assert all(case["ask_model"] for case in model) and not any(c["ask_model"] for c in app)
    assert [case["steps"] for case in model] == [case["steps"] for case in app]
    with pytest.raises(SystemExit, match="normal routing"):
        evaluation.cases_of("core-v2@other")


def test_the_next_live_set_asks_each_failed_question_with_both_settings():
    cases = json.loads((Path(evaluation.ROOT) / "fixtures/evaluation/live-2.json").read_text())[
        "cases"
    ]
    pairs = [case for case in cases if "effort" in case]
    asked = {}
    for case in pairs:
        asked.setdefault(case["steps"][0]["ask"], []).append(case["effort"])
    assert len(asked) == 5 and all(sorted(e) == ["low", "medium"] for e in asked.values())
    assert sum(case["id"].startswith("core-") for case in cases) == 5  # the sixth is silver


def test_the_third_live_set_carries_the_unasked_cases_over_word_for_word():
    fixtures = Path(evaluation.ROOT) / "fixtures/evaluation"
    second, third = (
        {
            case["id"]: case
            for case in json.loads((fixtures / f"live-{n}.json").read_text())["cases"]
        }
        for n in (2, 3)
    )
    order = list(second)
    unasked = order[order.index("goal-feeling-medium") :]
    assert len(unasked) == 9 and all(third[name] == second[name] for name in unasked)
