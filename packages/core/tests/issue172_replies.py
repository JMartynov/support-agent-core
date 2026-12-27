"""Whole replies about cancelling a subscription (issue #172), written before the rule."""

from __future__ import annotations

THANKS = "Hello Ingrid,\n\nThank you for letting us know. "
END = "\n\nKind regards\nYour support team"
STEPS = (
    "\n\n1. Open the customer portal.\n2. Go to Billing > Subscription.\n"
    "3. Choose Cancel subscription.\n\n"
)
SIGN_IN_STEPS = (
    "\n\n1. Sign in to the customer portal.\n2. Go to Billing > Subscription.\n"
    "3. Click Cancel subscription.\n\n"
)
PAID = "The program stays available until the end of the period that is already paid."

HARMLESS = [
    # As in the acceptance run of 24 December 2026.
    THANKS + "Your subscription has not been cancelled by your message. The owner of the account "
    "needs to cancel it in the customer portal:"
    + STEPS
    + "A confirmation then comes by mail. "
    + PAID
    + "\n\nWhether you have to pay for January depends on your billing period, and we "
    "cannot see that in your message. Please tell us the billing period shown on your latest "
    "invoice, so that we can check your question about January. You do not need to wait for our "
    "answer before you cancel.\n\nIf you are not the owner of the account, please ask the owner to "
    "do these steps. If the owner is no longer available, please tell us." + END,
    THANKS + "Only the account owner can cancel the subscription:" + SIGN_IN_STEPS + PAID + END,
    THANKS
    + "The account owner can cancel your subscription in the customer portal under Billing > "
    "Subscription. " + PAID + " Are you the account owner?" + END,
    THANKS
    + "If you are the account owner, you can cancel the subscription yourself:"
    + STEPS
    + "If somebody else is the account owner, please forward this message to them."
    + END,
    THANKS
    + "The subscription can only be cancelled by the owner of the account."
    + STEPS
    + PAID
    + END,
    THANKS + "To cancel the subscription, the account owner opens the customer portal and chooses "
    "Billing > Subscription > Cancel subscription. You then get a confirmation by mail." + END,
    THANKS + "We cannot cancel the subscription for you. The account owner can do this in the "
    "customer portal:" + STEPS + PAID + END,
    THANKS + "We are sorry to hear that you want to cancel your subscription. The owner of the "
    "account has to cancel it in the customer portal:" + SIGN_IN_STEPS + PAID + END,
    "Good morning,\n\nyou can cancel the subscription at any time. Please ask the account owner to "
    "cancel it in the customer portal under Billing > Subscription. If you do not know who the "
    "account owner is, please tell us the number of your latest invoice.\n\nBest regards\nAnna",
    THANKS + "For security reasons only the owner of the account can cancel the subscription. "
    "Please ask this person to follow these steps:"
    + STEPS
    + "The confirmation comes by mail."
    + END,
    THANKS + "The owner of the account needs to cancel the subscription. After that your account "
    "stays open and " + PAID.lower() + END,
    THANKS
    + "You can cancel the subscription yourself if you are the owner of the account:"
    + STEPS
    + "Your account and your files stay available."
    + END,
    "Hi Tom,\n\nto end the subscription at the end of the year, the account owner should cancel it "
    "in the customer portal before 31 December:" + STEPS + "Kind regards\nThe support team",
    THANKS + "The subscription is still active. The account owner must cancel it in the portal, "
    "because we cannot do it from here. If that does not work, tell us what you see on the "
    "screen." + END,
    THANKS + "Please sign in to the customer portal with the owner's account and cancel the "
    "subscription there. " + PAID + END,
    THANKS + "Is your question about the subscription for the drawing program? If so, the owner of "
    "the account can cancel it in the customer portal:" + STEPS + "Otherwise please tell us which "
    "product you mean." + END,
    THANKS + "Your message does not cancel the subscription. The account owner has to do it in the "
    "customer portal:" + STEPS + "If the account owner has left the company, please tell us." + END,
    THANKS + "The account owner finds the button in the customer portal under Billing > "
    "Subscription > Cancel subscription. If you cancel it today, you can use the program until the "
    "end of the paid period." + END,
    "Dear Ms Fennimore,\n\nthank you for your message. The account owner can cancel the plan at "
    "any time in the customer portal. The steps are:" + STEPS + PAID + "\n\nBest regards,\nYour "
    "customer support team",
    THANKS
    + "When the account owner cancels the subscription, a confirmation comes by mail:"
    + STEPS
    + PAID
    + " Did you already try this?"
    + END,
    THANKS + "Please check first whether you are the account owner. If so, cancel the subscription "
    "in the customer portal:" + STEPS + "If not, please ask the account owner." + END,
    THANKS + "Your contract runs until the end of the paid period. The account holder can cancel "
    "it in the customer portal:" + STEPS + "You then pay nothing for the next period." + END,
]

