#!/usr/bin/env python3
"""rollup - Weekly Jira status report.

Queries Jira for tickets transitioned to In Progress, Waiting/Blocked,
In Review, or Done during the current week (previous Saturday through
current Sunday) and prints assignee, title, comments, PR/MR links, and labels.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta
from base64 import b64encode
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import quote


# ---------------------------------------------------------------------------
# Jira API helpers
# ---------------------------------------------------------------------------

def _auth_header(email: str, token: str) -> str:
    creds = b64encode(f"{email}:{token}".encode()).decode()
    return f"Basic {creds}"


def _jira_get(domain: str, path: str, auth: str, params: dict | None = None) -> dict:
    url = f"https://{domain}{path}"
    if params:
        qs = "&".join(f"{k}={quote(str(v))}" for k, v in params.items())
        url = f"{url}?{qs}"
    req = Request(url, headers={"Authorization": auth, "Accept": "application/json"})
    with urlopen(req) as resp:
        return json.loads(resp.read())


def _jira_post(domain: str, path: str, auth: str, body: dict) -> dict:
    url = f"https://{domain}{path}"
    data = json.dumps(body).encode()
    req = Request(
        url,
        data=data,
        headers={
            "Authorization": auth,
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(req) as resp:
            return json.loads(resp.read())
    except HTTPError as e:
        err_body = e.read().decode(errors="replace")
        print(f"Jira API error {e.code}: {err_body}", file=sys.stderr)
        raise


# ---------------------------------------------------------------------------
# Week window
# ---------------------------------------------------------------------------

def week_window(reference: datetime | None = None):
    """Return (prev_saturday, curr_sunday) as date strings YYYY-MM-DD."""
    today = (reference or datetime.now()).date()
    # weekday(): Monday=0 ... Sunday=6 -> Saturday=5
    days_since_saturday = (today.weekday() + 2) % 7  # 0 if today is Saturday
    prev_saturday = today - timedelta(days=days_since_saturday)
    curr_sunday = prev_saturday + timedelta(days=8)  # 9-day span inclusive
    return str(prev_saturday), str(curr_sunday)


# ---------------------------------------------------------------------------
# Data fetching
# ---------------------------------------------------------------------------

STATUSES = ("In Progress", "Waiting", "Blocked", "In Review", "Done")
PR_PATTERN = re.compile(
    r"https?://(?:github\.com|gitlab\.com)/[^\s\"'>]+(?:pull|merge_requests)/\d+"
)


def search_issues(domain: str, auth: str, project: str, start: str, end: str) -> list:
    status_list = ", ".join(f'"{s}"' for s in STATUSES)
    jql = (
        f'project = "{project}" AND status CHANGED TO ({status_list}) '
        f'DURING ("{start}", "{end}")'
    )
    issues = []
    next_page_token = None
    while True:
        body: dict = {
            "jql": jql,
            "maxResults": 100,
            "fields": ["summary", "status", "assignee", "labels", "comment"],
        }
        if next_page_token:
            body["nextPageToken"] = next_page_token
        data = _jira_post(domain, "/rest/api/3/search/jql", auth, body)
        issues.extend(data.get("issues", []))
        next_page_token = data.get("nextPageToken")
        if not next_page_token:
            break
    return issues


def extract_pr_links_from_text(text: str) -> list[str]:
    return PR_PATTERN.findall(text)


def fetch_dev_status_prs(domain: str, auth: str, issue_id: str) -> list[str]:
    """Try the Jira Software dev-status API for PR links."""
    try:
        data = _jira_get(
            domain,
            "/rest/dev-status/latest/issue/detail",
            auth,
            {"issueId": issue_id, "applicationType": "GitHub", "dataType": "pullrequest"},
        )
        links = []
        for detail in data.get("detail", []):
            for pr in detail.get("pullRequests", []):
                url = pr.get("url")
                if url:
                    links.append(url)
        return links
    except HTTPError:
        return []


def build_ticket(issue: dict, domain: str, auth: str, start: str, end: str, project: str) -> dict:
    fields = issue["fields"]
    key = issue["key"]
    issue_id = issue["id"]

    # Assignee
    assignee_obj = fields.get("assignee")
    assignee = assignee_obj["displayName"] if assignee_obj else "Unassigned"

    # Status
    status = fields.get("status", {}).get("name", "Unknown")

    # Labels
    labels = fields.get("labels", [])

    # Comments within the week window
    start_dt = datetime.fromisoformat(start)
    end_dt = datetime.fromisoformat(end).replace(hour=23, minute=59, second=59)
    week_comments = []
    comment_section = fields.get("comment", {})
    for c in comment_section.get("comments", []):
        created = c.get("created", "")[:19]  # trim tz for comparison
        try:
            cdt = datetime.fromisoformat(created)
        except ValueError:
            continue
        if start_dt <= cdt <= end_dt:
            author = (c.get("author") or {}).get("displayName", "Unknown")
            # Jira API v3 uses ADF for body; fall back to rendered or plaintext
            body = c.get("renderedBody") or _adf_to_text(c.get("body", ""))
            week_comments.append({"author": author, "body": body, "created": c.get("created", "")})

    # PR / MR links -- dev-status API first, then scan comments
    pr_links = fetch_dev_status_prs(domain, auth, issue_id)
    for c in comment_section.get("comments", []):
        body_text = c.get("renderedBody") or _adf_to_text(c.get("body", ""))
        pr_links.extend(extract_pr_links_from_text(body_text))
    pr_links = sorted(set(pr_links))

    return {
        "key": key,
        "project": project,
        "summary": fields.get("summary", ""),
        "status": status,
        "assignee": assignee,
        "comments": week_comments,
        "pr_links": pr_links,
        "labels": labels,
    }


def _adf_to_text(body) -> str:
    """Best-effort plain-text extraction from Atlassian Document Format."""
    if isinstance(body, str):
        return body
    if not isinstance(body, dict):
        return str(body)
    parts = []
    for node in body.get("content", []):
        for inline in node.get("content", []):
            if inline.get("type") == "text":
                parts.append(inline.get("text", ""))
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------

STATUS_ORDER = ["In Progress", "In Review", "Waiting", "Blocked", "Done"]


def _print_ticket(t: dict, show_assignee: bool = True, show_status: bool = False):
    print(f"\n  [{t['key']}] {t['summary']}")
    if show_assignee:
        print(f"    Assignee : {t['assignee']}")
    if show_status:
        print(f"    Status   : {t['status']}")
    if t["labels"]:
        print(f"    Labels   : {', '.join(t['labels'])}")
    if t["pr_links"]:
        print(f"    PR/MR    : {', '.join(t['pr_links'])}")
    if t["comments"]:
        print(f"    Comments ({len(t['comments'])}):")
        for c in t["comments"]:
            snippet = c["body"][:120].replace("\n", " ")
            print(f"      - {c['author']} ({c['created'][:10]}): {snippet}")


def _print_by_status(tickets: list[dict], show_assignee: bool = True):
    grouped: dict[str, list[dict]] = {}
    for t in tickets:
        grouped.setdefault(t["status"], []).append(t)
    for status in STATUS_ORDER:
        group = grouped.pop(status, [])
        if not group:
            continue
        print(f"\n{'=' * 60}")
        print(f"  {status.upper()}")
        print(f"{'=' * 60}")
        for t in group:
            _print_ticket(t, show_assignee=show_assignee)
    for status, group in grouped.items():
        print(f"\n{'=' * 60}")
        print(f"  {status.upper()}")
        print(f"{'=' * 60}")
        for t in group:
            _print_ticket(t, show_assignee=show_assignee)


def pretty_print_by_project(tickets: list[dict]):
    if not tickets:
        print("No tickets found for this week.")
        return
    projects = sorted(set(t["project"] for t in tickets))
    for project in projects:
        if len(projects) > 1:
            print(f"\n{'#' * 60}")
            print(f"  PROJECT: {project}")
            print(f"{'#' * 60}")
        _print_by_status([t for t in tickets if t["project"] == project])


def pretty_print_by_person(tickets: list[dict]):
    if not tickets:
        print("No tickets found for this week.")
        return
    grouped: dict[str, list[dict]] = {}
    for t in tickets:
        grouped.setdefault(t["assignee"], []).append(t)
    names = sorted(n for n in grouped if n != "Unassigned")
    if "Unassigned" in grouped:
        names.append("Unassigned")
    for name in names:
        print(f"\n{'=' * 60}")
        print(f"  {name.upper()}")
        print(f"{'=' * 60}")
        for t in grouped[name]:
            _print_ticket(t, show_assignee=False, show_status=True)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="rollup",
        description="Weekly Jira status report",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  rollup                              # Current week, pretty-printed
  rollup --json                       # Current week, JSON output
  rollup --week-of 2026-02-09         # Specific past week
  rollup --last-days 7                # Last 7 days including today
  rollup --from 2026-02-01 --to 2026-02-14  # Explicit date range
  rollup --project PROJ               # Override project key
        """
    )
    p.add_argument("--email", default=os.environ.get("JIRA_EMAIL"),
                   help="Jira email (env: JIRA_EMAIL)")
    p.add_argument("--token", default=os.environ.get("JIRA_API_TOKEN"),
                   help="Jira API token (env: JIRA_API_TOKEN)")
    p.add_argument("--domain", default=os.environ.get("JIRA_DOMAIN"),
                   help="Jira domain (env: JIRA_DOMAIN)")
    p.add_argument("--project", default=None,
                   help="Jira project key(s), comma-separated")
    p.add_argument("--group-by", dest="group_by", choices=("person", "project"),
                   default="person", help="Group output by person (default) or project")
    p.add_argument("--json", action="store_true", dest="as_json",
                   help="Output raw JSON")
    p.add_argument("--week-of", dest="week_of", default=None,
                   help="Reference date YYYY-MM-DD (default: today)")
    p.add_argument("--last-days", dest="last_days", type=int, default=None,
                   help="Report on the last N days including today")
    p.add_argument("--from", dest="date_from", default=None,
                   help="Start date YYYY-MM-DD (use with --to)")
    p.add_argument("--to", dest="date_to", default=None,
                   help="End date YYYY-MM-DD (use with --from)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None):
    args = parse_args(argv)

    missing = []
    if not args.email:
        missing.append("JIRA_EMAIL / --email")
    if not args.token:
        missing.append("JIRA_API_TOKEN / --token")
    if not args.domain:
        missing.append("JIRA_DOMAIN / --domain")
    if not args.project:
        missing.append("PROJECT_KEY / --project")
    if missing:
        print(f"Error: missing required config: {', '.join(missing)}", file=sys.stderr)
        sys.exit(1)

    # Resolve date range
    mode_count = sum(1 for x in [args.week_of, args.last_days, args.date_from or args.date_to] if x)
    if mode_count > 1:
        print("Error: --week-of, --last-days, and --from/--to are mutually exclusive",
              file=sys.stderr)
        sys.exit(1)

    if args.date_from or args.date_to:
        if not (args.date_from and args.date_to):
            print("Error: --from and --to must be used together", file=sys.stderr)
            sys.exit(1)
        start, display_end = args.date_from, args.date_to
        # Jira DURING treats dates as midnight; add a day so the end date is fully included
        end = str(datetime.strptime(args.date_to, "%Y-%m-%d").date() + timedelta(days=1))
    elif args.last_days is not None:
        if args.last_days < 1:
            print("Error: --last-days must be at least 1", file=sys.stderr)
            sys.exit(1)
        today = datetime.now().date()
        start = str(today - timedelta(days=args.last_days - 1))
        display_end = str(today)
        end = str(today + timedelta(days=1))
    else:
        ref = datetime.strptime(args.week_of, "%Y-%m-%d") if args.week_of else None
        start, end = week_window(ref)
        display_end = str(datetime.strptime(end, "%Y-%m-%d").date() - timedelta(days=1))

    projects = [p.strip() for p in args.project.split(",") if p.strip()]
    if not projects:
        print("Error: PROJECT_KEY / --project must not be empty", file=sys.stderr)
        sys.exit(1)

    auth = _auth_header(args.email, args.token)

    tickets = []
    for project in projects:
        print(f"Fetching tickets for {project} ({start} to {display_end})...", file=sys.stderr)
        issues = search_issues(args.domain, auth, project, start, end)
        print(f"  Found {len(issues)} ticket(s).", file=sys.stderr)
        tickets.extend(build_ticket(i, args.domain, auth, start, end, project) for i in issues)

    if args.as_json:
        print(json.dumps(tickets, indent=2))
    elif args.group_by == "project":
        pretty_print_by_project(tickets)
    else:
        pretty_print_by_person(tickets)


if __name__ == "__main__":
    main()
