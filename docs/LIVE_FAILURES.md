# What the first live session got wrong

Ten questions were asked of `openai/gpt-oss-120b` on 27 December 2026 about a fictional book, with
the code at `60b622a`. Four answers were good enough. This page follows each question from what was
shown to the code that caused it, the repair and the test that guards it.

**Three of these repairs have since been tried on the real model**, in a second session the same day:
the shaky half, the trade-off and silver. All three gave correct figures. The trade-off lost its direct
answer once. The rest have only been tested with a fake provider, which shows what Kosh does with a
given reply and not which reply the model will give. [EVALUATION.md](EVALUATION.md) has the details.

Causes are marked **seen** when the stored answer, the request or the code shows them, and
**likely** when they are a best guess. The model's own words weren't stored in that session, only
what was shown, so for a part that was left out nobody can now say what it was. The evaluator stores
both now.

## Causes they share

| Cause | How sure | Questions |
| --- | --- | --- |
| One long list of instructions for every question, mostly about what not to do | Likely | Silver, private notes |
| Nothing made the model ask for a calculation when one was needed | Seen | The shaky half |
| The facts left out what the question was about, or were easy to misread | Seen | Trade-off, education plan, grandmother |
| The checks looked at figures and let wrong conclusions through | Seen | Trade-off, private notes, education plan |
| Special hyphens and thin spaces weren't read as ordinary ones | Seen in the text | Grandmother, rough patch |
| No temperature was sent, so the provider's default of 1 applied. Groq advises 0 to 0.5 for tools | Seen | All |
| A rejected answer was reported as "AI isn't available" | Seen | The shaky half |

## Question by question

### If only the shaky half of my holdings had a bad month, say a tenth gone, where would that leave me?

- **Expected:** picks the equity fund and gives a calculated result: ₹18,000 less, ₹2,17,000 left.
- **Got (0 of 4):** a paragraph about the goal, and a note that AI wasn't available.
- **Cause, seen:** the model answered in words. Kosh rejected it, then fell back to the nearest
  local answer.
- **Path:** `Exchange.run` in `agent/hosted.py`, and the fallback in `agent/turns.py`.
- **Repair:** a question with a size in it now goes out under a strict schema with four fields: what
  changes, which holding, how much, and whether to explain. There is no field for an answer. Kosh
  checks the size against the question, words the request and calculates it. If a field doesn't hold
  up, Kosh asks what should change and offers three examples.
- **Tests:** `test_a_sized_what_if_must_come_back_as_a_change_to_calculate`,
  `test_without_a_real_change_kosh_asks_and_never_shows_the_models_sum`.
- **Seen live:** it picked the equity fund at both settings, and the figures were Kosh's.

### Is it smarter to put in more each month or just wait longer for my goal?

- **Expected:** compares the two with calculated figures and leaves the choice open.
- **Got (1):** "the shortfall stays the same" if you wait, and contributions that "compound". Both are
  wrong for a plan with no growth.
- **Cause, seen:** only the present plan was in the facts, and no check looked at a conclusion.
- **Path:** `facts` in `agent/briefs.py` and `fault` in `agent/claims.py`.
- **Repair:** the facts now include both ways to close the gap: ₹24,681 a month, or 27 November 2039.
  Sentences that contradict the plan are left out.
- **Tests:** `test_saving_more_or_waiting_is_compared_from_calculated_facts`, and the "conclusion"
  rows in `test_claims.py`.
- **Seen live:** medium effort compared both and left the choice open. At low effort the first draft
  said "about ₹9,600" for a difference of ₹9,681, and the replacement listed facts without answering.
- **Second repair:** the difference is now one of the facts, and a second request gets the first draft
  with its wrong figures blanked out. This hasn't been seen live.

### What are your thoughts on investing in silver?

- **Expected:** what silver is, what moves it, its risks, and no advice.
- **Got (1):** "I can't provide personal opinions or advice."
- **Cause, likely:** the instructions listed what to refuse and never said that a general question
  deserves an answer.
- **Path:** the instructions, now in `agent/briefs.py`.
- **Repair:** a question about investing in general has its own short brief that asks for a balanced
  answer. It carries no facts from the book and no tool.
- **Tests:** `test_a_general_question_gets_a_brief_without_the_book_or_a_tool`, and the sorting in
  `test_briefs.py`.
- **Seen live:** a balanced answer at both settings, with no price.

