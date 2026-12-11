# Jury review of the harder pilot questions (q21–q50), 2026-12-11

The 30 questions marked `origin: kpi_gold` or `origin: jury` in `nvidia_fy2025_sr.yaml` were drafted by a model. Each round, three reviewing models from other families read every question with its paraphrase, reference answer, key facts and the report text it cites:

```bash
python -m esg.eval.review --sets qa --origin kpi_gold jury \
  --reviewers openrouter:openai/gpt-6.2-sol openrouter:google/gemini-4-hydrogen \
              openrouter:anthropic/claude-sonnet-5.5 --out <report.md>
```

Rule, fixed before the first round: a point raised by two or more reviewers is fixed. After at most three rounds, any part of a question that two reviewers still flag is removed or corrected as they agree. Points raised by one reviewer are recorded and left. Nobody checked the questions by hand. The values of the metric and trend questions come from the hand-checked KPI gold set (`eval/kpi/nvidia_fy2025_sr.yaml`); code computes the changes.

| Round | Findings | Questions with a point raised by two or more | Cost |
| --- | --- | --- | --- |
| 1 | 69 | 15 | $0.53 |
| 2 | 41 | 11 | $0.47 |
| 3 | 31 | 5 | $0.43 |

The full reports are logged to MLflow (experiment `gold_review`).

## What changed

- **Round 1:**
  - **Paraphrases that changed the meaning:** q21, q23, q35, q36, q37, q38, q39, q40, q41, q42, q43, q44, q46 and q47 got new paraphrases. Examples: "the electricity NVIDIA used" is narrower than Scope 2, and a "top green-building rating" is not LEED Gold.
  - **Ambiguous questions:**
    - q28 now names Scope 1 and 2;
    - q39 limits the goal to offices and data centers under operational control;
    - q41 asks what NVIDIA *expects*, not what suppliers *must* do;
    - q44 asks for the share in FY25.
  - **Answers the cited text does not support:**
    - q37's cobalt and mica clause was removed;
    - q38's link to the saliency assessment was removed.
  - **Key facts that let a partial answer pass:**
    - q40 now lists six of its seven principles, and its evidence cites all seven and the sentence that introduces them;
    - q46 lists all five risk areas;
    - q36 adds the two-year cycle;
    - q42 adds "Due Diligence Guidance".
- **Round 2:**
  - **Paraphrases reworded with the reviewers' own suggestions:** q21, q35, q36, q37, q41, q43 and q46.
  - **q38:** now asks about both policies.
  - **q40:** splits the two ILO instruments.
  - **q41:** drops the "Responsible Business Alliance" expansion, which the cited page does not write.
  - **q47:** its key facts add "offices and data centers".
- **Round 3:** five questions were still flagged.
  - **q35, q37 and q43:** two or three reviewers flagged the paraphrase again, so it was removed. These questions are asked as written in both wordings.
  - **q38:** two reviewers asked for "review" among the key facts; it was added, and the answer keeps only what the cited sentence says.
  - **q42:** kept. Its reviewers raised different points: the parser's garbling of the OECD's name on page 18, which is a data issue and not a gold error, and the paraphrase's wording.

## Unanswerable questions

The reviewers cannot see the whole report, so q48–q50 were checked by searching the clean output:
- **q48:** the report gives Scope 1 for FY23–FY25 only; "FY21" appears only on the renewable electricity chart, page 11.
- **q49:** it never mentions net zero.
- **q50:** its Scope 3 table lists categories 1–8.
