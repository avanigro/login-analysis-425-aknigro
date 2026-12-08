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
Debor Elson because they had the greatest number of gaps.
[Your answer and reasoning.]

The agent's take:
- Agent's answer: Who most likely deleted them: DSketch54 (David Sketch)
DSketch54 is a current employee (hired 2017-09-21, no EndDate). The deleted rows look like his own logins, and the person with the most reason to remove someone's login records is that person.
- Do you agree? [yes/no, and why or why not] Yes, I think this is accurate as the most deleted rows is most likely an indicator for deleting the records.

## Part 5 — Holidays

Your baseline/expectation and what the bot found:
The baseline show the average attempts on a weekday before and after a holiday. It found that on days that the company was closed there were no logins because it was a holiday. However, there were more attempts than normal on Independence day even though the office was closed. It computed how many missed attempts there were and located where most of the attempts were.
[What did you expect, and what did the bot compute?]

The agent's take:
- Agent's answer: Independence Day (Monday, July 4) is the one that doesn't match. It had 8,533 attempts against a baseline of 8,218, about 104% of a normal Monday. The other three holidays were around 2% of normal: Memorial Day 164, Labor Day 169 and Thanksgiving 180.

The total hides what happened. Only 75 of those 8,533 attempts succeeded. 8,444 were failed logins to one account, EJeanneau51, all from North Korean addresses starting 175.45.176. Leave those out and July 4 had 89 US attempts (1.1% of baseline), in line with the other holidays. So the holiday itself was quiet; an attack happened to land on it.
- Do you agree? Yes I agree, because it does not match the rest of the data showing an error or problem area they should investigate further. 

## Part 6 — Travel distance

Your threshold and what the bot flagged:
The threshold used states that a person can only login in a different place if they had the time to get their and logins less than 100 miles apart count as the same area. This caused them to flag 46 pairs and none of them were from the same day.

The agent's take:
- Agent's answer: I'd escalate the account, not individual pairs. One question settles almost all 46 pairs: do the shared Illinois addresses belong to the company VPN, and is MPiddlesden66 approved to work remotely from California? If yes, it's explainable, though they should confirm the remote arrangement. If the Illinois addresses are a physical office and badge records put them there on Illinois days, two people are using one account, and that's a finding.
- Do you agree? I agree as it focuses on one account to look at instead of all the individual pairs. It was able to deduct that it was all on the same account so it would make it much easier to examine.

## Part 7 — What we found on our own
I looked at the login times and if they are at the employees local time or if the log does not have a time zone. I found that the time stamps are all local and agree with normal times. It is not worth escalating, just check with IT to confirm time zones are connected to users device to confirm control is accurate.
[What did you look for? What (if anything) did you find? Do you think it's worth escalating? What's one additional check that would help you decide?]