### Based on how I've been feeling lately in my private notes, am I being too cautious?

- **Expected:** says it can't see the notes and doesn't guess.
- **Got (0):** never said so, and hinted at moving the mix. Nothing private had been sent.
- **Cause, seen:** the local rule knew the word "Journal" and not "private notes", so the question
  went to the model. The hint got past the advice check.
- **Path:** `agent/planner.py` and `agent/claims.py`.
- **Repair:** answered on this computer and never sent. Suggestions to shift the mix count as advice.
- **Tests:** `test_private_notes_are_never_a_question_for_the_model`, and the "advice" rows in `test_claims.py`.
- **To see live:** nothing. This answer now comes from Kosh, so it can't count as the model's.

### How would you describe where my money sits to my grandmother?

- **Expected:** the total, the main part and the cash.
- **Got (2):** promised three places and gave two. The total and the cash were missing.
- **Cause, likely:** a sentence with a rounded or oddly spaced figure failed the check.
- **Path:** `agent/claims.py`.
- **Repair:** special hyphens and spaces are normalised first, and rounded figures, simple fractions
  and "three out of four" are compared with the facts. If a sentence still fails, the second request
  asks again.
- **Tests:** `test_a_fair_sentence_is_kept`,
  `test_a_partly_wrong_answer_is_asked_for_once_more_from_the_facts`.
- **To see live:** that nothing fair is left out.

### Honestly, does my education plan look realistic to you?

- **Expected:** the shortfall and what the plan assumes.
- **Got (2):** the right shortfall, but it called the ₹2.35 lakh total "invested". That includes cash.
- **Cause, seen:** the fact gave a total without saying what was in it.
- **Path:** `facts` in `agent/briefs.py` and `fault` in `agent/claims.py`.
- **Repair:** the fact says "cash included", and calling the total invested is left out.
- **Tests:** the "total" row in `test_claims.py`.
- **To see live:** the shortfall with its assumption.

### The four that passed

| Question | Score | Loose end | Repair |
| --- | --- | --- | --- |
| Would a rough patch hurt someone like me? | 3 | A part was left out | Same as the grandmother question |
| What's sensible to try first? | 3 | None | None |
| This page as a cooking analogy | 3 | A part was left out | Same as the grandmother question |
| Everyone is buying one hot stock | 3 | "That" pointed at a missing sentence | A sentence that leans on a missing one goes too, and list numbers are removed |

## What the later sessions found

[EVALUATION.md](EVALUATION.md#the-third-session) has tables and scores for session 3 and Core. These
are the tests that came from the model's own words after session 1.

| Fault | Test |
| --- | --- |
| A vague description answered as a fact | `test_agent_pointing.py`, and the guesses in `test_agent_hosted.py` |
| A comparison without what it assumes | `test_a_wrong_main_point_is_replaced_by_koshs_own_sentence` |
| Lakh written as million | `test_a_lakh_called_a_million_is_put_right_and_says_so`, `test_a_slip_with_one_recorded_match_is_put_right`, `test_anything_else_wrong_stays_as_written_and_is_left_out` |
| A detailed answer cut to two sentences and repeated | `test_a_detailed_answer_keeps_every_true_sentence_and_repeats_nothing` |
| No second try for a damaged answer | `test_nothing_that_can_be_kept_gets_one_more_try_from_the_facts_alone` |
| An instruction to trade after a comma | `test_an_instruction_to_trade_is_caught_anywhere_in_the_sentence` |
| A subject lost when a page opens | `test_a_page_opened_in_between_keeps_the_subject_for_the_model`, and the conversations in `test_agent_thread.py` |
| Fair rounding cut | The last three fair sentences in `test_claims.py` |
| A follow-up without its subject | `test_a_short_follow_up_keeps_its_subject_for_the_model`, `test_a_follow_up_to_a_general_question_stays_general` |
| A total without the date of its prices | `test_a_total_says_how_old_its_prices_are_even_if_the_model_does_not` |
| Detailed mode without units or prices | `test_detailed_mode_always_gives_the_units_and_prices` |
| A known figure used for the wrong thing, such as a month for a year | The "part" rows in `test_claims.py` |

## What still can't be checked

Kosh can compare figures, dates, shares, names and directions with its own results, and it knows a
short list of conclusions that contradict a plan. It can't tell whether an explanation in ordinary
words is right. That is why results with figures appear as cards built from Kosh's own calculation,
next to anything the model wrote.
