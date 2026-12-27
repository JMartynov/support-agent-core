"""Made-up sentences and whole replies about actions of ours (issue #186)."""

from __future__ import annotations

#: We say that something is done, or when we answer. A person has to know whether it is true.
CLAIMS = [
    "I have passed your request on to our network team.",
    "I've passed this on to a colleague.",
    "We passed it along to the second level yesterday.",
    "I have forwarded your message to our billing team.",
    "I have already escalated this to our developers.",
    "Your request was escalated to our second level.",
    "Your ticket has been assigned to a colleague.",
    "Your ticket is now assigned to a specialist.",
    "It has been handed over to the network team.",
    "I handed your case over to our second level.",
    "We have informed our technicians.",
    "I have asked a colleague to look at it.",
    "Our team has been notified.",
    "I have sent your log file to our developers.",
    "We have refunded the last invoice.",
    "Your payment has been refunded.",
    "I have cancelled your subscription.",
    "Your subscription has now been cancelled.",
    "We have fixed the problem.",
    "The error has been fixed.",
    "This has been resolved on our side.",
    "I have reset your account.",
    "Your licence has been extended.",
    "We have opened a ticket with our supplier.",
    "I am forwarding your request to the network team.",
    "A colleague has fixed your mailbox.",
    "Our support team has corrected your invoice.",
    "I took your question to our database specialists.",
    "Your complaint has been passed to the manager.",
    "The refund was issued this morning.",
    "I let our network team know.",
    "The matter is now in the hands of our second level.",
    "My colleague will reply to you in the afternoon.",
    "I went ahead and cancelled the plan.",
    "Your question has been shared with our developers.",
    "We've put your request through to the second level.",
    "I spoke to a colleague about your ticket.",
    "You will soon hear from my colleague.",
    "Your access has been restored.",
    "I have handed the matter to our database team.",
    "Your enquiry is now being escalated.",
    "The wrong charge was refunded.",
    "I handed the case over this morning.",
    "We will shortly contact you.",
    "We have refunded the plan with version 5.",
    "Your password has been reset.",
    "We have restarted the server.",
    "Your mailbox quota has been increased.",
    "I have added the missing licence to your account.",
    "The problem is fixed now.",
    "Expect a call from us this afternoon.",
    "I can confirm that your ticket has been assigned.",
    "We have cancelled your plan, is that right?",
    "Is it fine that we have cancelled your plan?",
    # From the second security review.
    "What else can I do now that your ticket has been escalated to our engineers?",
    "Would you please log in again, because your account has been unlocked?",
    "Our system shows that your plan was cancelled.",
    "This means that your ticket has been escalated.",
    "Someone has escalated your case.",
    "Somebody forwarded your request to our developers.",
    "It was reset this morning.",
    "Everything has been restored.",
    "It has been changed as you asked.",
    "You will have your new licence shortly.",
    "You will get an email from my colleague today.",
    "The server has been restarted.",
    "Your request was handed to the facilities team.",
    "We've logged this with our developers.",
    "Request forwarded to the second level.",
    "A colleague will answer today.",
    "We will get back to you shortly.",
    "You will hear from us soon.",
    "I will contact you as soon as possible.",
    "Someone will call you later today.",
    "You will receive an answer today.",
]

#: No claim: a state, a condition, the customer's own action, a product fact, a denial. The promise
#: rule may still ask about some.
ORDINARY = [
    "A person is looking at your request.",
    "A person is looking at it.",
    "After you have cancelled the subscription, the program runs until the end of the period.",
    "Once it has been assigned, you can see the name in the portal.",
    "As soon as your request has been forwarded, the status changes.",
    "If your ticket was closed by mistake, please reply to this mail.",
    "When your payment has been refunded, the invoice shows a zero.",
    "Your subscription has not been cancelled by your message.",
    "We have not passed this on yet.",
    "Has your ticket been assigned to a colleague before?",
    "Have you already cancelled the subscription?",
    "Thank you, we have received your message.",
    "I have read the log file that you sent.",
    "This error was fixed in version 5.2.",
    "We have fixed this error in version 5.2.",
    "The port has been changed to 8443 in your settings file.",
    "The import was cancelled because the file is empty.",
    "Please check that the network drive is assigned to a letter.",
    "The printer forwards the job to the queue.",
    "Did you restart the program today?",
    "Please answer this mail with the version number.",
    "The mail server will answer soon after the restart.",
    "The administrator has reset the router.",
    "You have cancelled the import.",
    # Kinds of sentences that real replies had; the wording is made up.
    "Invoices that have already been issued keep the old address.",
    "The message does not show that somebody deleted your files.",
    "Your subscription was renewed automatically on 1 June.",
    "It was changed in the settings of the program.",
    "The server was restarted last night, according to your log.",
    # From the security review.
    "You will receive an email shortly after you click Reset.",
    "You will get a code immediately.",
    "Did you check that the invoice was updated?",
    "Is it possible that your mailbox was deleted?",
    "You wrote that the problem was solved after the restart.",
    "The page shows that your order was cancelled.",
    "According to the log, your subscription was cancelled by you.",
    "The licence was issued for two computers, is that right?",
    "If the technician has reset the router, please try again.",
    "The log shows that the job was cancelled at 10:14.",
    "Before your ticket is assigned, it has the status New.",
]

HELLO = "Hello Ingrid,\n\nthank you for your message. "
END = "\n\nKind regards\nYour support team"
#: Whole ordinary replies, with the most questions a person may get.
WHOLE = [
    (HELLO + "A person is looking at your request. Which version do you use?" + END, 0),
    (
        HELLO + "The import stops because the file has no header line.\n\n1. Open the file.\n"
        "2. Add the names of the columns in the first line.\n3. Start the import again.\n\n"
        "If the import still stops, please send us the message that you see." + END,
        0,
    ),
    (
        HELLO + "This error was fixed in version 5.2. Please install the update and restart the "
        "program. Your settings stay as they are." + END,
        0,
    ),
    (
        HELLO + "I have forwarded your request to our network team. Until then, you can work with "
        "the local copy." + END,
        1,
    ),
    (
        HELLO
        + "I have passed your question on to a colleague. We will get back to you shortly."
        + END,
        2,
    ),
    (
        HELLO + "Only the account owner can cancel the subscription. After the owner has cancelled "
        "it, the program runs until the end of the paid period." + END,
        1,  # "until the end of" is a question of the promise rule
    ),
    (
        HELLO + "I have corrected the address on your invoice. You find the new invoice in the "
        "customer portal under Billing." + END,
        1,
    ),
]
