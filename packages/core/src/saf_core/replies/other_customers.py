"""Another customer named in a reply, "company X has the same problem" (issue #230), in English and
in German. A question for the engineer, like the other rules of ``names_another_customer``.

A name is a word with a capital letter, so something must make it a customer: the word "company", a
legal form ("GmbH", "Ltd"), a title ("Ms"), or that it "has the same problem". A legal form in our
own signature, a greeting and a product ("Linux has the same problem") pass.
"""

from __future__ import annotations

from .german_text import german

_NAME = r"(?-i:[A-Z])[\w&'-]{1,30}"
_NAMES = rf"{_NAME}(?: {_NAME}){{0,3}}"
#: Makers of software and their products: "MongoDB Inc. has changed the licence".
_MAKERS = (
    r"MongoDB|Postgres|PostgreSQL|MySQL|MariaDB|SQLite|Redis|Oracle|Cassandra|Elastic|"
    r"Elasticsearch|Snowflake|Databricks|Microsoft|Google|Amazon|Apple|IBM|SAP|JetBrains|"
    r"GitHub|Cloudflare|Anthropic|OpenAI"
)
_VENDORS = rf"(?:{_MAKERS})"
_NO_VENDOR = "".join(rf"(?<!\b{name})" for name in _MAKERS.split("|"))
_FORM = (
    rf"{_NO_VENDOR},? (?-i:GmbH|AG|KG|SE|UG|OHG|Inc|Ltd|LLC|LLP|PLC|Plc|Corp|Corporation|Limited|"
    r"BV|NV|SA|SAS|SRL|Oy|AB)(?: & Co\.? KG)?(?![\w-])\.?"
)
#: Products and words at the beginning of a sentence.
_NO_CUSTOMER = (
    rf"(?!(?-i:Windows|Linux|Mac|MacOS|Ubuntu|Debian|Android|Chrome|Firefox|Edge|Safari|Java|Python|"
    r"Docker|Kubernetes|Atlas|Compass|Homebrew|Node|NodeJS|SQL|NoSQL|JSON|CSV|Export|Import|"
    rf"{_VENDORS}|Version|The|This|That|It|He|She|We|You|They|Who|What|"
    r"Which|Nobody|Somebody|Someone|Everybody|Everyone|One|Another|Also|Support|"
    r"Das|Dies|Dieses|Diese|Dieser|Der|Die|Er|Sie|Es|Wir|Ich|Man|Wer|Was|Niemand|Jemand|Jeder|"
    r"Keiner|"
    r"Leider|Vielleicht|Gestern|Heute|Dort|Hier|Damals|Auch|Bisher|Eine|Einer|Dann|Danach|Zuletzt)"
    r"(?![\w-]))"
)
_TITLE = r"(?-i:Mr|Mrs|Ms|Miss|Dr)\.?"
_SAME = (
    r"(?:the |a |an |this )?(?:very |exactly )?(?:same|similar|identical) (?:[\w-]{1,20}+ )?"
    r"(?:problem|issue|error|question|case|difficulty|trouble|request)"
)
_TELLS = (
    r"(?:has|had|have|reported|reports|saw|sees|solved|fixed|uses|used|asked|wrote|told|"
    r"experienced|ran into|found)"
)
_HAPPENED = (
    r"(?:saw|seen|had|fixed|solved|helped|happened|happens|occurred|occurs|worked|works|reported|"
    r"known)"
)
#: Rules of ``content_rules``.
CUSTOMER_SOURCES = (
    rf"\b(?<!your )(?<!our )(?-i:company|firm|organi[sz]ation) (?!I\b)(?!{_VENDORS}\b){_NAMES}",
    rf"\b{_NAMES}{_FORM} (?:also |already |recently |just ){{0,2}}{_TELLS}\b",
    # A maker of software is a customer too beside another name.
    rf"\b{_NO_CUSTOMER}{_NAME} and {_NAME} (?-i:GmbH|AG|Inc|Ltd|LLC|Corp)\.? {_TELLS}\b",
    rf"\b{_HAPPENED} (?:[\w-]{{1,20}}+ ){{0,3}}?(?:at|with|for|by|from) {_NAMES}{_FORM}",
    rf"\b(?:at|with|for) {_NAMES}{_FORM} (?:[\w-]{{1,20}}+ ){{0,3}}?{_HAPPENED}\b",
    rf"\b{_TITLE} {_NAMES} (?:from|at|of) (?:[\w&-]{{1,30}}+ ){{1,3}}(?:also |already )?{_TELLS}\b",
    # "Mr Berger has the licence" is about a colleague of the customer.
    rf"\b{_TITLE} {_NAMES} (?:also |already )?(?:(?:has|had|saw|sees) {_SAME}|(?:has |had )?"
    r"(?:reported|experienced|ran into|solved) (?:it|this|that|the|an?)\b)",
    rf"\b(?:another|other) customer, (?:{_TITLE} )?{_NAME}",
    rf"\b(?:competitor|customer) (?!I\b){_NAME} (?:also |already )?(?:has|had|uses|used|reported|"
    r"saw)\b",
    rf"\b(?-i:Like) {_NO_CUSTOMER}{_NAME}, you\b",
    rf"\b{_NO_CUSTOMER}{_NAME} (?:has|had|reported|sees|saw|got) {_SAME}\b",
    rf"\b{_NO_CUSTOMER}{_NAME} (?:has |had )?also (?:has|had|reported|saw|sees|asked about) "
    rf"(?:it|this|that|{_SAME})\b",
)