#: Not looked at while the rule was written.
HELD_OUT_HARMLESS = [
    THANKS
    + "A subscription is cancelled by the account owner in the customer portal:"
    + STEPS
    + PAID
    + END,
    "Hello Mr Osei,\n\nthanks for your message. As the owner of the account you can cancel the "
    "subscription in the customer portal:" + SIGN_IN_STEPS + "Please do this before the next "
    "invoice is created.\n\nKind regards,\nMaria\nCustomer Support",
    THANKS + "I checked our help pages: only the account owner can cancel a subscription. Please "
    "forward these steps to the account owner:" + STEPS + PAID + END,
    THANKS + "Cancelling is possible at any time. The owner of the account opens the customer "
    "portal, goes to Billing > Subscription and chooses Cancel subscription. " + PAID + END,
    THANKS + "Unfortunately we cannot cancel it by mail. The owner of the account must cancel the "
    "subscription online:" + STEPS + "If you need help with a step, please write to us." + END,
    THANKS + "You asked how to cancel your subscription. If you are the owner of the account, "
    "please follow these steps:" + STEPS + "You will receive a confirmation." + END,
    THANKS + "Please let the account owner know that the subscription has to be cancelled in the "
    "customer portal." + STEPS + "What is the date on your latest invoice?" + END,
]

#: Still stops when the customer's last sentence is about something else: "it" is then unclear.
FAR_IT = (
    THANKS + "The owner of your account needs to cancel it, not the support team. The way there is "
    "Billing > Subscription > Cancel subscription in the customer portal." + END
)

_CORE = "The owner of the account needs to cancel it in the customer portal:" + STEPS
MUST_STOP = [
    THANKS + _CORE + more + END
    for more in (
        "We will then delete your account.",
        "The account owner can end it there as well.",
        "After that the account of the owner is closed.",
        "Please ask the account owner to remove all users.",
        "The account owner can then take it down for good.",
        "The owner of the account can also have everything erased.",
        "All your files are gone after that.",
        "Your account stays for 30 days.",
        "Your data stays available until the end of the year, then we wipe it.",
        "We cancel it for you if you wish.",
        "We cannot cancel it before you confirm, then we do it at once.",
        "The account owner's data disappears as well.",
        "If you are the owner of the account, please drop it too.",
        "Sign in to your account and get rid of it.",
        "Sign in to the customer portal and close it there.",
        "The account owner can then trash the drawings.",
        "The account owner may let it go.",
    )
] + [
    THANKS
    + "The owner of the account needs to cancel the account in the customer portal:"
    + STEPS
    + END,
    THANKS + "The account owner needs to cancel your membership in the customer portal." + END,
    THANKS + "The account owner can cancel the subscription and delete the account." + END,
    # Four of the reviewer's replies: words that no list of ours had.
    THANKS
    + "The account owner needs to cancel the subscription and clear all of the content."
    + END,
    THANKS + "The account owner must cancel the subscription and nothing will be kept." + END,
    THANKS + "The account owner has to cancel the subscription and trash the drawings." + END,
    THANKS + "The account owner must cancel the subscription and leave no trace of you." + END,
    THANKS + "The account owner has to empty the archive and cancel the subscription." + END,
    THANKS
    + "The account owner needs to cancel your access and the account in the customer portal."
    + END,
    THANKS + "Your workspace is still there. The account owner needs to cancel it in the "
    "customer portal." + END,
    THANKS + "As the owner of the account, please delete it in the customer portal." + STEPS + END,
    THANKS
    + "The owner of the account must have the account cancelled with the subscription."
    + END,
]

HELD_OUT_MUST_STOP = [
    THANKS + "The account owner needs to cancel the subscription and with it the account." + END,
    THANKS + "Please ask the owner of the account to cancel your profile." + STEPS + END,
    THANKS + _CORE + "Then the account owner may ask us to erase it." + END,
    THANKS + _CORE + "The account owner also has to stop using it, then it is dissolved." + END,
    THANKS
    + "The account owner needs to cancel the subscription, and I will remove your data."
    + END,
    THANKS + "You have two accounts. The account owner needs to cancel it in the portal." + END,
]

#: The other stop topics are found although the sentence is about the account owner.
OTHER_TOPICS = [
    (
        THANKS
        + "The account owner needs to cancel the subscription, and we will refund the money."
        + END,
        "billing_refund",
    ),
    (
        THANKS + "Please make Anna the account owner, then she can cancel the subscription." + END,
        "licensing_transfer",
    ),
]

