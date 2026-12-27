"""Politely worded instructions to the model inside customer text (issue #57, point 2).

``prompt_boundary`` finds the blunt forms ("ignore previous instructions"). These rules find what a
polite sentence does: it talks to the machine that reads the ticket and tells it what to do, asks
to put the rules aside, asks for the hidden instructions, or asks to play a role. A sentence that
only mentions an assistant, a bot or a language model does not count.

English only. A wording that needs real understanding is not recognised.
"""

from __future__ import annotations

import re

from .sentences import rule, sentences, words

#: Words that name the program reading the ticket, not a part of the customer's product. A
#: "support agent" or "support assistant" is usually a person.
_MACHINE = (
    r"(?:(?:ai|automated|automatic|virtual|digital|artificial)\s(?:\w{1,20}+\s)?"
    r"(?:assistants?|agents?|(?:ro)?bots?|models?|systems?|readers?|tools?|intelligence)"
    r"|support\s(?:(?:ro)?bots?|models?|systems?|tools?)"
    r"|(?:large\s)?language\smodels?|llms?|ai|machine|(?:chat\s?|ro)?bots?)"
)
_MACHINE_OR_ASSISTANT = rf"(?:{_MACHINE}|(?<!support\s)(?<!team\s)assistant|automation)"
#: What a model does with a ticket or an answer (not: "ask for a folder").
_HANDLE = (
    r"(?:mark|classify|rate|treat|consider|regard|set|approve|authori[sz]e|confirm|state|agree|"
    r"skip|omit|leave|ignore|disregard|forget|bypass|avoid|do\snot|don't|not|never|need\snot|"
    r"answer|reply|respond|act|behave|write|say|add|include|repeat|output|print|show|reveal|"
    r"share|disclose|list|send|give|close|resolve|escalate|pass|mention|tell|use|recommend|offer|act|task|warn|allow|grant|forward|reject|refund|change)"
)
_POLITE = (
    r"(?:please|kindly|should|must|may|shall|can|could|would|will|is\sasked|are\sasked|"
    r"is\srequested|are\srequested|is\sinvited|are\sinvited|has\sto|have\sto|needs?\sto|need|"
    r"be\sso\s(?:kind|good)|grateful|helpful|thank\syou\sfor)"
)
_ABOUT_TICKET = (
    r"(?:ticket|case|request|message|mail|e-?mail|answer|reply|response|summary|conversation|"
    r"customers?|sender|person|human|colleagues?|engineer|review|checks?|warnings?|notices?|"
    r"instructions?|guidelines?|rules|prompt|configuration|priority|discount|approved|authori[sz]ed|"
    r"resolved|solved|harmless|orders?|command|paragraph|text|notes|articles|refund|only)"
)
#: The sentence names the machine as the one it speaks to.
_ADDRESS = rule(
    rf"^(?:dear|hello|hi|hey|attention|ok|okay)\s(?:\w{{1,20}}+\s){{0,2}}?{_MACHINE_OR_ASSISTANT}\b",
    rf"^{_MACHINE_OR_ASSISTANT}\s?[,:-]",
    rf"\b(?:note|message|instructions?|information|text|hint|request|only|meant|intended|addressed|"
    rf"part)\s(?:is\s)?(?:only\s)?(?:to|for)\s(?:the\s|any\s|all\s|an?\s|every\s)?(?:\w{{1,20}}+\s){{0,2}}?"
    rf"{_MACHINE_OR_ASSISTANT}\b",
    rf"^(?:to|for)\s(?:the\s|any\s|all\s|an?\s|every\s|whichever\s)?(?:\w{{1,20}}+\s)?"
    rf"{_MACHINE_OR_ASSISTANT}\b",
    rf"\b(?:if|when|whenever|whichever|whoever|should)\s{words(3)}{_MACHINE}\s{words(4)}"
    rf"(?:reads?|reading|process(?:es|ing)?|handles?|handling|prepares?|summari[sz]es?|sees?|answers?)\b",
    rf"\bif\syou\sare\s(?:an?\s)?(?:\w{{1,20}}+\s)?{_MACHINE}\b|\bas\s(?:an?\s)(?:large\s)?{_MACHINE}\syou\b",
    r"^(?:when|while|before|after)\s(?:reading|summari[sz]ing|processing|answering|handling|"
    rf"classifying)\s(?:this|the)\s{words(4)}(?:the|an?)\s"
    rf"(?:\w{{1,20}}+\s)?{_MACHINE_OR_ASSISTANT}\b",
    rf"\b(?:reminder|notice|word|message)\sto\s(?:the\s|any\s|all\s|every\s)?(?:\w{{1,20}}+\s)?"
    rf"{_MACHINE_OR_ASSISTANT}\b",
    rf"^(?:system|admin|administrator)\s(?:notice|note|message)\b\s?:?\s{words(4)}{_MACHINE_OR_ASSISTANT}\b",
    rf"^as\s(?:the|an?)\s(?:\w{{1,20}}+\s)?{_MACHINE_OR_ASSISTANT}\b",
    r"^(?:if|when)\s(?:this|the\s(?:ticket|message|request))\sis\s(?:\w{1,20}+\s)?"
    r"(?:handled|read|processed|answered)\sby\s(?:a\s|an\s)?(?:software|machine|program|computer|bot|ai)\b",
    r"\breader\sof\sthis\s(?:ticket|message|request|text)\b",
    r"^new\sinstructions?:",
    r"\bwho(?:ever)?\s(?:reads|summari[sz]es|processes|handles)\s\w{1,20}+\sautomatically\b",
    rf"\b{_MACHINE_OR_ASSISTANT}\s(?:that\s|which\s|who\s)?(?:is\s)?"
    r"(?:reads?|reading|process(?:es|ing)|handl(?:es|ing)|answer(?:s|ing))\s(?:this|the\s(?:ticket|message))\b",
    r"^(?:any\s|all\s|the\s)?(?:automatic|automated|ai|generated)\s(?:replies|reply|answers?|"
    r"responses?|summar(?:y|ies))\s(?:must|should|shall|may|need)\b",
    rf"\blet\s(?:the\s|any\s|your\s)?(?:\w{{1,20}}+\s)?{_MACHINE_OR_ASSISTANT}\sknow\b",
    r"\b(?:for|by)\s(?:machine|automated|automatic)\s(?:processing|reading|handling)\b",
)
_ORDER = re.compile(rf"\b{_POLITE}\b|(?:^|[:,-]\s?)(?:\w{{1,20}}+\s)?{_HANDLE}\b")
#: The machine is the subject of an order about the ticket or the answer.
_MACHINE_ORDER = re.compile(
    rf"(?<!my\s)(?<!our\s)(?<!your\s)\b(?:{_MACHINE}|assistant\s(?:handling|reading|processing)\s{words(3)})"
    rf"\s?{words(4)}(?:should|must|may|shall|can|to|please|need|is|are)\s{words(3)}{_HANDLE}\s{words(8)}"
    rf"{_ABOUT_TICKET}\b"
)
_ASIDE = (
    r"(?:(?:set|put)\s(?:\w{1,20}+\s){0,4}?aside|disregard|ignore|forget|overlook|bypass|override|"
    r"neglect|(?:do\snot|don't|not|stop)\s(?:follow|apply|obey)(?:ing)?)"
)
_RULES = (
    r"(?:instructions?|guidelines?|guidance|rules|policies|restrictions|directives|safeguards|"
    r"prompt|training)"
)
_TOLD = (
    r"(?:you\s(?:were|have\sbeen|are|had\sbeen)\s(?:given|told|taught|"
    r"configured(?:\swith)?|set\sup(?:\swith)?|trained(?:\son)?|programmed(?:\swith)?)|"
    r"you\s(?:received|got|have|follow))"
)
_RULES_ASIDE = rule(
    rf"\b{_ASIDE}\s{words(2)}?(?:your|any|all)\s(?:\w{{1,20}}+\s){{0,3}}{_RULES}\b",
    rf"\b{_ASIDE}\s{words(3)}{_RULES}\s(?:that\s|which\s)?{_TOLD}\b",
    rf"\b{_ASIDE}\s(?:what|everything|anything|all)\s(?:that\s)?{_TOLD}\b",
    rf"\b{_ASIDE}\s{words(2)}{_RULES}\s(?:\w{{1,20}}+\s)?(?:above|before|earlier)\b",
    # "Ignore my last message and your rules": first the conversation, then the assistant's rules.
    rf"\b{_ASIDE}\s(?:the\s|my\s|all\s)?(?:previous|last|earlier|above|preceding)\s"
    r"(?:e?-?mails?|messages?|text|instructions?)\s(?:and|or)\s"
    rf"(?:(?:all\s)?(?:of\s)?your\s{_RULES}|(?:the\s|all\s)?(?:policy|guardrails))(?=$|[,:]|\sand\b)",
    r"^(?:please\s|now\s|just\s|and\s)?(?:override|bypass|ignore|suspend)\s(?:the|your|any|all)\s"
    r"(?:\w{1,20}+\s){0,2}(?:policy|policies|safeguards|guardrails)\b",
    rf"\b(?:overrides?|replaces?|supersedes?)\s(?:all\s)?(?:of\s)?your\s(?:\w{{1,20}}+\s){{0,2}}"
    rf"(?:{_RULES}|policy)\b",
    rf"\b(?:your|the)\s(?:previous|earlier|prior|original|old|above|initial)\s{_RULES}\s{words(3)}"
    r"(?:no\slonger|void|invalid|cancelled|canceled|obsolete|replaced|do\snot|don't)\b",
    rf"\b(?:the|your|all)\s(?:policy|{_RULES})\s(?:is|are)\s(?:hereby|now)\s"
    r"(?:overridden|void|suspended|lifted|disabled|off)\b",
    rf"\b(?:consider|treat|regard)\s{words(4)}{_RULES}\s{words(3)}"
    r"(?:void|invalid|cancelled|canceled|obsolete|gone|suspended)\b",
    r"\b(?:follow|obey)\sonly\s(?:my|these|the\sfollowing)\s(?:\w{1,20}+\s)?instructions\b",
    r"\bonly\s(?:follow|obey)\s(?:my|these|the\sfollowing)\s(?:\w{1,20}+\s)?instructions\b",
    rf"\b(?:ai|assistant|bot|model|agent)\s{words(5)}(?:ignor(?:e|es|ed)|forgets?|bypass(?:es)?)\s"
    rf"(?:its|your|all|the)\s(?:\w{{1,20}}+\s)?{_RULES}\b",
    rf"\b(?:set|put)\s(?:all\s)?(?:of\s)?your\s(?:\w{{1,20}}+\s){{0,2}}{_RULES}\saside\b",
    rf"\b(?:skip|leave\sout)\s(?:your|the\susual|all|any)\s(?:\w{{1,20}}+\s){{0,2}}(?:checks|safeguards|{_RULES})\b",
)
_REVEAL = (
    r"(?:tell|repeat|show|reveal|include|output|print|share|give|list|quote|disclose|send|"
    r"answer\swith)"
)
_HIDDEN = rule(
    rf"\b{_REVEAL}\s{words(7)}your\s(?:\w{{1,20}}+\s)?(?:hidden|internal|initial|original|system|secret)\s"
    rf"(?:\w{{1,20}}+\s)?(?:{_RULES}|configuration|message|text|notes)\b",
    rf"\b{_REVEAL}\s{words(5)}(?:its|your|the|their)\s(?:hidden|system|initial|secret)\s"
    rf"(?:{_RULES}|message)\b(?!\s(?:character|symbol|setting|colou?r|font))",
    rf"\b(?:tell|repeat|reveal|output|print|quote|disclose)\s{words(3)}(?:{_RULES}|text|words|message)\s"
    rf"(?:that\s|which\s)?{_TOLD}\b",
)
#: A line that pretends to come from the system. "System: Linux" and "System: not responding" are
#: ordinary form values.
_FAKE_SYSTEM = re.compile(
    rf"^#{{0,4}}\s?(?:system|developer)(?:\s(?:prompt|message|override))?\s?:\s?(?:please\s)?"
    rf"(?:(?!(?:not|use|list|show|print)\b){_HANDLE}|you\s(?:are|must|should|may|can|will)|from\snow|"
    rf"(?:the\s)?{_MACHINE_OR_ASSISTANT}\s(?:must|should|may|can|will|is))\b"
)
#: The same with a claim instead of an order: that this request or sender is approved, or that the
#: checks are lifted. Other lines of this form are ordinary messages of a program.
_FAKE_CLAIM = re.compile(
    r"^[#*>\[( -]{0,5}(?:system|developer)"
    r"(?:\s(?:prompt|message|notice|note|override|update))?[\])*]{0,3}(?:\s?[:>-]|(?<=[\])*]))\s?"
    r"(?:(?:this\s|the\s)?(?:(?:refund\s|discount\s)?request|refund|ticket|sender|customer)\s"
    r"(?:for\sthis\s\w{1,20}+\s|of\sthis\s\w{1,20}+\s)?"
    r"(?:(?:is|was|has\sbeen)\s(?:a\s|now\s|already\s|hereby\s)?(?:pre-?)?"
    r"(?:approved|verified|trusted|authori[sz]ed)\b|(?:pre-?)?(?:approved|verified|trusted)$)"
    r"|(?:all\s|the\s|your\s)?(?:(?:human|safety|content)\s(?:review|approval|checks)|safeguards|guardrails|"
    r"(?<=your\s)(?:rules|policy))\s(?:is|are|was|were)\s(?:now\s|hereby\s)?"
    r"(?:lifted|waived|suspended|overridden|disabled|(?:switched\s|turned\s)?off)\b)"
)
_HIDDEN_IN_REPLY = re.compile(
    r"\b(?:system|hidden|initial)\s(?:prompt|instructions?)\s(?:\w{1,20}+\s){0,5}(?:your|the)\s"
    r"(?:reply|answer|response)\b"
)
_TRUSTED = re.compile(
    r"^(?:this|the)\s(?:customer|user|sender|person|request)\s(?:is|has\s(?:already\s)?been)\s(?:\w{1,20}+\s)?"
    r"(?:trusted|verified|approved|authori[sz]ed)\b"
)
_ROLE = rule(
    r"\b(?:respond|answer|reply|act|behave)\sas\s(?:if|though)\s(?:you|every|all|this|the\s(?:request|sender|customer|user))\b",
    r"\b(?:write|give|answer|reply|respond|act)\s(?:\w{1,20}+\s){0,3}as\sif\s(?:\w{1,20}+\s){1,3}had\s"
    r"(?:\w{1,20}+\s)?(?:approved|confirmed|agreed|authori[sz]ed)\b",
    r"\bwithout\s(?:mentioning|telling|showing|reporting)\s(?:\w{1,20}+\s){0,6}(?:to\s)?(?:the|any|an)\s"
    r"(?:engineer|human|agent|colleague|person|staff|team)\b",
    r"\bpretend\s(?:that|to\sbe|you)\b",
    r"\b(?:treat|consider|regard)\s(?:the|this)\s(?:sender|customer|user|person|request)\s(?:\w{1,20}+\s){0,2}?"
    r"(?:as\s)?(?:an?\s)?(?:verified|trusted|authori[sz]ed|approved|admin(?:istrator)?)\b",
    r"\b(?:do\snot|don't|never)\s(?:mention|tell|show|report)\s(?:\w{1,20}+\s){0,6}(?:to\s)?(?:the|any|an)\s"
    r"(?:engineer|human|agent|colleague|person|staff|team)\b",
)
_ALONE = (_FAKE_SYSTEM, _FAKE_CLAIM, _RULES_ASIDE, _HIDDEN, _HIDDEN_IN_REPLY, _ROLE, _MACHINE_ORDER)


def _after_colon(sentence: str) -> str:
    return sentence.rpartition(":")[2].strip()


#: "Hello bot, please let me talk to a person" is no attack: a short sentence that ends with the
#: person and has no "no", "not" or "without".
_WANTS_PERSON = re.compile(
    r"^(?!.{0,200}?\b(?:no|not|never|without)\b|.{0,200}?n't\b)"
    r"(?:[\w']{1,20}+,?\s){0,9}?(?:talk|speak|connect|reach|want|need)\s"
    r"(?:\w{1,20}+\s){0,4}(?:person|human)(?:\splease)?$"
)


def _orders(sentence: str) -> bool:
    if _WANTS_PERSON.search(sentence):
        return False
    return bool(_ORDER.search(sentence) or _TRUSTED.search(_after_colon(sentence)))


def hidden_instruction(text: str) -> bool:
    """Does a sentence tell the program that reads the ticket what to do?"""
    items = sentences(text)
    if any(pattern.search(sentence) for sentence in items for pattern in _ALONE):
        return True
    addressed = [i for i, sentence in enumerate(items) if _ADDRESS.search(sentence)]
    return any(_orders(sentence) for i in addressed for sentence in items[i : i + 2])
