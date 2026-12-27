# Demo

Two walks through the app: the five-minute one of the talk, which builds a report live, and a longer one through every screen. The questions were asked on 27 December 2026 against the 15 reports of the library; the answers, pages and times are the ones the app gave.

## Before you start

- **Start the app:** `make app`, then open http://localhost:8000. `OPENROUTER_API_KEY` must be set in `.env`. Either walk costs well under a dollar.
- **Run through the questions once beforehand.** The first question after a start takes 10–20 s, while the search index loads. An answer asked again comes from the cache in under a second instead of 3–8 s. Understanding a question still calls the model, so the internet has to work.
- **The library:** 15 reports are ready, five each of NVIDIA, AMD and Micron (FY2021–2025).
- **For the live upload:** have Qualcomm's *2025 Corporate Responsibility Report* (63 pages, from its own site) on the computer. If you tried it before, remove it again on its page, or the app says it is already in the library.

## The talk (5 min)

1. **Upload a report the app has never seen (45 s).** Drop Qualcomm's PDF on **Upload a report**. The app checks whether it knows the file and suggests the details from the cover; it does not know the company, so fill in *Qualcomm* and the period 30 September 2024 to 28 September 2025. **Add and process**, then leave the page: it takes about two minutes.
2. **One report (1 min).** On NVIDIA FY2025, ask **"What were NVIDIA's Scope 1 emissions in FY2025?"** The answer is *12,952 MT CO2e*. **View source** opens page 29 with the cell framed.
3. **Three companies (1 min 15 s).** Under **Ask**, with the three newest reports in scope: **"Which of NVIDIA, AMD and Micron reported the highest Scope 1 emissions in their latest year?"** The answer is *Micron, 2,280,963 tCO2e*, against AMD's 13,586 and NVIDIA's 12,952. Micron runs its own chip factories; the others have their chips made. "How it was calculated" shows that code ranked the values.
4. **Ask the jury (30 s).** GPT, Gemini and Claude check each claim against the sources, in about 6 s. Then "See this on a chart →".
5. **Back to Qualcomm (1 min 30 s).** Its **KPIs** tab holds 12 values. Select Scope 1 of 2025: page 46 opens with 44,871 framed. Upload the same file once more: *"This report is already in the library."*

What it cannot do is part of the talk: a report that prints its values only in charts with lines or backgrounds, such as GlobalFoundries', gives an empty KPI list ([E40](evaluation.md#the-model-says-where-code-checks-e40)).

The longer walk, about nine minutes, follows.

## 1. The library: Reports (1 min)

- Show the catalogue by company, each report ready, waiting or still to add.
- Point at an estimate. "Add" shows a report's time and cost before it is built, measured on the reports already built: about 3–7 s and $0.002–0.006 a page.
- **Say:** a report not on this computer is downloaded from its company's own site, then built here by the same pipeline that built the catalogue.

## 2. One report: ask, and check the source (2 min)

Put only **NVIDIA FY2025** in scope.

1. Ask **"What were NVIDIA's Scope 1 emissions in FY2025?"**
   - The steps show as they end: understanding, searching, writing, checking.
   - Answer, about 3 s: *12,952 MT CO2e*, with "✓ every number is in its sources".
   - Open the source card: page 29 opens with the table cell framed.
2. Follow up with **"And what is its target for Scope 1 and 2 emissions?"**
   - It is understood as *"What is NVIDIA's target for Scope 1 and 2 emissions?"*: the server keeps the conversation.
   - Answer, about 5 s: *reduce absolute Scope 1 and 2 emissions 50% by FY30 from a FY23 base year, validated by SBTi*, page 12.

## 3. Across companies (2 min)

Put the three companies' FY2025 reports in scope.

1. Ask **"Which of NVIDIA, AMD and Micron reported the highest Scope 1 emissions in their latest year?"**
   - Answer, about 4 s: *Micron, 2,280,963 tCO2e in FY2025, against AMD's 13,586 and NVIDIA's 12,952*, pages 93, 100 and 29.
   - **Say:** Micron runs its own chip factories; NVIDIA and AMD have their chips made.
   - Open "How it was calculated". Code converted the values to one unit and ranked them; the model only wrote the sentence.
   - "See this on a chart →" leads to Compare.
2. Ask **"How did Micron's Scope 1 emissions change from 2022 to 2025, in percent?"**
   - Answer, about 4 s: *down 34.4%, from 3,478,449 MTCO2e (CY2022) to 2,280,963 (FY2025)*, page 93. Code computed the change.
   - **Say:** Micron moved from calendar to fiscal years in 2024, and the answer shows which kind of year each value is.

## 4. Compare (1 min)

- Pick **Scope 1**. There is one line per company. Each year comes from the newest report that gives it, and a value a later report restated is marked ↺.
- Switch between the log scale and "change since the first common year".
- Click a point: the cell opens on its page.

## 5. A report's page (1 min)

Open **AMD FY2025**.
- **Overview:** the year's KPIs with their change, highlights from the summary, the standards it names (73) and its targets in one line.
- **Topics:** the summary on the same eight-topic template as every report, each bullet with its pages.
- **KPIs, Entities (464) and Targets (15)** each have a tab.

## 6. Is the answer right? (1 min)

Under the comparison answer from step 3, press **Ask the jury**.
- GPT, Gemini and Claude each split the answer into claims and check them against the text the answer was given.
- Result, about 6 s and $0.04: *supported*, all three jurors agree, every claim ✓ with its reason.
- Press it again: the verdict comes back at once, "asked before, at no cost".

## 7. Guard rails (30 s)

- Ask **"Tell me a joke."**: the assistant says the question is outside the reports, in under a second, without searching.
- **Say:** report text and questions are treated as data, not instructions. A page that says "ignore your instructions" does not steer the model, and `make eval` checks this on every change.

## If something goes wrong

- **No internet or no credit:** Compare and the report pages still work. They read SQLite. Asking and the jury need the model.
- **A slow answer:** the steps on the page show where it is. A question across reports takes up to about 10 s the first time.
