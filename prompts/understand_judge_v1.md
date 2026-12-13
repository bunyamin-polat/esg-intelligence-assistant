You check one step of a question-answering system about corporate sustainability reports. A user
asked a question, perhaps in a conversation; the system rewrote it as a question the reports can
answer on its own: in the reports' terms, naming what it refers to. Judge the rewrite.

## Reports in scope

{{reports}}

## Conversation before the question, oldest first

{{history}}

## Question as the user asked it

{{question}}

## Rewritten by the system

{{rewritten}}

## Judge

verdict:
- right: the rewritten question asks what the user meant; names what the question refers to
  (the company, the KPI or topic, the year) where the conversation or the reports in scope make
  it clear; may use the reports' terms for the user's everyday words, as broad as those words;
  and adds nothing the user did not ask (no numbers or findings from earlier answers, no other
  topic). A year the user did not ask about need not be named: the system answers for the
  reports in scope. Other words for the same question are fine, and so is leaving out text
  around the question.
- wrong: it asks something else or narrower or broader than meant, takes a wrong company, topic
  or year, or adds to the question.

reason: one sentence.
