"""Login-control audit bot.

Reads data/login_log.csv.gz and data/employee_data.csv, applies rule-based
tests, and writes:

    FACTS.md   - every computed fact, regenerated on each run (never hand-edit)
    output/    - detail CSVs backing each test
    charts/    - PNG charts

Run:  python3 bot.py

Judgment calls (thresholds, cutoff dates) live in the CONFIG block below so
they are easy to see, change, and defend.
"""

COURSE = "425"
NETID = "aknigro"

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# ---------------------------------------------------------------- CONFIG ----
ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "data" / "login_log.csv.gz"
EMP_PATH = ROOT / "data" / "employee_data.csv"
OUT_DIR = ROOT / "output"
CHART_DIR = ROOT / "charts"
FACTS_PATH = ROOT / "FACTS.md"

# "Today" for the inactivity test. None = last date in the log.
AS_OF_DATE = None
# An active (not terminated) account is inactive if its last successful
# login is at least this many days before AS_OF_DATE, or it never logged in.
INACTIVE_DAYS = 30

# Travel test (U.S. logins only). For each user, compare every login attempt
# with that user's previous U.S. attempt. Flag the pair when the two places
# are at least TRAVEL_MIN_MILES apart AND the implied ground speed is above
# TRAVEL_MAX_MPH, i.e. the trip could not have been driven in the time
# available. Shorter hops are ignored because IP geolocation is approximate.
TRAVEL_MIN_MILES = 100
TRAVEL_MAX_MPH = 60
# IP-geolocation fallback point (geographic centre of the U.S., "Kansas").
# A login placed here has an UNKNOWN location, so pairs touching it are not
# tested for distance; they are counted separately.
GEO_PLACEHOLDER = (38.0, -97.0)

# Days the company is CLOSED (per the engagement policy). Only these four are
# tested; other federal holidays (Juneteenth, Columbus Day, Veterans Day) are
# normal business days for this company and stay in the baseline.
CLOSED_HOLIDAYS = {
    "2022-05-30": "Memorial Day",
    "2022-07-04": "Independence Day",
    "2022-09-05": "Labor Day",
    "2022-11-24": "Thanksgiving",
}
# Holiday baseline: mean of the same weekday within this many weeks before
# and after the holiday, excluding any other closed holiday.
HOLIDAY_BASELINE_WEEKS = 4

# Part 7: standard UTC offsets (hours) for the U.S. states in the log, used to
# test whether LoginTime is one company clock or each user's local time.
# Only the differences between states matter, so DST can be ignored.
STATE_UTC_OFFSET = {
    "Connecticut": -5, "District of Columbia": -5, "Florida": -5,
    "Georgia": -5, "Indiana": -5, "Maryland": -5, "Massachusetts": -5,
    "Michigan": -5, "New Jersey": -5, "New York": -5, "North Carolina": -5,
    "Ohio": -5, "Pennsylvania": -5, "Virginia": -5, "Delaware": -5,
    "Illinois": -6, "Iowa": -6, "Kansas": -6, "Minnesota": -6,
    "Missouri": -6, "Texas": -6, "Wisconsin": -6, "Tennessee": -6,
    "Colorado": -7, "Utah": -7, "Arizona": -7,
    "California": -8, "Oregon": -8, "Washington": -8, "Nevada": -8,
}
TZ_MIN_USER_DAYS = 300   # states with fewer first-login samples are skipped
VOLUME_SPIKE_X = 4       # a user-day is a spike at >= 4x the user's median

DAY_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
             "Saturday", "Sunday"]
EARTH_RADIUS_MI = 3958.8


