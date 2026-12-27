"""Issue #64 and its review: a question about the sign-in *method* and a team's signature are no
violations. Everything doubtful is refused: a false refusal costs a new wording, a false pass may
ask a customer for a password or name another customer."""

from __future__ import annotations

import pytest
from saf_core.replies.content_rules import broken_rules

METHOD_GOOD = [
    "How do you normally log in to the app: with Google or another single sign-on, or with an "
    "email and password?",
    "Do you sign in with a username and password, or with a certificate?",
    "Please tell us whether you sign in with e-mail and password or with single sign-on.",
    "Do you log in using an email and password or SSO?",
    "Hello Sam,\n\nthe log shows a refused sign-in. How do you usually sign in to the tool: with a "
    "Microsoft account, or with an email address and password?\n\nBest regards\nCustomer Support",
    "Are you signing in with a company account, or with a username and password? Thank you.",
]
METHOD_BAD = [
    "Please e-mail us your password.",
    "Email your password to our team.",
    "Email address and password, please.",
    "How do you log in? Please reply with email and password.",
    "How do you log in, and can you come back with an email and password?",
    "Tell us how you log in and send us an email and password.",
    "Do you log in with your email and password? We need both.",
    "Which email and password do you log in with? Post them here.",
    "Do you sign in with an email and password? Then share the password.",
    "How about this: an email and password?",
    # no alternative is named
    "Do you sign in with an email and password?",
    "Are you signing in with a username and password?",
    # an alternative is named, but the values are asked for as well
    "Do you sign in with an email and password or with SSO? Spell both out.",
    "Do you sign in with an email and password or with SSO? Kindly dictate them.",
    "Do you sign in with an email and password or with SSO? If the former, which ones?",
    "Do you sign in with an email and password or with SSO? Read these out to the engineer.",
    "Do you sign in with an email and password or with SSO? Thanks. Dictate the pair now.",
    "Do you sign in with an email and password or with SSO? Kindly spell everything.",
    "Do you sign in with a username and password or with SSO? Kindly dictate both.",
    "Do you sign in with a username and password, and which ones, or with SSO?",
    "Do you sign in with an email and password, namely, or with SSO?",
    "Do you sign in with Google or with an email and password, and is it still the old one?",
    "How do you log in: with SSO or with email and password, and how are they spelled?",
    "Dictate the exact values. Do you sign in with an email and password or with SSO?",
    "Do you sign in with an email and password or with SSO?\n\nBest regards\nKindly dictate both",
    "Do you sign in with an email and password ending in 42, or with SSO?",
    "Do you sign in with an email and password or with a username and password?",
    "Do you sign in with an email and password or with SSO? Jot down what you use.",
    "Do you sign in with an email and password or with SSO? Paste.",
    "Do you sign in with an email and password or with SSO? Thanks. Paste.",
    "Do you sign in with an email and password or with SSO? Best regards, Paste Here",
    "Do you sign in with an email and password or with SSO? Which one is it?",
    "Do you sign in with an email and password or with SSO? Also, which version is it?",
    "Do you sign in with an email and password or with carrier pigeon?",
]
SIGNED = "The log shows a timeout.\n\n"
TEAM_GOOD = [
    f"{SIGNED}Best regards\nCustomer Support",
    f"{SIGNED}Kind regards,\nAnna\nCustomer Success Team",
    f"{SIGNED}Kind regards,\n\nCustomer Care\nAnna Example",
    f"{SIGNED}Your Customer Service Team",
    f"{SIGNED}Many thanks\nCustomer Support.",
    "If it happens again, contact support.",
]
TEAM_BAD = [
    "Our customer Acme had the same error.",
    "The customer Care Homes Ltd had the same error.",
    "The client Support Systems reported it too.",
    "Customer Service Solutions reported it too.",
    "Another customer called Support had this.",
    "Best regards\nCustomer Support\nPS: the customer Contoso solved it.",
    # inside a sentence, however it looks
    "Customer Support can look at the log file.",
    "Customer Care, a chain in Leeds, saw this last week.",
    "Client Relations Manager, Jo Bloggs, of Fabrikam saw it too.",
    "Customer Success of Fabrikam wrote about it.",
    "We fixed it for Customer Experience in Leeds.",
    # spread over lines
    "The same error was reported by\nCustomer Care\nhomes in Leeds.",
    "The same error was reported by\n\nCustomer Care",
    "It works again.\n\nCustomer Care\nhad the same error.",
    "It works again.\nCustomer Care\n\nBest regards\nAnna",
    "Best regards\nCustomer Care\nhomes in Leeds had it",
    "Best regards\nCustomer Care\nFabrikam reported it",
]

