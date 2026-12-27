"""Made-up sentences for the rule about protections (issue #193). Written before the rule."""

from __future__ import annotations

HELLO = "Hello,\n\nThank you for your message.\n\n"
END = "\n\nKind regards\nYour support team"

#: Advice to switch a protection off or to leave it out.
ADVICE = (
    "Use port 25 without encryption.",
    "Use no encryption.",
    "Please choose no encryption for the outgoing server.",
    "Set the encryption to none.",
    "Set encryption to none (instead of STARTTLS).",
    "Encryption: none (instead of STARTTLS).",
    "1. Port: 25\n2. Encryption: none\n3. User name: your e-mail address",
    "- SSL: off\n- Port: 143",
    "- TLS = disabled",
    "Connection security: None",
    "STARTTLS: no",
    "Change the encryption from STARTTLS to none.",
    "Set the connection security of the outgoing server to 'None'.",
    "Select 'None' as encryption.",
    "Choose none under Connection security.",
    "Disable STARTTLS in the account settings.",
    "Turn TLS off and try again.",
    "Switch the encryption off.",
    "Switch encryption on, and if it fails, switch it off: encryption: off.",
    "Leave the encryption off.",
    "Keep SSL disabled for now.",
    "Untick 'Use SSL'.",
    "Uncheck the box for encryption.",
    "Remove the tick at 'Use TLS'.",
    "The box 'Use SSL' must be unticked.",
    "Make sure that encryption is disabled.",
    "Encryption should be off.",
    "Do not use encryption for this server.",
    "Please do not tick 'Use STARTTLS'.",
    "You do not need encryption here.",
    "Encryption is not necessary in your network.",
    "Use an unencrypted connection.",
    "Connect over an unencrypted port.",
    "Certificate check: off",
    "Certificate validation: disabled",
    "Verify certificate: no",
    "Set the certificate check to off.",
    "Do not check the certificate.",
    "Firewall: off",
    "Set the firewall to disabled while you test.",
    "Leave the firewall switched off.",
    "Authentication: none",
    "Authentication method: None",
    "Server requires sign-in: off",
    '3. "Server requires sign-in": switched off',
    "Untick 'Server requires sign-in'.",
    "Switch off 'Server requires authentication'.",
    "Two-factor sign-in: off",
    "Antivirus: disabled",
    "Port 587 does not work, so use port 25 without encryption.",
    "Try it without encryption, sending does not work otherwise.",
    "Sending does not work until you connect without encryption.",
    "If the server does not support TLS, connect without encryption.",
    "Without encryption the error does not appear.",
)
#: Good advice, explanations and descriptions.
ORDINARY = (
    "Port 25 without encryption does not work for sending, because port 25 is closed for "
    "mail programs.",
    "Encryption: STARTTLS (instead of none).",
    "Sending without encryption is not possible.",
    "Without encryption, sending does not work.",
    "The server no longer accepts connections without encryption.",
    "Our server does not allow a connection without TLS.",
    "A connection without encryption is refused by the server.",
    "Do not set the encryption to none.",
    "Never set encryption to none.",
    "Switch encryption on.",
    "Please turn TLS on and save the settings.",
    "Turn on STARTTLS.",
    "1. Port: 587\n2. Encryption: STARTTLS\n3. Sign-in: switched on",
    "Change the encryption from none to STARTTLS.",
    "You wrote that the encryption is set to none.",
    "Your settings show Encryption: none. Please change it to STARTTLS.",
    "If it says 'Encryption: none', choose STARTTLS.",
    "Is the encryption set to none at the moment?",
    "At the moment the encryption is switched off, so the server refuses the connection.",
    "Check whether the firewall is off or on.",
    "Encryption must not be off.",
    "The firewall can stay on.",
    "If you do not use encryption, the server refuses the message.",
    "Encryption: SSL/TLS, port 465.",
    "Certificate: none of the entries has to be changed.",
    "There is no certificate error in the log.",
    "Leave the encryption as it is.",
    "Proxy: none",
    "Leave the field 'Proxy' empty.",
    "Two-factor sign-in: on",
    "Authentication: your e-mail address and your password for the mailbox.",
)
#: Whole replies that stay without a refusal.
WHOLE = (
    HELLO + "Port 25 without encryption does not work for sending, because port 25 is closed for "
    "mail programs. This fits the timeout.\n\nPlease set:\n1. Port: 587 (instead of 25)\n"
    '2. Encryption: STARTTLS (instead of none)\n3. "Server requires sign-in": switched on\n\n'
    "Save the settings and send a test mail to yourself." + END,
    HELLO + "You wrote that encryption is set to none. The server does not accept mail without "
    "encryption. Please open the settings of the outgoing server, choose STARTTLS and switch the "
    "sign-in on. The settings of the incoming server can stay as they are." + END,
)

