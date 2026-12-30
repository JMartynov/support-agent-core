"""Everything that must hold for a ticket and a text, at preparing *and* at sending time."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import groupby
from operator import attrgetter

from saf_adapter_sdk import (
    AdapterConfigError,
    CustomerReplyAdapter,
    ReplyContext,
    TicketSystemAdapter,
    unstorable_in,
)

from ..config import CoreSettings
from ..fsm.flags import configured_flags
from ..guardrails.normalize import normalize
from ..guardrails.pii_strip import strip_pii
from ..guardrails.prompt_boundary import detect_prompt_injection
from ..guardrails.rule_text import has_cut_text
from ..guardrails.text_rules import TEXT_RULE_LIMIT
from ..identity import article_hash
from ..knowledge.engine import KnowledgeEngine
from ..llm_router.kill_switch import OrgKillSwitch
from ..models import AuthContext, DraftReplyProposal, KnowledgeHit
from ..policy.engine import PolicyInput, decide, topic_risk
from ..policy.sensitive_requests import Said
from ..policy.topics import detect_stop_topics, guess_topic, topic_scores
from .checks import Listed, OwnWriting, ReplyFacts, Source, TextFindings, text_findings
from .config import RepliesConfig
from .language import is_supported
from .models import ReplyRefused
from .supported_skips import only_supported_skips
from .text_shape import fold

#: No keyword of the configuration says what the customer writes about.
TOPIC_UNKNOWN = "topic_unknown"

_RISK_ORDER = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}


#: The line above a quoted mail; an adapter may give the whole mail on one line.
_QUOTE_STARTS = re.compile(r"\bon\b[^\n]{4,120}? wrote:|-{2,20} ?original message", re.I)


def _own_words(body: str) -> str:
    """A message without the quotes that can be recognised. It may lose more than the quote, so
    use it only where less text is the stricter reading."""
    start = _QUOTE_STARTS.search(body)
    return normalize(body[: start.start()] if start else body)


def _readings(raw: str) -> tuple[str, str, str, str]:
    """The text as it is, without markup and quotes, and both with look-alike letters replaced."""
    normal = normalize(raw)
    return raw, normal, fold(raw), fold(normal)


def _every_reading(raw: str) -> str:
    return "\n".join(_readings(raw))


def _said(context: ReplyContext) -> list[Said]:
    """Subject and messages with their authors, once for every reading. What one side wrote in a
    row stays one text."""
    turns: list[Said] = [Said(context.subject, "customer")]
    for entry in context.entries:
        if entry.kind in ("client", "staff"):
            turns.append(Said(entry.body, "support" if entry.kind == "staff" else "customer"))
    runs = [
        (by, _readings("\n".join(turn.text for turn in run)))
        for by, run in groupby(turns, key=attrgetter("by"))
    ]
    return [Said(texts[i], by) for i in range(4) for by, texts in runs]


@dataclass(frozen=True)
class ReplyRules:
    """Identity, policy and switch; all from the local configuration, never from a tool call."""

    auth: AuthContext
    settings: CoreSettings
    #: ``None`` (no kill-switch file) means replies are off.
    kill_switch: OrgKillSwitch | None
    replies: RepliesConfig

    def __post_init__(self) -> None:
        policy = self.settings.policy
        silent = [t for t in policy.stop_topics_high if not policy.topic_keywords.get(t)]
        if silent or not policy.stop_topics_high:
            raise AdapterConfigError(
                "customer_replies needs topic_keywords for every stop topic; missing: "
                + (", ".join(silent) or "stop_topics_high")
            )


class ReplyGate:
    def __init__(
        self,
        adapter: TicketSystemAdapter,
        knowledge: KnowledgeEngine,
        rules: ReplyRules,
        now: Callable[[], datetime],
    ) -> None:
        self.adapter = adapter
        self.knowledge = knowledge
        self.rules = rules
        self.now = now

    # ------------------------------------------------------------------ switches
    def require_enabled(self) -> None:
        switch = self.rules.kill_switch
        tenant = self.rules.auth.tenant_id
        if switch is None or not switch.are_customer_replies_enabled(tenant):
            raise ReplyRefused("customer_replies_off")

    async def port(self) -> CustomerReplyAdapter:
        """The adapter's reply methods; refused without the capability."""
        adapter = self.adapter
        caps = await adapter.get_capabilities()
        if not caps.supports_customer_replies or not isinstance(adapter, CustomerReplyAdapter):
            raise ReplyRefused("adapter_has_no_customer_replies")
        return adapter

    async def context(self, ticket_id: str, own_notes: Collection[str]) -> ReplyContext:
        """The current conversation, if the switches are on and the ticket is in scope."""
        self.require_enabled()
        port = await self.port()
        context = await port.get_reply_context(ticket_id, own_notes)
        scope = context.acl_scope
        if scope is not None and scope not in self.rules.auth.acl_scopes:
            raise ReplyRefused("acl_scope_denied")
        return context

    async def lost_characters(self, text: str) -> list[str]:
        """What the helpdesk would not keep: the customer must get the text that was approved."""
        caps = await self.adapter.get_capabilities()
        return unstorable_in(text, caps.unstorable_characters)

    # ------------------------------------------------------------------ ticket and text
    async def stop_reasons(self, context: ReplyContext, reply_text: str) -> list[str]:
        """Why this ticket must go to a person: size, language, stop topic, flag, hold, injection,
        credential, risk. Runs in a worker thread, so other tickets are served between patterns."""
        size = len(context.subject) + sum(len(e.body) for e in context.entries)
        size += sum(len(value) for _, value in context.customer_fields)
        if size > self.rules.replies.max_checked_chars:
            return ["conversation_too_long"]  # before any pattern sees it
        if has_cut_text([context.subject, *(e.body for e in context.entries)]):
            return [TEXT_RULE_LIMIT]  # the rules would not see everything
        return await asyncio.to_thread(self._stop_reasons, context, reply_text)

    def _unsupported_language(self, context: ReplyContext, reply_text: str) -> bool:
        texts = [normalize(e.body) for e in context.entries if e.kind == "client"]
        languages = self.rules.replies.languages
        return not all(is_supported(t, languages) for t in [*texts, reply_text])

    def _riskiest_topic(self, customer: str) -> str | None:
        """Of all topics the customer's text has words of, not only the most frequent one: a mail
        may quote our own answer, often without any mark, and its words must not outvote the
        customer's. A quote may raise the risk; that costs a hand-over only."""
        keywords = self.rules.settings.policy.topic_keywords
        rules = self.rules.settings.policy_rules()
        return max(
            topic_scores(customer, keywords),
            key=lambda topic: _RISK_ORDER[topic_risk(topic, rules)],
            default=None,
        )

    def _stop_topics(self, context: ReplyContext, reply_text: str) -> tuple[str, ...]:
        """Each reading of the reply on its own: in one text the first would stand before the
        second, and its words would count as said before."""
        policy, said = self.rules.settings.policy, _said(context)
        found = [
            detect_stop_topics(said, policy.topic_keywords, policy.stop_topics_high, reading)
            for reading in dict.fromkeys((reply_text, fold(reply_text)))
        ]
        return tuple(dict.fromkeys(topic for topics in found for topic in topics))

    def _stop_reasons(self, context: ReplyContext, reply_text: str) -> list[str]:
        policy = self.rules.settings.policy
        messages = [e.body for e in context.entries if e.kind in ("client", "staff")]
        raw = "\n".join([context.subject, *messages])
        ticket = _every_reading(raw)
        reply = f"{reply_text}\n{fold(reply_text)}"
        text = f"{ticket}\n{reply}"
        # The risk follows from what the customer wrote: neither the proposed text nor our own
        # earlier messages may raise or lower it.
        asked = [e.body for e in context.entries if e.kind == "client"]
        customer = _every_reading("\n".join([context.subject, *asked]))
        topic = self._riskiest_topic(customer)
        credentials = set(self.rules.settings.credential_redaction_kinds)
        signals = PolicyInput(
            topic=topic,
            detected_stop_topics=self._stop_topics(context, reply_text),
            prompt_injection=detect_prompt_injection(text),
            legal_or_billing_hold=context.is_legal_or_billing_hold,
            credential_pasted=bool(credentials & set(strip_pii(raw).kinds)),
        )
        decision = decide(signals, self.rules.settings.policy_rules())
        topics = [topic, *(guess_topic(t, policy.topic_keywords) for t in (customer, text))]
        flags = configured_flags(topics, False, policy.topic_flags)
        allowed = ("LOW", self.rules.replies.max_risk)
        found = list(decision.reasons) if decision.risk_level not in allowed else []
        own = _every_reading("\n".join([context.subject, *map(_own_words, asked)]))
        rated = asked and guess_topic(own, policy.topic_keywords)
        if not rated and self.rules.replies.max_risk == "LOW":
            found.append(TOPIC_UNKNOWN)  # nobody has rated it, so it is not known to be LOW
        if self._unsupported_language(context, reply_text):
            found.append("unsupported_language")
        return [*found, *flags]

    async def findings(
        self, draft: DraftReplyProposal, context: ReplyContext, own: OwnWriting
    ) -> TextFindings:
        hits = self._articles(draft)
        articles = [Source(hit.kb_id, f"{hit.title}\n\n{hit.body}") for hit in hits]
        sources = [*articles, *await self._templates(draft)]
        texts = await asyncio.to_thread(self.knowledge.article_texts, self.rules.auth.tenant_id)
        replies = self.rules.replies
        domains = tuple(d.lower().rstrip(".") for d in replies.allowed_domains)
        found = await asyncio.to_thread(
            text_findings,
            draft,
            replace(ReplyFacts.of(context, own), articles=texts),
            sources,
            Listed(domains, replies.harmless_names, replies.languages),
        )
        public = "\n\n".join(article.text for article in articles)  # templates do not count
        return replace(
            found,
            cited={hit.kb_id: article_hash(hit.title, hit.body) for hit in hits},
            only_supported_skips=only_supported_skips(draft.text, found.doubts, public),
        )

    def _articles(self, draft: DraftReplyProposal) -> list[KnowledgeHit]:
        """Cited articles the *customer* may see: public, active, in date, in scope."""
        return self.knowledge.admitted_articles(
            draft.cited_kb_ids, self.rules.auth, "public", self.now()
        )

    async def _templates(self, draft: DraftReplyProposal) -> list[Source]:
        cited = set(draft.cited_template_ids)
        if not cited:
            return []
        found = [t for t in await self.adapter.list_templates() if t.template_id in cited]
        return [Source(t.template_id, f"{t.title}\n\n{t.body}") for t in found if t.enabled]
