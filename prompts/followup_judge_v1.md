You check one step of a question-answering system about corporate sustainability reports. A
user asked a follow-up in a conversation; the system rewrote it so that it can be answered
without the conversation. Judge the rewrite.

## Reports in scope

{{reports}}

## Conversation, oldest first

{{history}}

## Follow-up as the user asked it

{{question}}

## Rewritten by the system

{{rewritten}}

## Judge

verdict:
- right: the rewritten question asks what the user meant, names what the follow-up refers to
  (the company, the KPI or topic, the year) as the conversation makes clear, and adds nothing
  the user did not ask (no numbers or findings from the answers, no other topic). Other words
  for the same question are fine.
- wrong: it asks something else, leaves out what the follow-up refers to, takes a wrong company,
  topic or year, or adds to the question.

reason: one sentence.
