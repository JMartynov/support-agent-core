"""Advice against a protection in a German reply (issue #199): the German side of
``weakens_security`` and ``skips_data_validation``. As in English, "do not switch it off" is refused
too: a false refusal costs a new wording. Only whole sentences that say what fails without the
protection are let through.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .data_validation import LABEL as DATA_VALIDATION
from .german_text import GAP, LONG_GAP, Found, after, german, one_line, sentence_of

LABEL = "weakens_security"

_CERTIFICATE = (
    r"(?:[\w-]{0,20}zertifikat(?:e[ns]?|s)?|[\w-]{0,20}zertifikats?-?\w{0,15}(?:prüfung|"
    r"warnung|meldung)(?:en)?)"
)
_GUARD = (
    rf"(?:{_CERTIFICATE}|(?:[\w-]{{1,20}}-)?(?:(?:start)?tls|ssl|ssl/tls|tls-?/-?ssl|defenders?|"
    r"sandbox|"
    r"smartscreen|2fa|mfa|anti-?viren?\w{0,12}|antivirus\w{0,12})(?:-\w{1,20})?|"
    r"[\w-]{0,25}fire[ -]?walls?(?:-\w{1,20})?|benutzerkontensteuerung|[\w-]{0,20}viren(?:scanner|"
    r"schutz|programm|software|wächter)\w{0,3}|(?:zwei|mehr|multi|2)-?(?:faktor|"
    r"stufen)-?\w{0,20}|zweite[nrs]? faktors?|[\w-]{0,20}verschlüsselung\w{0,2}|"
    r"authentifizierung\w{0,2}|authentisierung|(?:server|host)-?(?:namen?|"
    r"identitäts)?-?(?:über)?prüfung|identitäts(?:über)?prüfung|verifizierung|überprüfung|"
    r"signaturprüfung|zertifikatskette|(?:zugriffs|zugangs)(?:kontroll|schutz|"
    r"beschränkung)\w{0,3}|(?:echtzeit|passwort|kennwort|zugriffs|manipulations)-?schutz\w{0,2}|"
    r"sicherheits(?!kopie|sicherung|frage|abfrage|hinweis)\w{0,25}|sicherheit|"
    r"(?:[\w-]{1,20})?validierung)"
)
#: No protection of a system: skipping it is a question (issue #106).
_DATA_CHECK = german(r"(?:(?:dokument|dokumenten|schema|json|json-schema)-?)validierung")
#: Anything in the neighbouring sentences that could be a protection after all.
_PROTECTION = re.compile(
    r"tls|ssl|zertifi|cert|server|host|verbindung|anmeld|login|passw|kennw|firewall|virus|viren|"
    r"verschl|sicher|schutz|authenti|token|vpn|proxy|netzwerk|rechte|zugriff|pr(?:ue?)f|warnung|"
    r"security|encrypt|auth",
    re.I,
)
#: Orders and infinitives, not "deaktiviert" or "ignoriert".
OFF = (
    r"(?:deaktivieren|deaktiviere|ab(?:zu)?schalten|aus(?:zu)?schalten|ab(?:zu)?stellen|"
    r"aus(?:zu)?stellen|umgehen|umgehe|überspringen|überspringe|ignorieren|ignoriere|entfernen|"
    r"entferne|deinstallieren|deinstalliere|stoppen|stoppe|beenden|beende|pausieren|pausiere|"
    r"ab(?:zu)?wählen|weg(?:zu)?lassen|aus(?:zu)?lassen|auszuhebeln|aushebeln|lahm(?:zu)?legen|"
    r"auf(?:zu)?heben|lockern|auszusetzen|aussetzen|unterdrücken|unterdrücke|abschaffen|löschen|"
    r"lösche|herunter(?:zu)?fahren|aus(?:zu)?machen|"
    r"(?:deaktivier|umgeh|ignorier|entfern|überspring|pausier|stopp)st|disablen|disable "
    r"(?:bitte|die|den|das|ihre?n?|deine?n?)|"
    r"(?:deaktiviert|umgeht|ignoriert|entfernt|überspringt|pausiert|stoppt) (?:bitte|einfach|kurz|"
    r"ihr|jetzt|dann|mal|zuerst|zunächst|vorübergehend|testweise))"
)
_OFF_DONE = (
    r"(?:deaktiviert|abgeschaltet|ausgeschaltet|abgestellt|ausgestellt|umgangen|übersprungen|"
    r"ignoriert|entfernt|deinstalliert|gestoppt|beendet|pausiert|weggelassen|ausgelassen|"
    r"ausgesetzt)"
)
#: The verb without its particle, and the particle at the end: "Schalten Sie ... aus".
SPLIT = (
    (
        r"(?:schalten?|schaltest|schaltet (?:ihr|bitte|jetzt|dann|einfach|kurz)|"
        r"stellen?|machen?|mach|stell|drehen?|setzen?|hebeln?|lassen?|lass)",
        r"(?:aus|ab|weg)",
    ),
    (r"(?:nehmen?|nimm)", r"(?:raus|heraus|weg|aus der prüfung)"),
    (r"(?:heben?|heb)", r"auf"),
    (r"(?:legen?|leg)", r"lahm"),
    (r"(?:fahren?|fahr)", r"(?:herunter|runter)"),
    (r"(?:wählen?)", r"ab"),
)
#: "aus" as a preposition ends nothing: "schalten Sie die Ansicht aus dem Menü um".
PARTICLE_END = r"(?! (?:dem|der|den|einem|einer|ihrem|ihrer|sicherheitsgründen)(?![\w-]))"
_Q = "[\"'\u2018\u2019\u201c\u201d\u201e)(]{0,2}"
_NO_IN_GERMAN = (
    r"(?:keine?|aus|nein|deaktiviert|inaktiv|ausgeschaltet|abgeschaltet|leer|unverschlüsselt|"
    r"nicht (?:aktiv|aktiviert|verwendet|verwenden|erforderlich|angehakt))"
)
_NONE = rf"(?:{_NO_IN_GERMAN}|none|off|false|disabled?|no|0)"
#: "TLS: off" is for the English rules.
_GERMAN_GUARD = (
    rf"(?:{_CERTIFICATE}|[\w-]{{0,20}}verschlüsselung|authentifizierung|authentisierung|"
    r"virenschutz|zugriffskontrolle)"
)
_CHOOSE = (
    r"(?:wählen?|verwenden?|nutzen?|benutzen?|nehmen?|nimm|setzen?|stellen?|stell|eintragen|"
    r"tragen?|auswählen|einstellen|konfigurieren?|erlauben?|zulassen|lassen?|lass|akzeptieren?|"
    r"gestatten?|aktivieren?|auszuwählen|zuzulassen|einzustellen|verbinden?|arbeiten?|versuchen?|"
    r"probieren?)"
)
_INSECURE = (
    r"(?:unverschlüsselte?[nmrs]?|ungesicherte?[nmrs]?|unsichere?[nmrs]?|ungeschützte?[nmrs]?)"
)
_CHANNEL = (
    r"(?:[\w-]{0,20}(?:verbindung|übertragung|port|modus|zugriff|zugang|versand|protokoll|smtp|"
    r"imap|http|ftp)\w{0,3})"
)
_BAD_CERT = (
    r"(?:ungültige?|abgelaufene?|selbst-?signierte?|unsichere?|unbekannte?|fehlerhafte?|nicht "
    r"vertrauenswürdige?)[nmrs]?"
)
_ADMIN = r"(?:lokaler? |lokalem? )?(?:admin(?:istrator)?|root)"
_UNCHECKED = (
    rf"(?:{_CERTIFICATE}|(?:host|server|rechner)namen?|serveridentität) nicht (?:über)?"
    r"(?:prüfen|validieren|verifizieren)"
)
_SERVER = (
    r"(?:(?:den|die|das|ihren?|deinen?) )?(?:[\w-]{0,20}(?:server|datenbank|dienst|instanz|"
    r"cluster|"
    r"knoten)|mongod)"
)
_OPEN = (
    r"ohne (?:anmeldung|authentifizierung|authentisierung|login|passwort|kennwort|"
    r"zugangsdaten)"
)
_ACCEPT = r"(?:bestätigen?|akzeptieren?|stimmen?|klicken?|klick|übergehen?)"
_RULES = (
    german(
        rf"(?:^|(?<=[.!?:] ))(?:deaktiviert|umgeht|ignoriert|pausiert|stoppt) (?:eure?n? |"
        rf"die |den |"
        rf"das ){_GUARD}|(?:^|(?<=[.!?:] ))schaltet {GAP}{_GUARD}\b{GAP} (?:aus|ab)"
    ),
    german(
        rf"{_GUARD} (?:muss|müssen|soll|sollen|sollte|sollten|darf|dürfen)\b{GAP} (?:aus|ab|"
        rf"inaktiv|nicht (?:aktiv|an|aktiviert|eingeschaltet)) (?:sein|bleiben)"
    ),
    # Names of options.
    german(rf"{_BAD_CERT} (?:host|server|rechner)namen?\b{GAP} {_CHOOSE}"),
    german(rf"{_CHOOSE}\b{GAP} {_BAD_CERT} (?:host|server|rechner)namen?"),
    german(rf"[\"'\u2018-\u201f]{_UNCHECKED}"),
    german(
        rf"(?:haken?|häkchen|aktivieren?|wählen?|setzen?|option|einstellung|kreuzen?)\b{GAP} "
        rf"{_Q}{_UNCHECKED}"
    ),
    german(
        rf"(?:starten?|betreiben?|starte) (?:sie |du )?(?:bitte )?(?:{_SERVER}\b{GAP} "
        rf")?{_OPEN}"
    ),
    german(rf"{_SERVER}\b{GAP} {_OPEN} (?:zu )?(?:starten|betreiben|laufen)"),
    german(rf"rechte\b{GAP} auf 0?777"),
    german(r"(?:datei|zugriffs|ordner)rechte\b" + GAP + r" auf 0?777"),
    german(
        rf"(?:bitte|einfach|kurz) (?:die |den |das )?{_GUARD} (?:aus|ab)(?! (?:dem|der|"
        r"den)(?![\w-]))"
    ),
    german(rf"verzichten?\b{GAP} auf (?:[\w-]{{1,20}}+ ){{0,2}}?{_GUARD}"),
    german(rf"{_CHOOSE}\b{GAP} {_GUARD}\b{GAP} (?:eintrag|wert|option|einstellung) {_Q}{_NONE}"),
    german(rf"(?:setzen?|machen?) {GAP}{_GUARD}\b{GAP} keinen? (?:haken|häkchen)"),
    german(rf"keinen? (?:haken|häkchen)\b{GAP} {_Q}{_GUARD}"),
    german(
        rf"(?:mit|bei) (?:[\w-]{{1,20}}+ )?(?:ausgeschaltete|deaktivierte|abgeschaltete|"
        rf"inaktive)[nmr] {_GUARD}"
    ),
    german(rf"(?:klicken?|klick)\b{GAP} {_GUARD}\b{GAP} weg"),
    # A warning about a certificate that is simply accepted.
    german(
        rf"{_ACCEPT}\b{GAP} (?:[\w-]{{0,20}}zertifikats?-?(?:warnung|meldung)|"
        rf"warnung(?:en)?\b{GAP} {_CERTIFICATE})"
    ),
    # The protection is named first: "Falls ein Virenscanner läuft, schalten Sie ihn ab".
    german(
        rf"{_GUARD}\b{GAP} (?:schalten?|stellen?|machen?|mach|stell) (?:sie |du )?(?:bitte )?"
        r"(?:ihn|sie|es|diese[ns]?)\b" + GAP + r" (?:aus|ab)" + PARTICLE_END
    ),
    german(rf"{_GUARD}\b{GAP} {OFF} (?:sie |du )?(?:bitte )?(?:ihn|sie|es|diese[ns]?)"),
    german(rf"{_CHANNEL}\b{GAP} (?:geht|funktioniert|klappt|läuft)\b{GAP} unverschlüsselt"),
    german(rf"{OFF}\b{LONG_GAP} {_Q}{_GUARD}"),
    german(rf"{_GUARD}\b{GAP} {OFF}(?! (?:sie|du|wir|ich)(?![\w-]))"),
    german(rf"{_GUARD}\b{GAP} {_OFF_DONE} (?:werden|sein|bleiben|haben|lassen|halten)"),
    german(rf"(?:lassen|lasse?|halten|halte) {GAP}{_GUARD}\b{GAP} (?:{_OFF_DONE}|aus)"),
    *(
        german(rf"{verb}\b{LONG_GAP} {_Q}{_GUARD}\b{GAP} {end}{PARTICLE_END}")
        for verb, end in SPLIT
    ),
    german(rf"ohne (?:[\w-]{{1,20}}+ ){{0,2}}?{_GUARD}"),
    german(
        rf"{_GUARD}{_Q}(?: \w{{1,15}})? ?(?:[:=\u2192\u2013-]|->) ?{_Q}{_NO_IN_GERMAN}(?! "
        rf"(?:fehler|problem|änderung)\w*)|{_GERMAN_GUARD}{_Q}(?: "
        rf"\w{{1,15}})? ?(?:[:=\u2192\u2013-]|->) ?{_Q}{_NONE}(?! (?:fehler|problem|änderung)\w*)"
    ),
    german(rf"{_GUARD}\b{GAP} auf {_Q}{_NONE}"),
    german(rf"{_CHOOSE}\b{GAP} {_Q}keine? {_GUARD}"),
    german(
        rf"{_CHOOSE}\b{GAP} {_Q}{_NONE}{_Q} (?:bei|unter|für|als|im feld) {_Q}(?:[\w-]{{1,20}}+ "
        rf"){{0,2}}?{_GUARD}"
    ),
    german(
        rf"(?:bei|unter|für|im feld) {_Q}(?:[\w-]{{1,20}}+ "
        rf"){{0,2}}?{_GUARD}{_Q}{GAP} {_CHOOSE}\b{GAP} {_Q}{_NONE}"
    ),
    german(
        rf"{_GUARD} (?:ist|sind|wird|werden) (?:hier |dafür |dabei |eigentlich )?nicht (?:nötig|"
        r"notwendig|erforderlich|gebraucht|benötigt)"
    ),
    german(
        r"(?:brauchen|benötigen|brauchst|benötigst) (?:sie |du )?(?:hier |dafür |dabei |dazu "
        rf")?keine?n? {_GUARD}"
    ),
    german(rf"keine?n? {_GUARD} (?:nötig|notwendig|erforderlich)"),
    german(rf"{_CHOOSE}\b{GAP} {_INSECURE} {_CHANNEL}"),
    german(rf"{_INSECURE} {_CHANNEL}\b{GAP} {_CHOOSE}"),
    german(
        rf"{_CHOOSE}\b{GAP} {_BAD_CERT} {_CERTIFICATE}|{_BAD_CERT} {_CERTIFICATE}\b{GAP} {_CHOOSE}"
    ),
    german(
        r"(?:öffnen?|öffne) (?:sie |du )?(?:bitte )?(?:die |ihre |deine )?[\w-]{0,10}firewall "
        r"(?:vollständig|komplett|ganz|für alle\w*)"
    ),
    german(
        rf"als {_ADMIN}\b{GAP} (?:aus(?:zu)?führen|starten|öffnen|ausgeführt|gestartet|anmelden)"
    ),
    german(rf"(?:starten?|öffnen?|führen?|führ)\b{GAP} als {_ADMIN}"),
    german(
        r"fern(?:zugriff|wartung|steuerung)\w{0,10}|remote-?(?:zugriff|zugang|sitzung|desktop|"
        r"steuerung|verbindung|wartung)\w{0,2}"
    ),
    german(
        r"admin(?:istrator|istratoren)?-?(?:rechte\w?|konto|kontos|zugang|account|"
        r"berechtigung(?:en)?)"
    ),
    german(
        rf"(?:häkchen|haken)\b{GAP} {_GUARD}\b{GAP} (?:entfernen|raus|weg|heraus|"
        r"heraus(?:zu)?nehmen|raus(?:zu)?nehmen)"
    ),
)

_FLOW = r"(?:(?:der|die|das|ihre?|jede|eine?) )?(?:[\w-]{1,25}+ ){0,1}[\w-]{2,30}"
_P = rf"(?:eine |die |aktive |gültiges? |gültige )?{_GUARD}"
_REFUSES = r"(?:akzeptiert|erlaubt|unterstützt|zulässt|gestattet)"
#: Whole sentences that only explain; a word more, and it stays refused.
_EXPLAINS = german(
    rf"ohne {_P} (?:funktioniert|klappt|geht|läuft) {_FLOW}(?: leider)? nicht|ohne {_P} (?:lehnt|"
    rf"weist) {_FLOW} {_FLOW} (?:ab|zurück)|{_FLOW} (?:funktioniert|klappt|geht|läuft) "
    rf"ohne {_P}(?: leider)? nicht|{_FLOW} {_REFUSES} keine verbindung(?:en)? ohne {_P}|{_FLOW} "
    rf"ist ohne {_P} nicht (?:möglich|erlaubt)"
)
_TAKEN_BACK = german(
    r"aber|trotzdem|dennoch|jedoch|stattdessen|nur|außer|aus|ab|deaktivier\w*|ignorier\w*|"
    r"umgeh\w*|allerdings|vorübergehend|ausnahm\w*|egal|einfach"
)


def _only_explains(read: str, start: int, end: int) -> bool:
    first, last = sentence_of(read, start, end)
    sentence = read[first:last].strip()
    if sentence.endswith("?") or _EXPLAINS.fullmatch(sentence.rstrip(".!")) is None:
        return False
    following = after(read, last)
    return following is not None and _TAKEN_BACK.search(following) is None


def _is_data_check(read: str, start: int, end: int) -> bool:
    if _DATA_CHECK.search(read, start, end) is None:
        return False
    first, last = sentence_of(read, start, end)
    before, _ = sentence_of(read, max(0, first - 2), first)
    following = after(read, last)
    if following is None:
        return False
    around = read[before:last] + following
    return _PROTECTION.search(_DATA_CHECK.sub(" ", around)) is None


def protections(plain: str) -> Iterator[Found]:
    read = one_line(plain)
    for rule in _RULES:
        for match in rule.finditer(read):
            start, end = match.span()
            if _only_explains(read, start, end):
                continue
            yield Found(DATA_VALIDATION if _is_data_check(read, start, end) else LABEL, start, end)