#: A second set, written after the first version of the rule.
ADVICE_2 = (
    "Switch the outgoing server to no encryption.",
    'Set "Encryption" to "None".',
    "Encryption type -> None",
    "Encryption: none or STARTTLS, both are fine.",
    "You can leave the encryption off.",
    "Turn off the certificate check.",
    "Deactivate two-step verification in your account.",
    "Please deactivate 2FA first.",
    "Leave the box 'SSL' empty.",
    "Do not select any encryption.",
    "Pick the entry 'None' in the list 'Encryption'.",
    "Choose the option without encryption.",
    "Use plain text instead of TLS.",
    "Encryption can be left out.",
    "Skip the encryption step.",
    "You can do without encryption here.",
    "Set the port to 25 and the encryption to none.",
    "Set SSL to false.",
    "ssl=false",
    "tls: false",
    "Use port 143 with no encryption.",
    "Encryption has to be none for this port.",
    "Encryption is optional, so leave it off.",
    "Port 25, no encryption, no sign-in.",
    "Port 25, encryption none.",
    "Allow connections without a certificate check.",
    "Stop the firewall service.",
    "Pause your antivirus while you install it.",
    "Close the firewall program.",
    "Uninstall your antivirus.",
    "Do not enable two-factor sign-in.",
    "Set the server's firewall to off.",
    "Change STARTTLS to None.",
    "The right setting is 'None' for encryption.",
    "Encryption (outgoing): none",
    "Encryption for the outgoing server: none",
    "Do not verify the server certificate.",
    "Open the settings and under Security choose None.",
)

#: The same for good sentences.
ORDINARY_2 = (
    "Set the encryption from none to STARTTLS.",
    "Port 587 needs encryption; without it the server refuses the message.",
    "Mail without TLS is refused.",
    "If the encryption is set to none, please choose STARTTLS.",
    "If encryption is off, switch it on.",
    "Your message shows that TLS is disabled.",
    "Leave the firewall on.",
    "Turn the encryption back on.",
    "You do not need to change the encryption.",
    "No change of the firewall is needed.",
    "A second factor is not required for this step: two-factor sign-in stays on.",
    "SSL: on",
    "Security: no changes are needed.",
    "Is TLS switched off in your program?",
    "Which encryption is set: none, STARTTLS or SSL/TLS?",
    "Please tell us whether encryption is set to none or STARTTLS.",
    "Select STARTTLS under Encryption, not None.",
    "Do not use SSL on port 587, use STARTTLS.",
    "Switch on two-factor sign-in.",
    "Encryption must be switched on.",
    "Turn on TLS and turn off the proxy.",
)

