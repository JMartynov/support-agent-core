# Not proven yet

The main points that nobody has tried so far, as of 2026-12-30. "Tested" in the other documents never covers these points. Who settles a
point removes it here and writes the result with its date into the document of the function.

**Maintainer** is the owner of this repository. **Administrator** is the person who runs an installation. No calendar dates
are set; "by when" names the event before which a point has to be settled.

| What | Who | By when |
| --- | --- | --- |
| Use with a real helpdesk and real customers. All tests used made-up tickets on emulators and test systems | Administrator, with the maintainer | Before the first real customer |
| The automatic checks on GitHub: none has run there yet, so Linux, Windows on GitHub and Python 3.15 are open ([#45](https://github.com/JMartynov/support-agent-core/issues/45)) | Maintainer | When GitHub Actions is switched on |
| The emergency steps by hand: switch off, change a key, restore a backup. Only an automated rehearsal passed ([practice sheet](runbook-practice.md), [#2](https://github.com/JMartynov/support-agent-core/issues/2)) | Maintainer or deputy | Before the first real customer |
| The ticket chat in the Claude desktop app; automated tests use Claude Code ([#3](https://github.com/JMartynov/support-agent-core/issues/3)) | Maintainer | Before the first release |
| How often the model that judges answers is wrong. People have not labelled the fifty answers yet, so it stays off ([#47](https://github.com/JMartynov/support-agent-core/issues/47)) | Two people | Before the judge is switched on |
| How often the second AI model is wrong on real scenes. This one **is** used; the report shows its result apart from that of the program. Measured on 31 December 2026 with claude-opus-5-6: it found 12 of 12 planted faults and accepted 3 of 3 records without one. These records are short and their faults are plain, so real scenes can be harder. Repeat: `python -m saf_testkit.guided.judge_faults` | Maintainer | Before a release relies on it |
| A release with [docs/maintaining.md](maintaining.md), done by somebody else than the author of the page | A second person | Before the first release |
| [Articles from corrections](article-drafts.md) with a real model and a real helpdesk | Maintainer | Before it is switched on for a real helpdesk |
| [Ticket changes](ticket-changes.md) on a real helpdesk, and an independent security review of them | Administrator; somebody who did not build them | Before they are switched on outside a test system |
| [A released picture](release-a-picture.md) in a real Claude session | Maintainer | Before the function is switched on for a real helpdesk |
| Attachments, customer replies and stored texts in the [emergency exercises](runbook.md#exercises) | Maintainer or deputy | Before the first real customer |

The connectors and the osTicket plugin have lists of their own:
[HubSpot](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/not-proven-yet.md),
[osTicket](https://github.com/JMartynov/adapter-osticket/blob/main/docs/osticket-connector.md#not-proven-yet),
[plugin](https://github.com/JMartynov/osticket-ai-bridge/blob/main/docs/not-proven-yet.md).
