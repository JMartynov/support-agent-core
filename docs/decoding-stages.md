# Decoding stages of a message

An adapter returns text with character references decoded once. `&lt;b&gt;` in that text is what the customer typed.
Earlier the core decoded once more and used the result for everything.

## Which rules depend on the second decoding

| Rule | Needs it for | Text it reads now |
| --- | --- | --- |
| Stop topics, topic, risk, mandatory fields, facts | `re&#102;und` | `rule_text` |
| Injection signals | `ignore previous&#32;instructions` | the raw text and `rule_text` |
| Masking, credential signal | `jane.doe&#64;example.test` | every stage |
| Grounding evidence | values the model quotes in either form | shown text and `rule_text` |
| Duplicate search, knowledge search | words behind a reference | `normalize`; `rule_text` for the search |
| Customer replies (`replies/`) | as above | unchanged: the raw text and `normalize` |

## What a customer could hide

- **With the second decoding (before):** a line typed as `&gt; …`, or everything after a line typed as `&#45;&#45;`, a
  header typed as `Subject&#58; …` or a disclaimer with one encoded letter. The decoding turned it into a quote, a
  signature, a header or a disclaimer, and it was dropped. Staff saw the text, but no rule and no model did. The subject
  and the names of attachments were not decoded for the rules at all.
- **Without it:** every word with one encoded letter, and every encoded address or password.

## What the core does now

- **Rules** read `rule_text`: everything `normalize` returned before, plus every line that differs at another stage.
  `normalize` itself also keeps lines that only the decoding would have dropped.
- **The model** reads `shown`: the text as typed, masked. If the masking recognises a value only after decoding, the first
  stage that hides nothing is shown instead, at worst the last one. A value that only an earlier stage recognised is
  hidden there too, as whole words.
- `wrap_untrusted` writes a typed `&lt;` as `&amp;lt;`, so that the model can tell it from an escaped `<`. Other `&`, as in
  links, stay.
- At most three decodings after the adapter's own. Before, there was one.

## Gaps inside a number

The masking also finds a card number, a phone number or an IBAN with other gaps than a plain space or "-": `&nbsp;`,
`&#160;` and the like (also encoded again), thin and other wide spaces, characters without width, and typographic dashes.
The masked text is read again with plain gaps, so whatever is hidden as written stays hidden. A text in which the second
reading finds nothing stays as it was written.

An IBAN with dashes is masked in groups of four with the length of its country and correct check digits.

Limits:

- **Too much is hidden sometimes.** Rows of long numbers can look like a card number, also with thin spaces between the
  thousands, as with plain spaces before. An id with dashes that looks like an IBAN by chance is masked too.
- **Not covered:** a written-out tab or line break (`&Tab;`, `&NewLine;`) inside a number, an IBAN with dashes over a line
  break, and an IBAN in lower case with written-out spaces when the text was not cleaned first.

## Digits next to a card number

"4111 1111 1111 1111 123" has 19 digits and is no card when read as one number. So the shapes 4-4-4-4, 4-6-5 and 4-6-4 are
also read alone, with any digits beside them, when the first digits belong to a card scheme and the check sum is right.

The three or four digits behind the card are hidden too (`[REDACTED:CARD_CODE]`), also behind an expiry date, a comma, a
colon, a dash, a tab or a line break. This is the last step, so that the next card or phone number is not taken for one.
"CVC", "CVV" and "CVN" with three or four digits are hidden without a card in the text as well; "security code" and the like
only when the text has a card.

- **Too much is hidden sometimes:** 14 of 100 rows with four numbers of four digits and one more number (10 before), and a
  small number behind a card, as in "card ..., 150 EUR".
- **Not covered:** a security number behind a full stop or an underscore, behind a date with words other than "exp",
  "expiry" and "expires" before it ("valid thru 12/27 123"), or without a name before the card
  ("123 4111 ..."); a card right behind other digits and a dash, as in "42-4111 1111 1111 1111", which looks like an id; and
  a card over a line break with another group of four digits next to it that is no expiry date from 2020 to 2049, which
  looks like a table, or with a colon and other text behind it, which looks like a log ("1111 1111: please refund").
- **Not covered either:** a security number on the line below when the date stands on the line of the card
  ("... 12/27", then "123"); and, when both stand on the line below, with "code" between them or with a date without "/"
  ("exp 12-27 123", "1227 123"), which looks like a row of numbers.
- A log line that ends with the number of a process, before a line like "1234567890: 123", is sometimes hidden: 44 of 2,000
  made-up pairs.

## Texts that were cut

A connector cuts a ticket before the core masks it, so a cut can leave half a card number. `guardrails/cut_text.py` is the
only place that reads a message or a subject for the model, a note or a tool result (`read_body`, `read_subject`,
`read_excerpt`). It masks the whole text first and cuts afterwards. New code must use it instead of `entry.body` or
`bundle.subject`.

| What is known | What is shown |
| --- | --- |
| The text was not cut | The text as before |
| Cut, with the whole text (`untrimmed`) | The beginning of the masked whole text, at most as long as the cut text was; the marker counts the omitted bytes of the masked text |
| Cut, and the whole text has more than 20,000 characters | The same from its first 20,000 characters (at least twice the cut text) without their last 500; the marker says "at least" |
| Cut, only the marker is there | The masked text without its last 500 characters; the marker says "at least" |

The rules still read all the text there is. When only the marker is there, the search in the knowledge base uses this text
too, so its query can hold half a value. The query stays in the program: it goes only to the local database, and it is
not shown, stored or logged.

A subject is cleaned as one line (`one_line`): markup and repeated spaces go, but a beginning such as "From:" stays.

## Pictures

A program that shows Markdown loads a picture at once, and its address can carry data out. `neutralize_markdown_images`
removes the address in text for the model and in internal notes: `![a](address)`, `![a][r]`, `![a][]`, `![r]` with
`[r]: address`, and `<img>`. Only a `[r]: address` that a picture of the same text uses is changed, so log lines,
`[INFO]`, array indexes and ordinary links stay. A customer reply with `![` is refused, not changed.

## Limits

- **What the model writes in its own chat window does not pass through the core.** If it writes a picture there, for example
  because a customer text asked for it, the chat program may load it.
- `Great![1]` with a source list `[1]: address` is a picture in Markdown, so this source loses its address. A picture or an
  open `![` in a code example can also cost a link of the same paragraph.
- Each message is cleaned on its own. A `[r]: address` in one message and `![a][r]` in another both stay.
- An adapter that returns undecoded HTML is not wrong for the rules, but the model then sees `&nbsp;` and the like, and
  lines typed as `&gt;` count as the customer's own.
- Markup that is not encoded is removed as before, for the rules and the model.
