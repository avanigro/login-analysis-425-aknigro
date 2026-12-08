# Findings and Interpretation

**Course/NetID:** [fill in, e.g. "ACC 625, jsmith22"]

This file is entirely yours — `bot.py` never reads or writes it. `FACTS.md`, the CSVs, and the charts are the computed half of this lab; this file is the judgment half. Replace every bracketed placeholder below with your actual answer. A few sentences per item is normally enough.

## Part 2 — Logins by day of week

[Does the day-of-week pattern make sense? Does the chart make anything easier to see than the numbers alone?]  Yes, the pattern makes sense since it more likely that people are trying to log in during the weekday rather than the weekend. It a lot easier to understand in the chart since it provides a visual image rather than a bunch of numbers.

## Part 3 — The failure-rate list

[What did you notice at the very top of the username failure-rate ranking, and why is it suspicious?]  The user at the top of the username failure is the admin. This is suspicious because they had 100% failure, meaning it could be someone trying to break in.

**Post-termination logins:** There were 4,595 logins (3,413 succeeded, 1,182 failed) dated at least one day after the employee's EndDate, spread across 5 terminated employees. Four of them left between September 28 and November 22, 2022 and their logins continued into November 29–30, 2022; the fifth, Kameko Mathwen, has an EndDate of September 14, 2013 and accounts for 3,255 of these logins between May 2 and November 30, 2022.

**Inactive accounts (30+ days, not terminated):** Of the 466 not-terminated employees with at least one login, 2 had not logged in for 30 or more days as of December 1, 2022: AFilon70 (last login August 16, 2022; 107 days) and EJeanneau51 (last login October 17, 2022; 45 days).

**Non-employee logins:** 1,277 login attempts used a username that is not in the employee file, all of them under the username "Admin". None succeeded; all 1,277 failed, and they came from 42 countries, none of them the United States, led by China (220), Canada (168) and Germany (159).

## Part 4 — Who deleted the records

Your candidate and one-sentence reasoning:

[Your answer and reasoning.]

The agent's take:
- Agent's answer: [paste it]
- Do you agree? [yes/no, and why or why not]

## Part 5 — Holidays

Your baseline/expectation and what the bot found:

[What did you expect, and what did the bot compute?]

The agent's take:
- Agent's answer: [paste it]
- Do you agree? [yes/no, and why or why not]

## Part 6 — Travel distance

Your threshold and what the bot flagged:

[What threshold or rule did you use, and how many pairs did it flag?]

The agent's take:
- Agent's answer: [paste it]
- Do you agree? [yes/no, and why or why not]

## Part 7 — What we found on our own

[What did you look for? What (if anything) did you find? Do you think it's worth escalating? What's one additional check that would help you decide?]