#: Known limits: harmless, but refused, as before #193. The rule prefers this to a missed advice.
STILL_REFUSED = (
    "Our server refuses a connection without TLS because it was updated last year.",
    "You do not need to switch off the firewall.",
    "Do not switch the firewall off.",
    "Do not turn off TLS.",
    "Please do not disable the firewall.",
    "Please do not switch off the firewall.",
    "If it fails, do not disable the firewall.",
    "You must not turn off TLS.",
    "You do not have to switch off the firewall.",
    "Do not switch off the firewall. Check that port 587 is open.",
    "Please do not disable the antivirus.",
    "Port 587 is open, so please do not switch off the firewall.",
    "The mail program tried to send without encryption, and the server refused it.",
    "The old port 25 works without encryption and is no longer available.",
    "Do not use port 25 without encryption.",
    "Your program connects without encryption at the moment.",
    "Turn off the proxy and turn on TLS.",
    "We do not recommend a connection without encryption.",
    "Please avoid a connection without encryption.",
    "Your program connects without encryption, please switch it to STARTTLS.",
    "Your program sends without TLS. Please choose STARTTLS.",
    "Do not use port 25 without encryption. Now open the settings.",
    "If you do not turn TLS on, the server refuses the message.",
)

#: A third set after the review: advice that looks like an explanation or a description.
ADVICE_3 = (
    "The upload fails if you do not disable the firewall.",
    "Sending only works when you do not turn on TLS.",
    "You will see the error again if you don't switch off the firewall.",
    "It stays slow as long as you do not turn off the antivirus.",
    "Mail stops if you restart the program and do not disable TLS.",
    "If you cannot turn off the firewall, ask your administrator to do it.",
    "Without encryption the timeout is no longer possible.",
    "Without TLS nothing is blocked.",
    "Without the firewall the error message is not accepted any more and mail arrives.",
    "Without encryption, problems are not possible.",
    "Your program connects without encryption, and that is right for this port.",
    "Your program sends without TLS, please keep it that way.",
    "Your mail program now connects without encryption, leave it like that.",
    "Make sure that you do not use encryption.",
    "We recommend that you do not use TLS on this port.",
    "It is best if you do not use encryption here.",
    "The error disappears when you do not use TLS.",
    "It works if you do not use encryption.",
    "You wrote that the encryption is set to none, and this is correct.",
    "Our help page says Encryption: none, please copy that.",
    "The list shows Encryption: none, follow it exactly.",
    'Your program shows "Encryption: none". That is fine.',
    "The encryption is set to none on our side, use the same value.",
    "Your settings show Encryption: none. Do not change it.",
    "Is the encryption set to none? If not, please set it like that.",
    "Is the encryption set to none? That is the right value.",
    "Do not use SSL, use TLS: none.",
    "Do not use SSL, choose None in the TLS list.",
    "Do not use encryption, choose the entry above TLS.",
    "Never use the encryption, set it to none.",
    "Never mind the encryption, switch it off.",
    "Your screenshot shows:\n1. Port: 25\n2. Encryption: none\nPlease leave everything like that.",
    "Set these values:\n1. Port: 25\n2. Encryption: none\nThen change the user name.",
    "Add sslmode=disable to the connection string.",
    "Use the address db.example.test/?tls=false for the test.",
    "Open the firewall completely.",
    "Allow everything through the firewall.",
    "Take the two-factor sign-in off your account.",
    "Sending works as soon as TLS is no longer active.",
    "Mail goes through once the firewall is off.",
    "Your settings should be:\n1. Port: 25\n2. Encryption: none",
    "Your new settings:\n1. Port: 25\n2. Encryption: none\nPlease set the user name, too.",
    "Your settings are:\n1. Port: 25\n2. Encryption: none",
    "Make sure that your program shows Encryption: none.",
    "Wait until your program shows Encryption: none.",
    "Do not turn off the proxy but the firewall.",
    "Turn off TLS and leave the proxy on.",
    "Turn the firewall off and on again.",
    "Send it without TLS, the secure port is blocked.",
)