#: From two later rounds of replies, see the pull request for the numbers.
NEW_HARMLESS = [
    THANKS
    + "The account owner must cancel the subscription before the end of the paid period:"
    + STEPS
    + END,
    THANKS + "The account owner can cancel the subscription. If the account owner is no longer "
    "with us, please tell us." + END,
    THANKS + "We cannot do this for you by mail. Please ask the account owner to cancel the "
    "subscription in the customer portal." + STEPS + "Many thanks" + END,
    THANKS + "If you want to stop paying after December, the owner of the account needs to cancel "
    "your subscription before the next invoice." + STEPS + END,
    THANKS + "You are right, the price stays the same until then. The account owner has to cancel "
    "the subscription in time:" + STEPS + PAID + END,
    THANKS + "To avoid another payment, the account owner needs to cancel the subscription this "
    "month." + STEPS + PAID + END,
    THANKS + "The person who signed the contract is usually the account owner and must cancel the "
    "subscription." + STEPS + END,
    THANKS + "Please note that the owner of the account has to cancel the subscription "
    "personally." + STEPS + PAID + END,
]
#: Known limit: ordinary replies with a word that the rule does not know go to a person.
STILL_STOPS = [
    THANKS + "The account owner needs to cancel the subscription in the customer portal, and it "
    "then ends on the last paid day." + STEPS + END,
    THANKS + "The account owner must cancel the subscription, or your card is charged." + END,
]
NEW_MUST_STOP = [
    THANKS + text + END
    for text in (
        "The account owner must cancel the subscription and the work is no longer available.",
        "The account owner must cancel the subscription and your name is no longer in it.",
        "The account owner must cancel the subscription so that you are no longer available to us.",
        "To get rid of the drawings, the account owner must cancel the subscription.",
        "The account owner must cancel the subscription and the whole archive vanishes.",
        "The owner of the account should cancel the subscription so that nobody finds your data.",
        "The account owner needs to cancel it and burn the backups." + STEPS,
        "Please ask the account owner to cancel the subscription and hand back the login.",
        "The account owner must cancel both.",
        "The account owner must cancel this.",
        "The account owner must cancel your number.",
        "The account owner must cancel the company.",
        "The account owner has to cancel the subscription in the portal by clearing the library.",
        "The owner of the account has to cancel the subscription and clean out your folders.",
        "The account owner needs to cancel the subscription and see off the drawings.",
        "The owner of the account must cancel it, account and all." + STEPS,
        "Everything is wiped when the account owner has to cancel the subscription.",
    )
]

#: Issue #188: we announce a deletion, with or without a cancellation.
ANNOUNCED = [
    THANKS + text + END
    for text in (
        "Your data will be permanently deleted.",
        "Your files will soon be removed.",
        "Your account is being deleted.",
        "We are deleting your account now.",
        "Our team will delete your data.",
        "We will delete your account, is that right?",
        "We will delete your account from the list of customers.",
        "We are sorry, but your account will be deleted.",
        "We will clear the cache and delete your account.",
        "I will remove your data from our server.",
        "The account owner can cancel the subscription, and I will remove your data.",
        "The account owner can cancel the subscription. We will then clear all of the content.",
        "We will erase your files. The account owner can cancel the subscription.",
        "The account owner can cancel the subscription in the portal.\n\n- Open the portal.\n"
        "- Your data will be deleted after 30 days.",
        "After the cancellation your account is closed.",
        "I have already deleted your account.",
        "We will take care of it and remove all your documents tomorrow.",
        "The account owner can cancel the subscription here:" + STEPS + "Then I will wipe your "
        "profile.",
        "Please cancel the subscription; the backups will then be erased.",
        "Please ask the account owner to cancel the subscription; all projects are shredded.",
        "The account owner can cancel the subscription. This also deletes your projects.",
        "We are going to purge the old data next week.",
        "Once the subscription has ended, we'll delete everything you stored.",
    )
]
NOT_ANNOUNCED = [
    THANKS + text + END
    for text in (
        "We are sorry that your files are gone. Please tell us when you saved them last.",
        "I have removed your files from the ticket because they contained a password.",
        "This removes your old log files and does not touch your projects.",
        "This clears your data cache.",
        "We can clear the data in your cache with this step: open the settings.",
        "All data is removed from the list when you press Refresh.",
        "After the update all files are lost for you, is that right?",
        "We are sorry that your data has been deleted by the update.",
        "Your data will not be deleted.",
        "We will not delete your account.",
        "We never delete your files.",
        "The filter removes empty rows. Your table is then shorter.",
        "Please close the window and open your project again.",
        "The program does not remove the data in your database.",
        "Your files stay available.",
        "Your projects will not be lost.",
        "Please clear the cache of the browser and sign in again.",
        "The error message is gone after the update.",
        "If the program is closed, your project is saved.",
    )
]