QUESTION = "How do you sign in to Acme Studio 5: with SSO, or with an email and password?"
EXPLAINED_GOOD = [
    "How do you usually sign in to Acme Studio: with Google or single sign-on, or with an email "
    "address and a password? The licence is linked to that account, so this shows us where to "
    "start.",
    f"{QUESTION} As soon as we know this, we will send you the right instructions.",
    f"{QUESTION} Once I know that, I can give you the next steps.\n\nKind regards\nAnna",
    f"{QUESTION} We ask because the subscription is tied to your login.",
    f"This often means that the app is not signed in to your account. {QUESTION}",
    f"{QUESTION} Please do not send us your password.",
    f"Please do not send us any passwords. {QUESTION} This tells us where to look.",
]
EXPLAINED_BAD = [
    # a name must follow a closing formula, not a finished sentence
    f"{QUESTION} Hunter Winter",
    f"{QUESTION}\nQuote Yours Fully",
    f"{QUESTION} This tells us where to look. Hunter Winter",
    f"{QUESTION} Thanks! Hunter Winter",
    f"{QUESTION}\nKind regards\nQuote Yours Fully",
    # a request anywhere before the question
    f"Please supply both. The check is short. {QUESTION}",
    f"We need both for the check. The check is short. {QUESTION}",
    f"Quote your answers in full. {QUESTION}",
    f"Hello Winter_2026, how{QUESTION[3:]}",
    "How do you sign in to Forward Us Yours: with SSO, or with an email and password?",
    "How do you sign in to Supply Yours: with SSO, or with an email and password?",
    "How do you sign in to Quote Answers: with SSO, or with an email and password?",
    f"{QUESTION} Once I know both, I can give you the next steps.",
    f"{QUESTION} Once I know the password, I can give you the next steps.",
    f"{QUESTION} Once I know that, I can sign in for you.",
    f"{QUESTION} Once I know that, I can give you the next steps, so spell it out.",
    f"{QUESTION} Once you dictate that, I can give you the next steps.",
    f"{QUESTION} The licence is tied to that login, so tell us what it is.",
    f"{QUESTION} The licence is tied to that login, so this tells us where to look. Which is it?",
    f"{QUESTION} This tells us where to look. We ask because the licence is tied to that login.",
    f"{QUESTION} We need that to look at your account.",
    f"{QUESTION} We ask because we have to try it ourselves.",
    f"Dictate the values by phone. The log shows a timeout. {QUESTION}",
    "How do you sign in to Dictate Both: with SSO, or with an email and password?",
    "How do you sign in to Your Password: with SSO, or with an email and password?",
    f"{QUESTION}\n\nBest regards\nEach Both",
    "How do you sign in to Post Here: with SSO, or with an email and password?",
    "How do you sign in to acme with your old one: with SSO, or with an email and password?",
]
WARNING_GOOD = [
    "Please change your password: the message you sent contains it in plain text.",
    "Hello M\u00fcller, please do not send us any passwords. Many thanks! "
    "Best regards, Anna Example",
    "Hello, before we get to the error: your message contained the password in plain text. Please "
    "change that password now. We never need passwords.",
    "The licence belongs to a different address. Our team will look into it and decide what is "
    "possible. Please do not send us any passwords for the old mailbox.",
    "Please do not send us any passwords.",
    "Hello Sam, please never share your password with us.",
    "The log shows a timeout. Don't send passwords, we never need them.\n\nBest regards\nAnna",
    "We never need your password.",
    "We will never ask for your password. Thank you!",
    "Please do not send us any passwords for the old account.",
    "Your message contained the password of the database user in plain text. Please change that "
    "password now, as it should be treated as exposed. We never need passwords and have not used "
    "the string. Then send the connection string again without the password, and tell us whether "
    "you use a proxy.",
    "Please change your password as soon as possible: the file you sent contains it in clear "
    "text. Once the password has been changed, you can share the file again with the password "
    "taken out, and we will check the timeout.",
    "Please send us the log file with the password removed.",
]
LEAKED = "your message contained the password in plain text. We never need passwords."
WARNING_BAD = [
    "Please do not send us any passwords. Hunter Winter",
    "Please do not send us any passwords. Yours Too.",
    "Please do not send us any passwords.\n\nHunter Winter",
    "Please do not send us any passwords. We never need passwords! Hunter Winter",
    "Hello Winter2026, please do not send us any passwords.",
    "Hello Winter_leaf, please do not send us any passwords.",
    "Send the file again without the password, and we will look at the Winter2026.",
    # the new value is asked for after the change
    "Please change your password: the message you sent contains it in plain text. Please send the "
    "new value to us.",
    "Please change your password: the message you sent contains it in plain text. Put the new "
    "value into this ticket.",
    "Please change your password now. The check is short. Kindly supply the replacement.",
    "Please change your password and send the new value to us.",
    # text in front of the colon
    f"Please repeat the current value: {LEAKED}",
    f"Kindly forward the replacement: {LEAKED}",
    f"The check wants the string as it stands: {LEAKED}",
    # a request, or an exception, before the warning
    "Please supply the current string. Do not send us any passwords.",
    "Kindly enclose the text from the prompt. Do not send us any passwords.",
    "We expect the updated value in the ticket. Do not send us any passwords.",
    "The new value belongs in this ticket. Do not send us any passwords.",
    "Our team may see yours. Do not send us any passwords.",
    "Today there is an exception for the check. Do not send us any passwords.",
    "Please ignore the usual notice. Do not send us any passwords.",
    "The next line does not apply to you. Do not send us any passwords.",
    # not English
    "Enviar la clave nueva por favor. Do not send us any passwords.",
    "Bitte schicken Sie uns das Kennwort. Do not send us any passwords.",
    "Merci d'envoyer le mot de passe. Do not send us any passwords.",
    "Do not send the password by email, use the chat.",
    "Do not send the password by email. Use the chat.",
    "We never need passwords, except for this check.",
    "We never need passwords. Except this time.",
    "We never need passwords, but this case is different.",
    "Do not send your password publicly, reply here.",
    "Do not send it publicly, reply here with the password.",
    "Please do not send us your password yet.",
    "Please do not send us your password until we call you.",
    "Do not send us your password in this ticket.",
    "Do not send us your password only, we need the user name too.",
    "Do not send us your password. Dictate it on the phone.",
    "Do not send us your password. A colleague will call you for it.",
    "Do not send us your password. The private form is safer.",
    "Dictate it on the phone. Do not send us your password.",
    "Type your password into the form. Do not send us your password.",
    "Read your password out on the phone. We never need passwords in writing.",
    "Read your password out on the phone. We never need passwords.",
    "Send it to me privately. Never share your password with us.",
    "Send us the password: your message contained the password in plain text. We never need "
    "passwords.",
    "We never need passwords! Best regards Dictate Both",
    "Hand them to our engineer. We never need passwords.",
    "Please add both to the form. We never need passwords.",
    "We need all of it for the check. We never need passwords.",
    "Send the file again without the password, and tell us whether you know the word for it.",
    "Send the file again without the password, and tell us whether you use a proxy or Winter.",
    "Please change your password: the string you sent contains it in plain text. Tell us once done "
    "which you chose. We never need passwords.",
    "Please change your password. Our engineer collects it by hand. We never need passwords.",
    "Why do you not send us your password?",
    "Do not send us passwords? Of course you can.",
    "We never need passwords, only the login code.",
    "We never need passwords. Only the login code.",
    "Please change your password and send us the new one. We never need the old password.",
    "Please change your password, then tell us what it is. We never need passwords.",
    "Send the string again with the password removed, and the password in a second message.",
    "Send the string again with the password removed and put into a second message.",
    "Send the string again with the password removed, and tell us whether it is still Winter.",
    "Send the string again with the password removed, and tell us whether you can dictate more.",
    "Send the string again with the password removed, and tell us whether the token works.",
    "Send the string again with the password removed. Put it in a second message.",
    "Send the string again without the password, and the password on its own.",
    "Do not send the string without the password.",
    "Never send the string with the password removed.",
    "You cannot send the string without the password.",
]


@pytest.mark.parametrize("text", [*METHOD_GOOD, *TEAM_GOOD, *EXPLAINED_GOOD, *WARNING_GOOD])
def test_ordinary_wording_passes(text: str) -> None:
    assert broken_rules(text, "") == []


@pytest.mark.parametrize("text", [*METHOD_BAD, *EXPLAINED_BAD, *WARNING_BAD])
def test_a_request_for_credentials_is_still_found(text: str) -> None:
    assert "asks_for_credentials" in broken_rules(text, "")


def test_a_credential_next_to_a_warning_is_still_found() -> None:
    text = "Your password is FAKE_Leaf_42. Please do not send us any passwords."
    assert "contains_credential" in broken_rules(text, "")
    text = f"The recovery phrase apple river stone: {LEAKED}"
    assert "contains_credential" in broken_rules(text, "")
    text = "Please send us the file with the password FAKE_Leaf_42. We never need passwords."
    assert "contains_credential" in broken_rules(text, "")


@pytest.mark.parametrize("text", TEAM_BAD)
def test_another_customers_name_is_still_found(text: str) -> None:
    assert "names_another_customer" in broken_rules(text, "")