# --------------------------------------------------------------- HELPERS ----
def md_table(df, max_rows=None):
    """Render a DataFrame as a GitHub-markdown table."""
    if max_rows is not None:
        df = df.head(max_rows)
    if df.empty:
        return "_(none)_\n"
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |",
             "|" + "|".join("---" for _ in cols) + "|"]
    for row in df.itertuples(index=False):
        cells = []
        for v in row:
            if isinstance(v, float):
                cells.append(f"{v:,.4f}" if abs(v) < 1 else f"{v:,.1f}")
            elif isinstance(v, (int, np.integer)):
                cells.append(f"{v:,}")
            elif pd.isna(v):
                cells.append("")
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def haversine_mi(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_MI * np.arcsin(np.sqrt(a))


def fmt_date(s):
    return s.dt.strftime("%Y-%m-%d")


# ------------------------------------------------------------------ LOAD ----
def load():
    log = pd.read_csv(LOG_PATH, dtype={"UserName": str, "IPAddress": str})
    log["Timestamp"] = pd.to_datetime(log["Date"] + " " + log["LoginTime"],
                                      format="%Y-%m-%d %H:%M:%S")
    log["Date"] = pd.to_datetime(log["Date"], format="%Y-%m-%d")
    log["Success"] = log["LoginSuccess"].eq("Success")

    emp = pd.read_csv(EMP_PATH, dtype=str)
    for c in ("StartDate", "EndDate"):
        emp[c] = pd.to_datetime(emp[c], format="%m/%d/%Y")
    return log, emp


# ---------------------------------------------------------- DATA QUALITY ----
def data_quality(log, emp, facts):
    lo, hi = log["LogEntry"].min(), log["LogEntry"].max()
    dup_rows = log.drop(columns="LogEntry").duplicated().sum()
    no_start = emp[emp["StartDate"].isna()]
    reversed_dates = emp[emp["EndDate"] < emp["StartDate"]]
    bad = pd.concat([no_start.assign(Issue="Blank StartDate"),
                     reversed_dates.assign(Issue="EndDate before StartDate")])
    bad_out = bad[["UserName", "FirstName", "LastName", "StartDate",
                   "EndDate", "Issue"]].copy()
    for c in ("StartDate", "EndDate"):
        bad_out[c] = fmt_date(bad_out[c])
    bad_out.to_csv(OUT_DIR / "employee_date_exceptions.csv", index=False)

    facts.append("## Part 1 - Data overview and quality\n")
    facts.append(md_table(pd.DataFrame([
        ("Login attempts (rows)", len(log)),
        ("Log period", f"{log['Date'].min():%Y-%m-%d} to "
                       f"{log['Date'].max():%Y-%m-%d}"),
        ("Successful attempts", int(log["Success"].sum())),
        ("Failed attempts", int((~log["Success"]).sum())),
        ("Overall failure rate", f"{(~log['Success']).mean():.2%}"),
        ("Distinct usernames in log", log["UserName"].nunique()),
        ("Distinct countries in log", log["Country"].nunique()),
        ("LogEntry range", f"{lo:,} to {hi:,}"),
        ("Rows identical except LogEntry", int(dup_rows)),
        ("Employees on file", len(emp)),
        ("Employees still employed (blank EndDate)",
         int(emp["EndDate"].isna().sum())),
        ("Employees with date exceptions", len(bad_out)),
    ], columns=["Measure", "Value"])))
    facts.append("\nEmployee date exceptions (also in "
                 "`output/employee_date_exceptions.csv`). These are reported, "
                 "not corrected or dropped:\n\n")
    facts.append(md_table(bad_out))


# ------------------------------------------------------- LOGIN SUMMARY ----
def login_summary(log, emp, facts):
    """Total attempts, failure %, weekday totals + chart, and the average
    attempts per employee per active day."""
    total = len(log)
    fail_pct = round((~log["Success"]).sum() / total * 100, 2)

    weekday = (log["Date"].dt.day_name().value_counts()
               .reindex(DAY_ORDER, fill_value=0)
               .rename_axis("Day").reset_index(name="Attempts"))

    fig, ax = plt.subplots(figsize=(9, 5))
    ax.bar(weekday["Day"], weekday["Attempts"], color="#4C72B0")
    ax.set_title("Total login attempts by day of week")
    ax.set_ylabel("Login attempts")
    ax.yaxis.set_major_formatter(
        matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    fig.tight_layout()
    fig.savefig(CHART_DIR / "weekday_logins.png", dpi=150)
    plt.close(fig)

    # Inner join on UserName: only attempts by usernames on the employee
    # file count. One row per employee per date with at least one attempt.
    emp_logs = log.merge(emp[["UserName"]], on="UserName", how="inner")
    per_emp_day = emp_logs.groupby(["UserName", "Date"]).size()
    avg_per_emp_day = round(per_emp_day.mean(), 2)

    facts.append("\n## Login summary\n\n")
    facts.append(f"- Total login attempts: {total:,}\n")
    facts.append(f"- Failed attempts as a share of all attempts: "
                 f"{fail_pct:.2f}%\n")
    facts.append(f"- Average login attempts per employee per active day: "
                 f"{avg_per_emp_day:.2f} (from {len(per_emp_day):,} "
                 f"employee-days across {per_emp_day.index.get_level_values(0).nunique():,} "
                 f"employees; {total - len(emp_logs):,} attempts by "
                 f"non-employee usernames excluded)\n\n")
    facts.append("Total login attempts by day of week:\n\n")
    facts.append(md_table(weekday))
    facts.append("\n![Total login attempts by day of week]"
                 "(charts/weekday_logins.png)\n")


# ------------------------------------------------------ EMPLOYEE LOGINS ----
def employee_logins(log, emp, facts):
    """Every employee with their successful and failed login counts.

    Left join from the employee file, so employees with no log rows are
    kept. Their counts are a true 0 (no attempts), not missing data.
    """
    counts = (log.groupby("UserName")["Success"]
                 .agg(SuccessfulLogins="sum", FailedLogins=lambda s: (~s).sum()))
    out = emp[["UserName", "FirstName", "LastName"]].merge(
        counts, left_on="UserName", right_index=True, how="left")
    out["EmployeeName"] = out["FirstName"] + " " + out["LastName"]
    for c in ("SuccessfulLogins", "FailedLogins"):
        out[c] = out[c].fillna(0).astype(int)
    out = (out[["UserName", "EmployeeName", "SuccessfulLogins",
                "FailedLogins"]]
           .sort_values(["SuccessfulLogins", "UserName"],
                        ascending=[False, True]))
    out.to_csv(OUT_DIR / "employee_logins.csv", index=False)

    no_logins = int(((out["SuccessfulLogins"] == 0)
                     & (out["FailedLogins"] == 0)).sum())
    facts.append("\n## Employee logins\n\n")
    facts.append(f"- Rows in `output/employee_logins.csv`: {len(out):,} "
                 f"(one per employee on file)\n")
    facts.append(f"- Employees with no login attempts in the log "
                 f"(0 successful, 0 failed): {no_logins:,}\n")


# ------------------------------------------------------ PART 2: WEEKDAYS ----
def day_of_week(log, facts):
    log = log.assign(Day=log["Date"].dt.day_name())
    tbl = (log.groupby("Day")
              .agg(Attempts=("Success", "size"),
                   Successes=("Success", "sum"))
              .reindex(DAY_ORDER))
    tbl["Failures"] = tbl["Attempts"] - tbl["Successes"]
    tbl["FailureRate"] = tbl["Failures"] / tbl["Attempts"]
    # Number of calendar days of each weekday in the period, for an average.
    days = pd.Series(pd.date_range(log["Date"].min(), log["Date"].max())
                     ).dt.day_name().value_counts()
    tbl["DaysInPeriod"] = days.reindex(DAY_ORDER).values
    tbl["AvgAttemptsPerDay"] = tbl["Attempts"] / tbl["DaysInPeriod"]
    tbl = tbl.reset_index()
    tbl.to_csv(OUT_DIR / "logins_by_day_of_week.csv", index=False)

    fig, ax = plt.subplots(figsize=(9, 5))
    ax.bar(tbl["Day"], tbl["Successes"], label="Success", color="#4C72B0")
    ax.bar(tbl["Day"], tbl["Failures"], bottom=tbl["Successes"],
           label="Failure", color="#DD8452")
    ax.set_title("Login attempts by day of week (May-Nov 2022)")
    ax.set_ylabel("Login attempts")
    ax.yaxis.set_major_formatter(
        matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.legend()
    fig.tight_layout()
    fig.savefig(CHART_DIR / "logins_by_day_of_week.png", dpi=150)
    plt.close(fig)

    facts.append("\n## Part 2 - Logins by day of week\n\n")
    facts.append(md_table(tbl))
    facts.append("\nChart: `charts/logins_by_day_of_week.png`\n")


# ------------------------------------- PART 3: FAILURES, ACCOUNT TESTS ------
def failure_rates(log, emp, facts):
    by_user = (log.groupby("UserName")
                  .agg(Attempts=("Success", "size"),
                       Successes=("Success", "sum"))
                  .reset_index())
    by_user["Failures"] = by_user["Attempts"] - by_user["Successes"]
    by_user["FailureRate"] = by_user["Failures"] / by_user["Attempts"]
    by_user["IsEmployee"] = by_user["UserName"].isin(emp["UserName"])
    by_user = by_user.sort_values(["FailureRate", "Attempts"],
                                  ascending=[False, False])
    by_user.to_csv(OUT_DIR / "failure_rate_by_user.csv", index=False)

    facts.append("\n## Part 3 - Failure rates and account tests\n\n")
    facts.append("### Failure rate by username (top 15 of "
                 f"{len(by_user)}; full list in "
                 "`output/failure_rate_by_user.csv`)\n\n")
    facts.append(md_table(by_user, max_rows=15))


def failure_rate_chart(log, emp, facts, top_n=15):
    """Horizontal bar chart of the highest-failure-rate usernames.

    Bars are colored by whether the username is on the employee file, each
    bar is labeled with its rate and attempt count, and a dashed line marks
    the overall failure rate, so outliers at the top stand out.
    """
    rates = (log.groupby("UserName")["Success"]
                .agg(Attempts="size", Failures=lambda s: (~s).sum()))
    rates["FailureRate"] = rates["Failures"] / rates["Attempts"]
    rates = rates.sort_values(["FailureRate", "Attempts"],
                              ascending=[False, False]).head(top_n)
    rates["IsEmployee"] = rates.index.isin(emp["UserName"])
    overall = (~log["Success"]).mean()

    employee_color, non_employee_color = "#257de0", "#f47230"
    text_primary, text_secondary = "#191919", "#666666"

    top = rates.iloc[::-1]  # highest rate drawn at the top
    fig, ax = plt.subplots(figsize=(10, 7))
    colors = np.where(top["IsEmployee"], employee_color, non_employee_color)
    ax.barh(top.index, top["FailureRate"] * 100, color=colors, height=0.7)
    for name, row in top.iterrows():
        ax.text(row["FailureRate"] * 100 + 1, name,
                f"{row['FailureRate']:.1%}  ({int(row['Attempts']):,} attempts)",
                va="center", fontsize=9, color=text_primary)
    ax.axvline(overall * 100, color=text_secondary, ls="--", lw=1.5)
    ax.text(overall * 100 + 0.8, -0.9, f"All users: {overall:.2%}",
            color=text_secondary, fontsize=9, va="center")

    ax.set_xlim(0, 125)
    ax.set_ylim(-1.5, len(top) - 0.4)
    ax.set_xticks(range(0, 101, 20))
    ax.xaxis.set_major_formatter(
        matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    ax.set_xlabel("Failed attempts ÷ total attempts", color=text_secondary)
    ax.set_title(f"Top {top_n} usernames by login failure rate",
                 loc="left", color=text_primary)
    ax.grid(axis="x", color="#e5e5e5", lw=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=text_secondary)
    ax.legend(handles=[
        matplotlib.patches.Patch(color=non_employee_color,
                                 label="Not in employee file"),
        matplotlib.patches.Patch(color=employee_color, label="Employee"),
    ], loc="lower right", frameon=False)
    fig.tight_layout()
    fig.savefig(CHART_DIR / "failure_rate_top_usernames.png", dpi=150)
    plt.close(fig)

    facts.append(f"\n![Top {top_n} usernames by login failure rate]"
                 "(charts/failure_rate_top_usernames.png)\n")


def post_termination(log, emp, facts):
    j = log.merge(emp[["UserName", "FirstName", "LastName", "EndDate"]],
                  on="UserName", how="inner")
    hits = j[j["EndDate"].notna() & (j["Date"] > j["EndDate"])]
    hits[["LogEntry", "UserName", "FirstName", "LastName", "EndDate",
          "Timestamp", "LoginSuccess", "IPAddress", "State", "Country"]
         ].to_csv(OUT_DIR / "post_termination_logins.csv", index=False)

    summ = (hits.groupby(["UserName", "FirstName", "LastName", "EndDate"])
                .agg(Attempts=("Success", "size"),
                     Successes=("Success", "sum"),
                     FirstAfter=("Date", "min"),
                     LastAfter=("Date", "max"))
                .reset_index())
    for c in ("EndDate", "FirstAfter", "LastAfter"):
        summ[c] = fmt_date(summ[c])

    terminated_in_log = emp[emp["EndDate"].notna()
                            & emp["UserName"].isin(log["UserName"])]
    facts.append("\n### Post-termination logins\n\n")
    facts.append("Rule: a login attempt dated strictly after the employee's "
                 "EndDate (logging in on the last day is allowed).\n\n")
    facts.append(f"- Terminated employees who appear in the log at all: "
                 f"{len(terminated_in_log)}\n")
    facts.append(f"- Terminated employees with post-termination attempts: "
                 f"{len(summ)}\n")
    facts.append(f"- Post-termination attempts: {len(hits):,} "
                 f"({int(hits['Success'].sum()):,} successful)\n\n")
    facts.append(md_table(summ))
    facts.append("\nDetail: `output/post_termination_logins.csv`\n")


def inactive_accounts(log, emp, facts):
    as_of = (pd.Timestamp(AS_OF_DATE) if AS_OF_DATE
             else log["Date"].max())
    last = (log.groupby("UserName")
               .agg(LastAttempt=("Date", "max"))
               .join(log[log["Success"]].groupby("UserName")
                     .agg(LastSuccess=("Date", "max"))))
    active = emp[emp["EndDate"].isna()].merge(
        last, left_on="UserName", right_index=True, how="left")
    active["DaysSinceLastSuccess"] = (as_of - active["LastSuccess"]).dt.days
    flagged = active[active["LastSuccess"].isna()
                     | (active["DaysSinceLastSuccess"] >= INACTIVE_DAYS)].copy()
    flagged["Reason"] = np.where(flagged["LastSuccess"].isna(),
                                 np.where(flagged["LastAttempt"].isna(),
                                          "Never appears in log",
                                          "No successful login in log"),
                                 f"No successful login in {INACTIVE_DAYS}+ days")
    flagged = flagged.sort_values("DaysSinceLastSuccess", ascending=False,
                                  na_position="first")
    out = flagged[["UserName", "FirstName", "LastName", "StartDate",
                   "LastAttempt", "LastSuccess", "DaysSinceLastSuccess",
                   "Reason"]].copy()
    for c in ("StartDate", "LastAttempt", "LastSuccess"):
        out[c] = fmt_date(out[c])
    out["DaysSinceLastSuccess"] = out["DaysSinceLastSuccess"].astype("Int64")
    out.to_csv(OUT_DIR / "inactive_accounts.csv", index=False)

    facts.append("\n### Inactive accounts (not terminated)\n\n")
    facts.append(f"Rule: blank EndDate, and no successful login in the "
                 f"{INACTIVE_DAYS} days up to {as_of:%Y-%m-%d} (the "
                 f"{'configured' if AS_OF_DATE else 'last log'} date), or no "
                 f"successful login at all.\n\n")
    facts.append(f"- Active employees: {len(active):,}\n")
    facts.append(f"- Flagged inactive: {len(out):,}\n\n")
    facts.append(md_table(out))
    facts.append("\nDetail: `output/inactive_accounts.csv`\n")


def non_employees(log, emp, facts):
    j = log.merge(emp[["UserName"]].assign(_emp=True), on="UserName",
                  how="left")
    hits = j[j["_emp"].isna()]
    summ = (hits.groupby("UserName")
                .agg(Attempts=("Success", "size"),
                     Successes=("Success", "sum"),
                     FirstSeen=("Timestamp", "min"),
                     LastSeen=("Timestamp", "max"),
                     DistinctIPs=("IPAddress", "nunique"),
                     Countries=("Country",
                                lambda s: ", ".join(s.value_counts().index)))
                .reset_index())
    hits.drop(columns=["_emp", "Success"]).to_csv(
        OUT_DIR / "non_employee_logins.csv", index=False)

    facts.append("\n### Non-employee logins\n\n")
    facts.append("Rule: log usernames with no match in employee_data.csv.\n\n")
    facts.append(f"- Usernames: {len(summ)}\n")
    facts.append(f"- Attempts: {len(hits):,} "
                 f"({int(hits['Success'].sum()):,} successful)\n\n")
    facts.append(md_table(summ))
    facts.append("\nDetail: `output/non_employee_logins.csv`\n")


# --------------------------------------- PART 3 (as specified by handout) ---
def logins_after_termination(log, emp, facts):
    """Every login dated one or more days after the employee's EndDate."""
    j = log.merge(emp[["UserName", "FirstName", "LastName", "EndDate"]],
                  on="UserName", how="inner")
    hits = j[j["EndDate"].notna()
             & ((j["Date"] - j["EndDate"]).dt.days >= 1)].copy()
    hits["EmployeeName"] = hits["FirstName"] + " " + hits["LastName"]
    hits["EndDate"] = fmt_date(hits["EndDate"])
    hits["LoginDate"] = fmt_date(hits["Date"])
    out = (hits[["LogEntry", "EmployeeName", "EndDate", "LoginDate",
                 "LoginSuccess"]]
           .sort_values("LogEntry"))
    out.to_csv(OUT_DIR / "logins_after_termination.csv", index=False)

    summ = (out.groupby(["EmployeeName", "EndDate"])
               .agg(Logins=("LogEntry", "size"),
                    Succeeded=("LoginSuccess", lambda s: (s == "Success").sum()),
                    Failed=("LoginSuccess", lambda s: (s == "Failure").sum()),
                    FirstLoginDate=("LoginDate", "min"),
                    LastLoginDate=("LoginDate", "max"))
               .reset_index().sort_values("Logins", ascending=False))

    facts.append("\n### Logins after termination\n\n")
    facts.append("Rule: the login's Date is one or more days after the "
                 "employee's EndDate.\n\n")
    facts.append(f"- Logins: {len(out):,} "
                 f"({(out['LoginSuccess'] == 'Success').sum():,} succeeded, "
                 f"{(out['LoginSuccess'] == 'Failure').sum():,} failed)\n")
    facts.append(f"- Employees: {out['EmployeeName'].nunique()}\n\n")
    facts.append("By employee:\n\n")
    facts.append(md_table(summ))
    facts.append(f"\n<details>\n<summary>Every login after termination "
                 f"({len(out):,} rows, sorted by LogEntry; also in "
                 f"<code>output/logins_after_termination.csv</code>)"
                 f"</summary>\n\n")
    facts.append(md_table(out))
    facts.append("\n</details>\n")


def inactive_as_of_dec1(log, emp, facts, as_of="2022-12-01", days=30):
    """Not-terminated employees with at least one login whose last login
    is 30+ days before the as-of date."""
    as_of = pd.Timestamp(as_of)
    active = emp.loc[emp["EndDate"].isna(), ["UserName"]]
    last = (log.merge(active, on="UserName", how="inner")
               .groupby("UserName")["Date"].max()
               .rename("LastLoginDate").reset_index())
    last["TimeToLogin"] = (as_of - last["LastLoginDate"]).dt.days
    out = (last[last["TimeToLogin"] >= days]
           .sort_values("TimeToLogin", ascending=False))
    out["LastLoginDate"] = fmt_date(out["LastLoginDate"])
    out.to_csv(OUT_DIR / "inactive_as_of_2022-12-01.csv", index=False)

    facts.append(f"\n### Inactive accounts as of {as_of:%Y-%m-%d}\n\n")
    facts.append(f"Rule: blank EndDate, at least one login attempt in the "
                 f"log, and last login attempt {days} or more days before "
                 f"{as_of:%Y-%m-%d}. TimeToLogin = days from LastLoginDate "
                 f"to {as_of:%Y-%m-%d}.\n\n")
    facts.append(f"- Not-terminated employees with at least one login: "
                 f"{len(last):,}\n")
    facts.append(f"- Inactive {days}+ days: {len(out):,}\n\n")
    facts.append(md_table(out))


def unmatched_username_logins(log, emp, facts):
    """Login attempts whose UserName is not in the employee file."""
    hits = log[~log["UserName"].isin(emp["UserName"])]
    succeeded = int(hits["Success"].sum())
    failed = int((~hits["Success"]).sum())
    by_country = (hits.loc[~hits["Success"], "Country"].value_counts()
                     .rename_axis("Country").reset_index(name="FailedAttempts"))
    by_country["ShareOfFailures"] = (by_country["FailedAttempts"] / failed
                                     ).map(lambda v: f"{v:.2%}")
    by_country.to_csv(OUT_DIR / "unmatched_failures_by_country.csv",
                      index=False)

    facts.append("\n### Login attempts with no matching employee\n\n")
    facts.append(f"- Attempts: {len(hits):,}\n")
    facts.append(f"- Usernames involved: "
                 f"{', '.join(sorted(hits['UserName'].unique()))}\n")
    facts.append(f"- Succeeded: {succeeded:,}\n")
    facts.append(f"- Failed: {failed:,}\n\n")
    facts.append(f"Failures by country ({len(by_country)} countries; also in "
                 "`output/unmatched_failures_by_country.csv`):\n\n")
    facts.append(md_table(by_country))


# ----------------------------------------- PART 4: MISSING LOG ENTRIES ------
def missing_log_entries(log, facts):
    """Every LogEntry number missing between the first and last ID."""
    ids = log["LogEntry"]
    expected = np.arange(ids.min(), ids.max() + 1)
    missing = np.setdiff1d(expected, ids.to_numpy())  # sorted ascending
    pd.DataFrame({"MissingLogEntry": missing}).to_csv(
        OUT_DIR / "missing_log_entries.csv", index=False)

    facts.append("\n## Part 4 - Missing LogEntry numbers\n\n")
    facts.append(f"- LogEntry range: {ids.min():,} to {ids.max():,} "
                 f"({len(expected):,} numbers expected)\n")
    facts.append(f"- Rows present: {len(ids):,} "
                 f"(duplicate LogEntry values: {ids.duplicated().sum():,})\n")
    facts.append(f"- **Missing LogEntry numbers: {len(missing):,}**\n")
    facts.append(f"- First missing: {missing.min():,}; last missing: "
                 f"{missing.max():,}\n")
    facts.append("- Full list, ascending: `output/missing_log_entries.csv`\n")


# ------------------------------------------------- PART 4: MISSING IDs ------
def missing_records(log, emp, facts):
    log = log.sort_values("LogEntry").reset_index(drop=True)
    step = log["LogEntry"].diff()
    gap_idx = step.index[step > 1]
    rows = []
    for i in gap_idx:
        before, after = log.loc[i - 1], log.loc[i]
        rows.append({
            "FirstMissingID": int(before["LogEntry"] + 1),
            "LastMissingID": int(after["LogEntry"] - 1),
            "MissingCount": int(after["LogEntry"] - before["LogEntry"] - 1),
            "BeforeUser": before["UserName"],
            "BeforeTime": before["Timestamp"],
            "AfterUser": after["UserName"],
            "AfterTime": after["Timestamp"],
        })
    gaps = pd.DataFrame(rows)
    gaps.to_csv(OUT_DIR / "missing_logentry_gaps.csv", index=False)
    total_missing = int(gaps["MissingCount"].sum()) if len(gaps) else 0

    facts.append("\n## Part 4 - Missing LogEntry IDs\n\n")
    facts.append(f"- Expected IDs in range: "
                 f"{log['LogEntry'].max() - log['LogEntry'].min() + 1:,}\n")
    facts.append(f"- Rows present: {len(log):,}\n")
    facts.append(f"- Missing IDs: {total_missing:,} in {len(gaps):,} gaps\n")
    if gaps.empty:
        return
    facts.append(f"- Gap sizes: min {gaps['MissingCount'].min()}, "
                 f"max {gaps['MissingCount'].max()}\n")
    facts.append(f"- Gaps span {gaps['BeforeTime'].min():%Y-%m-%d} to "
                 f"{gaps['AfterTime'].max():%Y-%m-%d}\n\n")

    # Who sits next to the gaps? A deleter often deletes their own trail,
    # so the users adjacent to many gaps are the raw material for Part 4.
    adj = pd.concat([gaps["BeforeUser"], gaps["AfterUser"]])
    adj_counts = (adj.value_counts().rename_axis("UserName")
                     .reset_index(name="GapsAdjacentTo"))
    adj_counts["ShareOfGaps"] = adj_counts["GapsAdjacentTo"] / len(gaps)
    adj_counts = adj_counts.merge(
        emp[["UserName", "FirstName", "LastName", "EndDate"]],
        on="UserName", how="left")
    adj_counts["EndDate"] = fmt_date(adj_counts["EndDate"])
    adj_counts.to_csv(OUT_DIR / "users_adjacent_to_gaps.csv", index=False)

    by_day = (gaps.assign(Date=gaps["BeforeTime"].dt.date)
                  .groupby("Date")["MissingCount"].agg(["size", "sum"])
                  .rename(columns={"size": "Gaps", "sum": "MissingIDs"})
                  .sort_values("MissingIDs", ascending=False)
                  .reset_index())
    by_day.to_csv(OUT_DIR / "missing_ids_by_date.csv", index=False)

    facts.append("Users whose logins sit immediately before or after a gap "
                 "(top 10; a user on both sides of a gap counts twice):\n\n")
    facts.append(md_table(adj_counts, max_rows=10))
    facts.append("\nDates with the most missing IDs (top 10):\n\n")
    facts.append(md_table(by_day, max_rows=10))
    facts.append("\nDetail: `output/missing_logentry_gaps.csv`, "
                 "`output/users_adjacent_to_gaps.csv`, "
                 "`output/missing_ids_by_date.csv`\n")


# ---------------------------------------------------- PART 5: HOLIDAYS ------
def holidays(log, facts):
    """Closed holidays vs. the same weekday in the surrounding weeks.

    Expectation: the company is closed, so a holiday should look like a
    weekend day or quieter - far below a normal weekday - with a small amount
    of legitimate remote / on-call activity.
    """
    span = pd.date_range(log["Date"].min(), log["Date"].max())
    daily = (log.groupby("Date")
                .agg(Attempts=("Success", "size"),
                     Successes=("Success", "sum"))
                .reindex(span, fill_value=0))
    daily.index.name = "Date"
    daily["Failures"] = daily["Attempts"] - daily["Successes"]
    daily["Day"] = daily.index.day_name()
    closed = pd.to_datetime(sorted(CLOSED_HOLIDAYS))
    daily["ClosedHoliday"] = daily.index.map(
        lambda d: CLOSED_HOLIDAYS.get(d.strftime("%Y-%m-%d"), ""))
    daily.reset_index().to_csv(OUT_DIR / "logins_by_date.csv", index=False)

    weekend_avg = daily[daily.index.dayofweek >= 5]["Attempts"].mean()
    rows = []
    for h in closed:
        cmp_days = [h + pd.Timedelta(weeks=k)
                    for k in range(-HOLIDAY_BASELINE_WEEKS,
                                   HOLIDAY_BASELINE_WEEKS + 1) if k != 0]
        cmp_days = [d for d in cmp_days if d in daily.index and d not in closed]
        base = daily.loc[cmp_days]
        day = log[log["Date"] == h]
        us = day["Country"].eq("United States")
        top = day["UserName"].value_counts()
        act = daily.loc[h]
        rows.append({
            "Date": h.strftime("%Y-%m-%d"),
            "Holiday": CLOSED_HOLIDAYS[h.strftime("%Y-%m-%d")],
            "Day": h.day_name(),
            "ActualAttempts": int(act["Attempts"]),
            "ActualSuccesses": int(act["Successes"]),
            "ActualFailures": int(act["Failures"]),
            "ActualUsers": int(day["UserName"].nunique()),
            "BaselineAttempts": round(base["Attempts"].mean(), 1),
            "BaselineSuccesses": round(base["Successes"].mean(), 1),
            "BaselineMinAttempts": int(base["Attempts"].min()),
            "BaselineMaxAttempts": int(base["Attempts"].max()),
            "BaselineDaysUsed": len(cmp_days),
            "BaselineDates": " ".join(d.strftime("%Y-%m-%d") for d in cmp_days),
            "PctOfBaseline": round(act["Attempts"] / base["Attempts"].mean()
                                   * 100, 1),
            "WeekendAvgAttempts": round(weekend_avg, 1),
            "NonUSAttempts": int((~us).sum()),
            "NonUSSuccesses": int(day.loc[~us, "Success"].sum()),
            "USAttempts": int(us.sum()),
            "TopUser": top.index[0],
            "TopUserAttempts": int(top.iloc[0]),
        })
    summ = pd.DataFrame(rows)
    summ.to_csv(OUT_DIR / "holiday_summary.csv", index=False)

    # Chart 1: actual vs baseline, one group per holiday. Actual bar is
    # stacked into successes / failures so a failure-heavy day stands out.
    x = np.arange(len(summ))
    w = 0.38
    fig, ax = plt.subplots(figsize=(10, 5.5))
    ax.bar(x - w / 2, summ["BaselineAttempts"], w, color="#8DA0CB",
           label=f"Baseline: same weekday, \u00b1{HOLIDAY_BASELINE_WEEKS} weeks (mean)")
    ax.bar(x + w / 2, summ["ActualSuccesses"], w, color="#4C72B0",
           label="Actual - successful")
    ax.bar(x + w / 2, summ["ActualFailures"], w,
           bottom=summ["ActualSuccesses"], color="#C44E52",
           label="Actual - failed")
    for i, r in summ.iterrows():
        ax.text(i - w / 2, r["BaselineAttempts"], f"{r['BaselineAttempts']:,.0f}",
                ha="center", va="bottom", fontsize=9)
        ax.text(i + w / 2, r["ActualAttempts"], f"{r['ActualAttempts']:,}",
                ha="center", va="bottom", fontsize=9, fontweight="bold")
    ax.axhline(weekend_avg, color="grey", ls="--", lw=1,
               label=f"Average weekend day ({weekend_avg:,.0f})")
    ax.set_xticks(x, [f"{r.Holiday}\n{r.Date} ({r.Day[:3]})"
                      for r in summ.itertuples()])
    ax.set_ylabel("Login attempts")
    ax.set_title("Closed-holiday login attempts vs. same-weekday baseline")
    ax.set_ylim(0, max(summ["BaselineAttempts"].max(),
                       summ["ActualAttempts"].max()) * 1.15)
    ax.legend(loc="upper right", fontsize=8, ncol=2)
    fig.tight_layout()
    fig.savefig(CHART_DIR / "holiday_vs_baseline.png", dpi=150)
    plt.close(fig)

    # Chart 2: full daily series with the closed holidays marked.
    fig, ax = plt.subplots(figsize=(11, 4.5))
    ax.plot(daily.index, daily["Attempts"], color="#4C72B0", lw=1)
    ax.scatter(closed, daily.loc[closed, "Attempts"], color="#C44E52",
               zorder=3, label="Closed holiday")
    ax.set_title("Login attempts per day, closed holidays marked")
    ax.set_ylabel("Login attempts")
    ax.legend()
    fig.tight_layout()
    fig.savefig(CHART_DIR / "logins_by_date.png", dpi=150)
    plt.close(fig)

    facts.append("\n## Part 5 - Holidays\n\n")
    facts.append("Closed holidays tested: "
                 + ", ".join(f"{v} ({k})" for k, v in CLOSED_HOLIDAYS.items())
                 + ".\n\n")
    facts.append(f"Baseline: mean attempts on the same weekday in the "
                 f"{HOLIDAY_BASELINE_WEEKS} weeks before and after each "
                 f"holiday (other closed holidays excluded; fewer days where "
                 f"the log period ends). Expectation: far below the baseline, "
                 f"at or below an average weekend day "
                 f"({weekend_avg:,.1f} attempts).\n\n")
    show = summ[["Date", "Holiday", "Day", "ActualAttempts", "ActualSuccesses",
                 "ActualFailures", "BaselineAttempts", "BaselineDaysUsed",
                 "PctOfBaseline", "NonUSAttempts", "TopUser",
                 "TopUserAttempts"]]
    facts.append(md_table(show))
    for r in summ.itertuples():
        if r.NonUSAttempts:
            facts.append(
                f"\n- {r.Holiday}: {r.NonUSAttempts:,} of {r.ActualAttempts:,} "
                f"attempts came from outside the US "
                f"({r.NonUSSuccesses:,} succeeded). Top username "
                f"{r.TopUser} had {r.TopUserAttempts:,} attempts. "
                f"US-only attempts: {r.USAttempts:,} "
                f"({r.USAttempts / r.BaselineAttempts:.1%} of baseline).\n")
    facts.append("\nCharts: `charts/holiday_vs_baseline.png`, "
                 "`charts/logins_by_date.png`. Detail: "
                 "`output/holiday_summary.csv`, `output/logins_by_date.csv`\n")


# ----------------------------------------------------- PART 6: TRAVEL -------
def travel(log, emp, facts):
    """Distance vs. elapsed time between each user's consecutive U.S. logins.

    Expectation: someone can only log in from a new place if they had time to
    get there. Locations within TRAVEL_MIN_MILES are treated as the same area
    (geolocation noise, commuting). Beyond that, a trip faster than
    TRAVEL_MAX_MPH door to door cannot be driven and needs a flight, so the
    pair is flagged for follow-up.
    """
    us = (log[log["Country"].eq("United States")]
          .sort_values(["UserName", "Timestamp", "LogEntry"])
          [["LogEntry", "UserName", "Date", "Timestamp", "LoginSuccess",
            "IPAddress", "State", "Latitude", "Longitude"]]
          .reset_index(drop=True))
    us["Placeholder"] = (us["Latitude"].eq(GEO_PLACEHOLDER[0])
                         & us["Longitude"].eq(GEO_PLACEHOLDER[1]))
    prev = us.groupby("UserName").shift(1)
    pairs = us.join(prev.add_prefix("Prev"))
    pairs = pairs[pairs["PrevTimestamp"].notna()].copy()
    pairs["PrevPlaceholder"] = pairs["PrevPlaceholder"].astype(bool)
    pairs["Miles"] = haversine_mi(pairs["PrevLatitude"], pairs["PrevLongitude"],
                                  pairs["Latitude"], pairs["Longitude"])
    pairs["HoursElapsed"] = ((pairs["Timestamp"] - pairs["PrevTimestamp"])
                             .dt.total_seconds() / 3600)
    # Same-second pairs: speed is infinite if the places differ, else null.
    pairs["ImpliedMPH"] = pairs["Miles"] / pairs["HoursElapsed"].where(
        pairs["HoursElapsed"] > 0)
    pairs.loc[(pairs["HoursElapsed"] == 0) & (pairs["Miles"] > 0),
              "ImpliedMPH"] = np.inf
    pairs["SameDay"] = pairs["Date"].eq(pairs["PrevDate"])
    unknown = pairs["Placeholder"] | pairs["PrevPlaceholder"]
    tested = pairs[~unknown]
    flagged = tested[(tested["Miles"] >= TRAVEL_MIN_MILES)
                     & (tested["ImpliedMPH"] > TRAVEL_MAX_MPH)].copy()

    long_hops = (tested[tested["Miles"] >= TRAVEL_MIN_MILES]
                 .groupby("UserName").size())
    flagged["UserFlaggedPairs"] = flagged["UserName"].map(
        flagged.groupby("UserName").size())
    flagged["UserLongHops"] = flagged["UserName"].map(long_hops)
    flagged["MinDriveHours"] = flagged["Miles"] / TRAVEL_MAX_MPH
    flagged["FlagReason"] = flagged.apply(
        lambda r: (f"{r.Miles:,.0f} mi in {r.HoursElapsed:.1f} h = "
                   f"{r.ImpliedMPH:,.0f} mph (> {TRAVEL_MAX_MPH} mph, "
                   f"needs >= {r.MinDriveHours:.1f} h by road)"), axis=1)
    flagged = flagged.merge(emp[["UserName", "FirstName", "LastName"]],
                            on="UserName", how="left")
    flagged = flagged.sort_values(["UserName", "Timestamp", "LogEntry"])
    out = pd.DataFrame({
        "UserName": flagged["UserName"],
        "FirstName": flagged["FirstName"],
        "LastName": flagged["LastName"],
        "PrevLogEntry": flagged["PrevLogEntry"].astype(int),
        "PrevDate": fmt_date(flagged["PrevTimestamp"]),
        "PrevTime": flagged["PrevTimestamp"].dt.strftime("%H:%M:%S"),
        "PrevResult": flagged["PrevLoginSuccess"],
        "PrevIPAddress": flagged["PrevIPAddress"],
        "PrevState": flagged["PrevState"],
        "PrevLatitude": flagged["PrevLatitude"],
        "PrevLongitude": flagged["PrevLongitude"],
        "LogEntry": flagged["LogEntry"],
        "Date": fmt_date(flagged["Timestamp"]),
        "Time": flagged["Timestamp"].dt.strftime("%H:%M:%S"),
        "Result": flagged["LoginSuccess"],
        "IPAddress": flagged["IPAddress"],
        "State": flagged["State"],
        "Latitude": flagged["Latitude"],
        "Longitude": flagged["Longitude"],
        "Miles": flagged["Miles"].round(1),
        "HoursElapsed": flagged["HoursElapsed"].round(2),
        "ImpliedMPH": flagged["ImpliedMPH"].round(1),
        "MinDriveHours": flagged["MinDriveHours"].round(1),
        "SameDay": flagged["SameDay"],
        "UserFlaggedPairs": flagged["UserFlaggedPairs"],
        "UserLongHops": flagged["UserLongHops"],
        "FlagReason": flagged["FlagReason"],
    })
    out.to_csv(OUT_DIR / "distance_flags.csv", index=False)
    for old in ("impossible_travel.csv",):
        (OUT_DIR / old).unlink(missing_ok=True)

    # Chart: every U.S. pair that changed location, log-log, so constant
    # speeds are straight diagonals. Ordinary pairs (grey) sit below the
    # speed line; flagged pairs (red) sit above it and right of the floor.
    moved = tested[tested["Miles"] > 0]
    fig, ax = plt.subplots(figsize=(10, 6.5))
    ax.scatter(moved["HoursElapsed"].clip(lower=1 / 60), moved["Miles"],
               s=4, color="#B0B0B0", alpha=0.35, lw=0,
               label=f"Not flagged ({len(moved):,} pairs that changed place)")
    if not flagged.empty:
        ax.scatter(flagged["HoursElapsed"], flagged["Miles"], s=28,
                   color="#C44E52", edgecolor="black", lw=0.4, zorder=3,
                   label=f"Flagged ({len(flagged):,} pairs)")
    xs = np.logspace(np.log10(1 / 60), np.log10(
        max(moved["HoursElapsed"].max(), 24) * 1.2), 200)
    ax.plot(xs, xs * TRAVEL_MAX_MPH, color="#C44E52", ls="--", lw=1.2,
            label=f"{TRAVEL_MAX_MPH} mph (faster = cannot be driven)")
    ax.plot(xs, xs * 500, color="black", ls=":", lw=1,
            label="500 mph (faster = not even by plane)")
    ax.axhline(TRAVEL_MIN_MILES, color="#4C72B0", ls="--", lw=1,
               label=f"{TRAVEL_MIN_MILES} mi floor (below = same area)")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_ylim(0.05, 5000)
    ax.set_xlabel("Hours since the user's previous U.S. login (log scale)")
    ax.set_ylabel("Miles from the previous login (log scale)")
    ax.set_title("Distance vs. time between consecutive U.S. logins")
    ax.legend(loc="lower right", fontsize=8, markerscale=2.5)
    fig.tight_layout()
    fig.savefig(CHART_DIR / "distance_vs_time.png", dpi=150)
    plt.close(fig)

    by_user = (out.groupby(["UserName", "FirstName", "LastName"],
                           dropna=False)
                  .agg(FlaggedPairs=("Miles", "size"),
                       LongHops=("UserLongHops", "first"),
                       States=("State", lambda c: " / ".join(sorted(set(c)))),
                       MedianMiles=("Miles", "median"),
                       MinHours=("HoursElapsed", "min"),
                       MaxMPH=("ImpliedMPH", "max"))
                  .reset_index())
    long_users = (tested[tested["Miles"] >= TRAVEL_MIN_MILES]
                  .groupby("UserName")
                  .agg(LongHops=("Miles", "size"),
                       MedianMiles=("Miles", "median"),
                       MinHours=("HoursElapsed", "min"),
                       MaxMPH=("ImpliedMPH", "max"),
                       SameDayHops=("SameDay", "sum"))
                  .round(1).sort_values("LongHops", ascending=False)
                  .reset_index())
    ph = pairs[unknown]

    facts.append("\n## Part 6 - Travel distance (U.S. logins only)\n\n")
    facts.append(
        f"Method: keep only U.S. login attempts (success or failure), sort "
        f"each user's attempts by time, and compare each with the user's "
        f"previous U.S. attempt. Distance = great-circle (haversine) miles "
        f"between the two lat/long points.\n\n"
        f"Rule: flag a pair if it is at least {TRAVEL_MIN_MILES} miles apart "
        f"AND the implied speed (miles / hours elapsed) is above "
        f"{TRAVEL_MAX_MPH} mph, i.e. the person could not have driven there "
        f"in the time available.\n\n"
        f"Excluded: pairs where either login sits at "
        f"{GEO_PLACEHOLDER}, the IP-geolocation fallback point for "
        f"'somewhere in the U.S.' (location unknown, not Kansas).\n\n")
    facts.append(f"- U.S. login attempts: {len(us):,}\n")
    facts.append(f"- Consecutive U.S. pairs: {len(pairs):,}\n")
    facts.append(f"- Pairs excluded (unknown location): {len(ph):,} "
                 f"({ph['UserName'].nunique()} users; "
                 f"{int(us['Placeholder'].sum()):,} attempts at the "
                 f"fallback point)\n")
    facts.append(f"- Pairs tested: {len(tested):,}\n")
    facts.append(f"- Pairs that changed location at all: {len(moved):,}; "
                 f"of those on the same calendar day: "
                 f"{int(moved['SameDay'].sum()):,}\n")
    facts.append(f"- Pairs {TRAVEL_MIN_MILES}+ miles apart: "
                 f"{int(long_hops.sum()):,} ({len(long_hops)} users); "
                 f"fastest implied speed "
                 f"{tested.loc[tested['Miles'] >= TRAVEL_MIN_MILES, 'ImpliedMPH'].max():,.1f} mph\n")
    facts.append(f"- **Pairs flagged: {len(out):,}**\n")
    facts.append(f"- **Flagged pairs on the same day: "
                 f"{int(out['SameDay'].sum()):,}**\n")
    facts.append(f"- Users with a flagged pair: {by_user.shape[0]:,}\n\n")
    facts.append("Flagged pairs by user:\n\n")
    facts.append(md_table(by_user.round(1)))
    facts.append(f"\nAll users with {TRAVEL_MIN_MILES}+ mile hops "
                 f"(flagged or not):\n\n")
    facts.append(md_table(long_users))
    facts.append("\nFastest flagged pairs (top 10):\n\n")
    facts.append(md_table(out.sort_values("ImpliedMPH", ascending=False)
                          [["UserName", "PrevDate", "PrevTime", "PrevState",
                            "Date", "Time", "State", "Result", "Miles",
                            "HoursElapsed", "ImpliedMPH"]], max_rows=10))
    facts.append("\nChart: `charts/distance_vs_time.png`. "
                 "Detail: `output/distance_flags.csv`\n")


# ------------------------------------------------- PART 7: OWN CHECKS -------
def own_checks(log, emp, facts):
    """Part 7: timing of logins, plus checks that came back normal.

    Main question: is LoginTime one company clock, or each user's local
    time? If it were one clock, a New Jersey (UTC-5) worker who starts at
    8:00 local would show up an hour EARLIER than an Illinois (UTC-6)
    worker, and a California (UTC-8) worker two hours LATER. If every
    state's workday starts at the same clock hour, the timestamps are local
    and the log carries no time zone.
    """
    us = log[log["Country"].eq("United States")].copy()
    us["Hour"] = us["Timestamp"].dt.hour
    first = (us.groupby(["UserName", "Date", "State"])["Hour"].min()
               .reset_index(name="FirstHour"))
    ref = STATE_UTC_OFFSET["Illinois"]
    by_state = (first.groupby("State")["FirstHour"]
                     .agg(UserDays="size", MedianFirstHour="median",
                          MeanFirstHour="mean")
                     .reset_index())
    by_state = by_state[by_state["UserDays"] >= TZ_MIN_USER_DAYS].copy()
    by_state["UTCOffset"] = by_state["State"].map(STATE_UTC_OFFSET)
    by_state = by_state[by_state["UTCOffset"].notna()]
    # Expected median if the clock were Central: local 8:00 shifted to CT.
    il_med = by_state.loc[by_state["State"].eq("Illinois"),
                          "MedianFirstHour"].iloc[0]
    by_state["ExpectedIfCentralClock"] = (il_med + ref
                                          - by_state["UTCOffset"])
    by_state["MeanFirstHour"] = by_state["MeanFirstHour"].round(2)
    by_state = by_state.sort_values(["UTCOffset", "UserDays"],
                                    ascending=[False, False])
    by_state.to_csv(OUT_DIR / "first_login_hour_by_state.csv", index=False)
    tz_states = by_state["UTCOffset"].nunique()
    same_hour = by_state["MedianFirstHour"].between(il_med - 1, il_med + 1)

    # Overnight activity.
    log_h = log["Timestamp"].dt.hour
    pre5 = log[log_h < 5]
    pre5_tab = (pre5.groupby(["Country", "UserName", "LoginSuccess"])
                    .size().reset_index(name="Attempts"))
    us_pre5 = int((us["Hour"] < 5).sum())

    # Re-check Part 6 under the local-time reading: shift each flagged
    # pair's elapsed time by the time-zone difference between its ends.
    flags = pd.read_csv(OUT_DIR / "distance_flags.csv")
    if not flags.empty:
        off_prev = flags["PrevState"].map(STATE_UTC_OFFSET)
        off_cur = flags["State"].map(STATE_UTC_OFFSET)
        flags["HoursIfLocal"] = flags["HoursElapsed"] + (off_prev - off_cur)
        flags["MPHIfLocal"] = flags["Miles"] / flags["HoursIfLocal"]
        still = int((flags["MPHIfLocal"] > TRAVEL_MAX_MPH).sum())

    # Checks that came back normal ----------------------------------------
    s = us.sort_values(["UserName", "Timestamp", "LogEntry"])
    nxt_ok = s.groupby("UserName")["Success"].shift(-1)
    gap = (s.groupby("UserName")["Timestamp"].shift(-1)
           - s["Timestamp"]).dt.total_seconds()
    f2s = gap[(~s["Success"]) & (nxt_ok == True)]
    succ_ips = us[us["Success"]].groupby("UserName")["IPAddress"].agg(set)
    fails = us[~us["Success"]]
    unknown_ip_fails = sum(ip not in succ_ips.get(u, set()) for u, ip in
                           zip(fails["UserName"], fails["IPAddress"]))
    dd = (us.groupby(["UserName", "Date"])
            .agg(n=("Success", "size"), fails=("Success",
                                               lambda x: (~x).sum()),
                 ips=("IPAddress", "nunique"))
            .reset_index())
    dd["ratio"] = dd["n"] / dd.groupby("UserName")["n"].transform("median")
    spk = dd[dd["ratio"] >= VOLUME_SPIKE_X]
    norm = dd[dd["ratio"] < VOLUME_SPIKE_X]
    m = log.merge(emp[["UserName", "StartDate"]], on="UserName", how="inner")
    pre_hire = int((m["Date"] < m["StartDate"]).sum())

    # Chart: first-login hour by state, observed vs. what one Central
    # clock would show. Overlapping observed points = local timestamps.
    fig, ax = plt.subplots(figsize=(10, 5.5))
    y = np.arange(len(by_state))
    ax.scatter(by_state["ExpectedIfCentralClock"], y, marker="o",
               facecolors="none", edgecolors="#C44E52", s=90, lw=1.5,
               label="Expected if LoginTime were one Central-time clock",
               zorder=3)
    ax.scatter(by_state["MedianFirstHour"], y, color="#4C72B0", s=60,
               label="Observed median first login of the day", zorder=4)
    for yi, (o, e) in enumerate(zip(by_state["MedianFirstHour"],
                                    by_state["ExpectedIfCentralClock"])):
        if o != e:
            ax.annotate("", xy=(e, yi), xytext=(o, yi),
                        arrowprops=dict(arrowstyle="->", color="#C44E52",
                                        lw=0.8, alpha=0.6))
    ax.set_yticks(y, [f"{r.State} (UTC{int(r.UTCOffset):+d}, "
                      f"{r.UserDays:,} user-days)"
                      for r in by_state.itertuples()])
    ax.set_xticks(range(4, 13), [f"{h:02d}:00" for h in range(4, 13)])
    ax.set_xlim(4.5, 11.5)
    ax.invert_yaxis()
    ax.grid(axis="x", alpha=0.3)
    ax.set_xlabel("Hour of first login attempt each user-day (log clock)")
    ax.set_title("First login of the day by state: every time zone starts "
                 "at ~08:00,\nso LoginTime looks like local time, not one "
                 "company clock", fontsize=11)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=2,
              fontsize=8, frameon=False)
    fig.tight_layout()
    fig.savefig(CHART_DIR / "first_login_hour_by_state.png", dpi=150)
    plt.close(fig)

    facts.append("\n## Part 7 - Own checks: timing and the log's clock\n\n")
    facts.append(
        f"Test: for each U.S. user-day, take the hour of the first login "
        f"attempt and compare the median across states in {tz_states} "
        f"time zones (states with {TZ_MIN_USER_DAYS}+ user-days). If "
        f"LoginTime were one clock, the medians would differ by the "
        f"time-zone gap.\n\n")
    facts.append(md_table(by_state))
    facts.append(
        f"\n- States whose median first login is within 1 hour of "
        f"Illinois ({il_med:.0f}:00): {int(same_hour.sum())} of "
        f"{len(by_state)}\n")
    facts.append(f"- U.S. attempts between 00:00 and 04:59: {us_pre5:,}\n")
    facts.append(f"- All attempts between 00:00 and 04:59: {len(pre5):,}\n\n")
    if len(pre5):
        facts.append(md_table(pre5_tab))
    if not flags.empty:
        facts.append(
            f"\n- Part 6 re-checked with local-time offsets: "
            f"{still:,} of {len(flags):,} flagged pairs still exceed "
            f"{TRAVEL_MAX_MPH} mph; shortest elapsed time becomes "
            f"{flags['HoursIfLocal'].min():.1f} h (was "
            f"{flags['HoursElapsed'].min():.1f} h); top speed "
            f"{flags['MPHIfLocal'].max():,.1f} mph\n")
    facts.append("\nChecks that came back normal:\n\n")
    facts.append(
        f"- Failure then success: {len(f2s):,} U.S. failures are followed "
        f"by a success for the same user; median gap "
        f"{f2s.median():.0f} s, {(f2s <= 60).mean():.1%} within 60 s "
        f"(retyped password).\n")
    facts.append(
        f"- U.S. failures from an IP the user never succeeds from: "
        f"{unknown_ip_fails:,} of {len(fails):,}\n")
    facts.append(
        f"- Volume spikes (user-day >= {VOLUME_SPIKE_X}x the user's median): "
        f"{len(spk):,} user-days, {spk['UserName'].nunique()} users, "
        f"{spk['Date'].nunique()} distinct dates; failure rate "
        f"{spk['fails'].sum() / spk['n'].sum():.1%} vs "
        f"{norm['fails'].sum() / norm['n'].sum():.1%} on other days; "
        f"{(spk['ips'] == 1).mean():.1%} of spike days use a single IP\n")
    facts.append(f"- Logins before the employee's StartDate: {pre_hire:,}\n")
    facts.append("\nChart: `charts/first_login_hour_by_state.png`. Detail: "
                 "`output/first_login_hour_by_state.csv`\n")


# ------------------------------------------------------------------ MAIN ----
def main():
    OUT_DIR.mkdir(exist_ok=True)
    CHART_DIR.mkdir(exist_ok=True)
    log, emp = load()

    facts = ["# FACTS\n\n",
             "_Generated by `bot.py`. Do not edit by hand; rerun "
             "`python3 bot.py` to regenerate._\n\n"]
    data_quality(log, emp, facts)
    login_summary(log, emp, facts)
    employee_logins(log, emp, facts)
    day_of_week(log, facts)
    failure_rates(log, emp, facts)
    failure_rate_chart(log, emp, facts)
    post_termination(log, emp, facts)
    inactive_accounts(log, emp, facts)
    non_employees(log, emp, facts)
    logins_after_termination(log, emp, facts)
    inactive_as_of_dec1(log, emp, facts)
    unmatched_username_logins(log, emp, facts)
    missing_log_entries(log, facts)
    missing_records(log, emp, facts)
    holidays(log, facts)
    travel(log, emp, facts)
    own_checks(log, emp, facts)

    FACTS_PATH.write_text("".join(facts))
    print(f"Wrote {FACTS_PATH.name}, {OUT_DIR.name}/, {CHART_DIR.name}/")


if __name__ == "__main__":
    main()