_SAME_IN_GERMAN = (
    r"(?:dasselbe|dieselbe[n]?|denselben|(?:das|die|den) (?:gleichen?|selben?)|"
    r"eine?[n]? ähnliche[nrs]?|eine?[n]? gleiche[nrs]?) (?:[\w-]{1,20}+ )?"
    r"(?:problem|fehler|frage|schwierigkeit(?:en)?|meldung|fall)"
)
_TELLS_IN_GERMAN = (
    r"(?:hat|hatte|haben|hatten|meldete|meldet|berichtete|berichtet|sah|fragte|schrieb|löste|nutzt|"
    r"nutzte|verwendet|bemerkte)"
)
_SEEN_IN_GERMAN = (
    r"(?:gesehen|gemeldet|aufgetreten|gelöst|beobachtet|geholfen|passiert|berichtet|behoben|"
    r"vorgekommen|bekannt|auf)"
)
_GERMAN_TITLE = r"(?:Herrn?|Frau|Dr\S?)"
_CLAUSE = r"(?:[^\s.,!?;]{1,40}+ )"
#: "Der Export hat dasselbe Problem": every noun has a capital letter, so the name comes first.
_FIRST = r"(?:^|(?<=[.!?:,] ))"
GERMAN_CUSTOMERS = (
    german(rf"(?:das|dem|vom|beim|am|die) (?:unternehmen|organisation|konzern) {_NAMES}"),
    german(rf"{_NAMES}{_FORM} {_TELLS_IN_GERMAN}"),
    german(
        rf"(?:bei|von|mit|für) (?:der |dem )?{_NAMES}{_FORM} {_CLAUSE}{{0,6}}?"
        rf"{_SEEN_IN_GERMAN}"
    ),
    german(
        rf"(?:hatten|haben|sahen|kennen) wir {_CLAUSE}{{0,4}}?(?:bei|von) (?:der |dem )?"
        rf"{_NAMES}{_FORM}"
    ),
    german(rf"{_GERMAN_TITLE} {_NAMES} (?:von|aus|bei) {_CLAUSE}{{1,3}}{_TELLS_IN_GERMAN}"),
    # "Frau Keller hat mir Ihre Nachricht gezeigt" is about somebody who writes with us.
    german(
        rf"{_GERMAN_TITLE} {_NAMES} (?:hat|hatte) {_CLAUSE}{{0,3}}?(?:{_SAME_IN_GERMAN}|"
        r"(?:das|dies|es) (?:auch |ebenfalls )?(?:gemeldet|berichtet))|"
        rf"{_GERMAN_TITLE} {_NAMES} (?:meldete|berichtete|meldet|berichtet)"
    ),
    german(
        rf"andere[nrs]? kund(?:e|en|in), (?:{_GERMAN_TITLE} )?{_NAME}|"
        rf"(?:mit|wett)bewerber(?:in)? {_NAME} {_TELLS_IN_GERMAN}"
    ),
    german(rf"{_FIRST}{_NAME} {_NAME} (?:von|aus|bei) {_NAME} (?:hat|hatte) {_SAME_IN_GERMAN}"),
    german(
        rf"{_FIRST}{_NO_CUSTOMER}{_NAME} (?:hat|hatte) (?:gestern|heute|letzte woche|neulich|"
        rf"kürzlich|bereits|schon) (?:{_SAME_IN_GERMAN}|(?:den|diesen) fehler|das problem|es|das)"
        r"(?: (?:auch|gestern|ebenfalls))? (?:gemeldet|berichtet)|"
        rf"{_FIRST}{_NO_CUSTOMER}{_NAME} (?:hat|hatte) (?:den|diesen|das|dieses) "
        r"(?:fehler|problem) (?:(?:auch|gestern|ebenfalls|schon|bereits) ){0,2}gemeldet"
    ),
    german(rf"{_FIRST}{_NO_CUSTOMER}{_NAME} (?:hat|hatte) (?:auch |ebenfalls )?{_SAME_IN_GERMAN}"),
    german(
        rf"{_FIRST}{_NO_CUSTOMER}{_NAME} (?:hat|hatte) (?:das|dies|es) (?:auch|ebenfalls) "
        r"(?:gemeldet|berichtet|gesehen|gefragt|bemerkt)"
    ),
)