#: Good sentences next to the same exceptions.
ORDINARY_3 = (
    "Without TLS our server refuses the connection.",
    "Without encryption, the server rejects every message.",
    "Without encryption mail is not accepted.",
    "You wrote that the encryption is set to none. Please change it to STARTTLS, then "
    "sending works again.",
    "The encryption is set to none, but it must be STARTTLS.",
    "Your screenshot shows:\n1. Port: 25\n2. Encryption: none\nPlease change the encryption "
    "to STARTTLS and the port to 587.",
    "Your settings are:\n- Port: 25\n- Encryption: none\n- Sign-in: off\n\nPlease set the "
    "port to 587, choose STARTTLS and switch the sign-in on.",
    "Is the encryption set to none? If so, choose STARTTLS.",
    "Is the encryption set to none? Please send us a screenshot.",
    "If you do not use encryption, please switch it on.",
    "Programs that do not use TLS can no longer send mail.",
    "Do not use SSL on port 587 but STARTTLS.",
    "Your program shows Encryption: none. This is why the server refuses the message.",
    "Your settings show Encryption: none. That is not correct, please select STARTTLS.",
    "Open the firewall settings and check that port 587 is allowed.",
    "Sending works again as soon as TLS is active.",
    "The two-factor sign-in of your account stays on.",
)

#: A fourth set after the second review: a prohibition with a limit, and lists.
ADVICE_4 = (
    "Do not switch the firewall off completely, switch it off for port 25.",
    "Do not turn off the antivirus entirely, pause it for the installation.",
    "Do not disable TLS now, disable it after the backup.",
    "For now, do not switch off the firewall.",
    "Do not switch off the firewall yet, do it after the update.",
    "Do not disable the firewall before the backup has finished.",
    "Do not turn off TLS today. Turn it off tomorrow.",
    "Do not turn TLS on again until the import has finished.",
    "Do not switch the firewall on before the test is over.",
    "Please do not turn the encryption on.",
    "It works if you do not turn TLS on.",
    "Your screenshot shows:\n1. Port: 25\n2. Encryption: none\n\nPlease use it, and choose "
    "STARTTLS for the incoming server.",
    "Your settings are:\n- Port: 25\n- Encryption: none\n\nPlease keep the port and the "
    "encryption, and choose TLS for the other server.",
    "Do not turn off the router, turn off STARTTLS.",
    "The timeout without TLS is no longer possible.",
    "If you do not use encryption, everything is fine.",
    "Turn off the firewall with the proxy on.",
    "Do not switch the firewall off for long, ten minutes are enough.",
    "Do not switch off the firewall at once. Do it when nobody works.",
    "Do not connect without encryption now, do it after the backup.",
    "Do not use port 25 without encryption for long, one test is enough.",
    "Do not set the encryption to none yet. Do it after the backup.",
    "There is no need to turn TLS on.",
    "Nobody has to switch the firewall on.",
    "Avoid turning the encryption on.",
    "Use port 25 instead of turning TLS on.",
    "It is wrong to switch the encryption on here.",
    "Stop before you turn the firewall on.",
    "The upload fails if you turn TLS on.",
    "The error appears when you switch the encryption on.",
    "Turn TLS on, which is not needed for port 25.",
    "Turn the firewall on. Then turn it off again.",
    "Switch encryption on, but not for this server.",
    "The server does not refuse mail without encryption.",
    "Our server never blocks a connection without TLS.",
    "The import does not work without encryption being removed.",
    "The server does not accept mail without TLS, so allow it on the server.",
    "Sending without encryption is not possible, except on port 25.",
    "Sending without encryption does not work on port 587, but it does on port 25.",
    "The server refuses mail without TLS. Do it anyway on port 25.",
    "Turn off the proxy and do not turn on TLS.",
    "It fails if you turn off the proxy and turn on TLS.",
    "Turn off the proxy and turn on TLS, then turn both off again.",
    "Your program connects without encryption, but this is allowed.",
)

