# ADR-016 — What every run checks, and when it stops

- **Status:** Accepted for the code; the values marked [proposed] are not confirmed by the project's owner yet.
- **Date:** 2026-12-30
- **Decide again:** before the first real customer, and when a check stops good work more than once a week [proposed].

## Context

A review compared the automatic run with the interactive tools. They judged the same ticket differently, some texts passed
a check that should have stopped them, and a run that had started did not notice that the AI was switched off.

## Decisions

1. **One set of rules.** What counts as evidence, as a hidden instruction and as a risky topic is decided in one place
   (`ticket_rules.py`), for both ways of working. A topic that the model names can raise the risk, never lower it.
2. **Amounts are read whole.** "1.234,50 €" and "EUR 1,234.50" are the same amount; another amount is not in the evidence.
   A number that can be read in two
   ways, such as "1.500", equals only a number that is written the same. Plain numbers, durations and percentages are **not**
   checked: every version number and step would be marked.
3. **Copied text of an internal article is refused**, as copied text of an internal note is, and not left to the
   approver [proposed]. Six words in a row count as copied, unless the conversation or a public article holds them, or they
   are a polite sentence. All active articles of the organisation are compared, also those that the person
   may not read. The refusal says only that there is such text, never which.
4. **The switch is asked before every model call and directly before every note** that may hold text of a model. If it was
   turned off meanwhile, everything that the model wrote is dropped and a person gets the ticket. A note without such text is still
   written, so that no ticket is lost.
5. **The time of a run (60 seconds) also limits the model.** A request gets the time that is left. None is started with less
   than 5 seconds [proposed]. Writing the note is not stopped by the clock: it is often the one that calls a person.
6. **An unknown name in a policy file stops the start.** A misspelled rule was a rule that was switched off without a word.
   Names that begin with `x_` are for own remarks.
7. **After a restore nothing is "not sent" or "not applied" by guess.** If the record of a write is missing, the helpdesk is
   asked. If it does not show the write either, a person decides. Only a process that stopped before it sent anything, in a
   database that was not restored, is still recognised without a person.
8. **A failed search is not an empty one.** Note, tool and record say that the search failed. "Nothing found" is said only when a
   search worked.
9. **The form fields that the customer filled in count in the automatic run, too,** masked and marked as text of the
   customer. Only the fields that the connector names as such. Of the others, the record holds the names and never a value.
10. **An article from the helpdesk that looks like an instruction to an AI is not used** until an approver has read this
    text. Of 1,710 made-up tickets, articles and test sentences, 13 were marked, and all 13 hold or describe such an
    instruction on purpose. None was a normal article.
11. **A ticket without a topic counts as low risk.** The automatic run writes only an internal note, and every other signal, such
    as anger, missing data or a hidden instruction, still raises the risk. A topic that the policy does not list gets
    `default_risk`.
12. **A text that was cut says so.** The model sees 4,000 characters of a tool's answer and 8,000 of an article [proposed], then a
    mark. Each text is masked before it is cut.
13. **What the connector was told to read belongs to the record of an answer,** as a hash (`connector_settings`), never as text.
14. **A small database file has a version number,** and an older program refuses a newer file unchanged.
15. **One passed run with a real model does not cover failed ones.** Each complete run of the same state counts, and a failure needs
    a written reason.
16. **Only a connection that was never opened means "not sent".** The connector must be certain of it. The reply then needs a new
    approval, and nothing is unclear. Every other error while sending stays unclear until somebody has looked.
17. **A draft takes links and articles only from our side** [proposed]: from articles, templates and what our own people wrote.
    An error code or an amount of the customer may still be repeated. A hand-over to the second level may also name
    the customer's links, because a colleague reads it.
18. **The draft of an automatic run is searched for risky topics, too** [proposed]. The reason is `draft_topic:` and the topic, so
    that nobody looks for the request in the ticket. Promises about money, guarantees and liability count as well
    (`draft_topic:promise`), because the topics are found by what customers ask for. Times do not count: the rules for
    replies ask a person about "on Monday", and here that would take many ordinary drafts out of the note.
19. **Without internal notes a person is asked instead** [proposed], but only above low risk. A case for every ordinary
    ticket would hide the important ones.
20. **Only the program marks who wrote what** [proposed]. The same mark in a message gets round brackets.

## Options considered

| Option | Why not |
| --- | --- |
| Ask the approver about copied internal text | An approver sees the reply, not the article, so they cannot judge it |
| Compare only the articles that this chat has shown | A text from an earlier chat or a colleague would pass |
| End a run without a note when the AI is switched off | The ticket would be lost until somebody looks into the database |
| Only warn about an unknown name | The warning is one line in a log that nobody reads at the start |
| Mark a suspicious article and still use it | The model reads the instruction all the same |
| Give the model all filled fields | Internal fields would be shown as text of the customer |
| Read the switch once a second in the background | More parts that can fail, and no gain: only calls and notes matter |
| Treat a ticket without a topic as risky | Every ticket that no rule knows would wait for a person, though only an internal note is at stake |

## Consequences

- An internal article that repeats a public text word for word blocks nothing. One that alone holds a useful sentence
  does: say it in other words, or make the article public.
- A request that is stopped by the clock may still cost money. With a daily limit its reservation stays, as
  [ADR-014](ADR-014-daily-money-limit.md) says.
- What the switch cannot do: call back a request to the model or a note that was already sent.