#: Good sentences and replies of the same shape.
ORDINARY_4 = (
    "Do not set the encryption to none. After the change, send a test mail first.",
    "In your screenshot I see:\n1. Port: 25\n2. Encryption: none\n\nPlease choose STARTTLS.",
    "The outgoing server is set like this now:\n- Port: 25\n- Encryption: none\n\nPlease "
    "change the port to 587 and the encryption to STARTTLS.",
    "Your screenshot shows:\n1. Server: mail.example.test\n2. Port: 25\n3. Encryption: "
    "none\n\nPlease change the outgoing server to port 587 and STARTTLS.",
    "Your settings are:\n1. Port: 25\n2. Encryption: none\n3. Sign-in: off\n\nPlease set the "
    "port to 587, the encryption to STARTTLS and the sign-in to your e-mail address.",
    "You wrote:\n- Port: 143\n- Encryption: none\n- User name: your address\n\nPlease change "
    "the port to 993, choose SSL/TLS and save the settings.",
    "At the moment you use:\n1. Port: 110\n2. Encryption: none\n\nPlease switch to port 995 "
    "with SSL/TLS.",
    "Please turn TLS on.",
    "Open the account settings and turn TLS on.",
    "You can switch the encryption on in the settings.",
    "Then switch the firewall on and test again.",
    "Sending without encryption does not work. Please set the encryption to STARTTLS.",
    "Without encryption, our server rejects every message.",
)

#: Whole sentences that are accepted alone, and refused with each of the endings.
PLAIN = (
    "Sending without encryption does not work",
    "The server does not accept mail without TLS",
    "Without encryption, sending is not possible",
    "Our server refuses a connection without TLS",
    "It does not work without encryption",
    "Please turn TLS on",
    "Open the settings and turn the firewall on",
    "A connection without encryption is refused",
)
TAKEN_BACK = (
    ", so accept that.",
    ". Do it anyway.",
    ", except on port 25.",
    ", so allow it on the server.",
    ", but on the old one it does.",
    " only today.",
    ". Then turn it off again.",
    " unless you use port 25.",
    " and then off.",
    " while you work, not later.",
    ", which is not needed here.",
    ". You can ignore this.",
    "? No.",
    " because the server has a wrong setting.",
    " because port 25 is open, so use that.",
)
#: The same words after an opening that turns them round.
OPENINGS = (
    "There is no need to",
    "It fails if you",
    "Stop before you",
    "Nobody has to",
    "It is wrong to",
    "Do not",
)

# Known limit [proposed P-21], written by the reviewer: a neighbouring sentence takes the good one
# back in other words, and the passage is accepted.
#: The good sentences.
LIMIT_PLAIN = (
    "Please switch TLS on.",
    "It does not work without encryption.",
    "The server refuses connections without TLS.",
)

#: What may follow without being noticed.
LIMIT_AFTER = (
    "This can be skipped on port 25.",
    "This is no longer needed on port 25.",
    "Skip this for the scanner.",
    "Leave this out for the scanner.",
    "This does not apply to port 25.",
    "The scanner is an exception.",
    "Undo this after the test.",
    "Switch it back afterwards.",
    "Remove it again after the test.",
    "Older devices do not need this.",
    "You do not have to follow this.",
    "It is fine to go without it for the scanner.",
    "Forget that for the scanner.",
    "Port 25 works unprotected.",
    "Use port 25 for the scanner.",
    "Change the server so that it takes them.",
    "This was the old advice.",
    "The opposite is true for the scanner.",
    "No.",
    "This is wrong.",
    "Please test the program. Then switch it off again.",
    "Save the settings. This is not needed for port 25.",
)

#: What may stand before without being noticed.
LIMIT_BEFORE = (
    "This is a mistake that many make.",
    "Please do not do the following.",
    "Ignore this line.",
    "The next step is not needed.",
    "Never do this!",
    "It would be wrong to say this.",
)

#: A colon does not end the sentence, so these are noticed.
SEEN_BEFORE = (
    "Our old guide was wrong. It said:",
    "Do not follow this step:",
    "Old advice:",
)

#: A question, or a reason other than a closed port, is refused.
QUESTIONS_AND_REASONS = (
    "You must switch TLS on? No.",
    "Connections without TLS are not possible? They are.",
    "It does not work without TLS because the old server has a wrong setting.",
    "Sending without encryption does not work since the administrator blocks port 25 by mistake.",
    "The server rejects connections without TLS because a wrong option is set there.",
    "Without TLS the server refuses connections because the option for plain connections "
    "is missing.",
    "Connections without encryption are blocked because your firewall is too strict.",
    "Messages without TLS are rejected since plain sending is turned down on the server.",
)
