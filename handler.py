"""AWS Lambda handler: run the `rollup` Jira report, then summarize it per
assignee with a cheap Bedrock model chosen at runtime.

The Jira API token is fetched at runtime from SSM Parameter Store (SecureString)
named by JIRA_TOKEN_SSM_PARAM, then injected into JIRA_API_TOKEN so the existing
rollup CLI picks it up unchanged.

Invoke payload (all optional) controls the reporting window, mirroring the CLI:

    {"last_days": 7}                                -> --last-days 7
    {"week_of": "2026-02-09"}                       -> --week-of 2026-02-09
    {"from": "2026-02-01", "to": "2026-02-14"}      -> --from ... --to ...
    {"project": "IN"}                               -> --project IN  (default: "IN")
    {"project": "IN,POH"}                           -> queries both projects

Output mode (optional):
    (default)                -> Bedrock summary grouped by person (plain text)
    {"group_by": "project"}  -> Bedrock summary grouped by project, then person
    {"json": true}           -> raw rollup JSON, no summarization
    {"raw": true}            -> rollup's pretty-printed text, no summarization
    {"raw": true, "group_by": "project"}  -> raw text grouped by project
    {"debug": true}  -> {"model": <chosen id>, "summary": <text>}
    {"email": true}  -> also publish the result to the SNS topic (SNS_TOPIC_ARN),
                        which fans out to the subscribed recipients. The weekly
                        EventBridge schedule invokes with {"last_days": 7, "email": true}.

Model selection is done in the function: it lists available Bedrock inference
profiles + on-demand foundation models, keeps only Claude models, ranks them
cheapest-tier-first (Haiku, then Sonnet, then Opus), and tries them in order,
skipping any that are not access-enabled. Override with BEDROCK_MODEL_ID; region
via BEDROCK_REGION.
"""

import io
import json
import os
import re
from contextlib import redirect_stdout

_token_loaded = False
_cached_model = None  # winning model id, reused across warm invocations

# Claude-only preference, cheapest tier first (lower index = more preferred).
# Haiku is the cheapest Claude tier for bulk extraction; Sonnet/Opus are
# fallbacks only if no Haiku model is access-enabled in the account.
_FAMILY_PREFS = ("haiku", "sonnet", "opus")

SYSTEM_PROMPT_BY_PERSON = """\
You are a precise engineering status-report writer. You receive a JSON array of
Jira tickets for one reporting period. Each ticket has: key, summary, status,
assignee, labels, pr_links, and comments (each with author, body, created).

Produce a stand-up-style rollup ORGANIZED BY ASSIGNEE.

Rules:
- Include every distinct assignee present in the data. Put "Unassigned" last.
- For each assignee, output a "## <Assignee name>" header, then 5-10 concise
  bullet points ("- ...") describing what they did or are working on this period.
- Each bullet must start with the ticket key in brackets, e.g. "[IN-1234]",
  followed by the work item and a brief progress note -- one short sentence on
  the current state -- derived from that ticket's COMMENTS (what's been done,
  what's in flight, any blocker or next step). When a ticket has no comments in
  the data, fall back to its status (e.g. "Done", "In Review", "Blocked / Waiting").
  Format: "- [IN-1234] <summary> — <progress note>"
- Ground the progress note in the actual comment text; do not speculate beyond
  the data. Keep each bullet to one or two sentences.
- If a person has little activity, write only as many meaningful bullets as the
  data supports (fewer than 5 is fine) -- never invent or pad work.
- No preamble, no closing remarks. Output plain markdown only.
"""

SYSTEM_PROMPT_BY_PROJECT = """\
You are a precise engineering status-report writer. You receive a JSON array of
Jira tickets for one reporting period. Each ticket has: key, project, summary,
status, assignee, labels, pr_links, and comments (each with author, body, created).

Produce a stand-up-style rollup ORGANIZED BY PROJECT, then by assignee within
each project.

Rules:
- Use a "## <PROJECT KEY>" header for each distinct project present in the data.
- Under each project, use "### <Assignee name>" for each assignee active in that
  project, with 5–10 concise bullet points per assignee.
- Each bullet must start with the ticket key in brackets, e.g. "[IN-1234]",
  followed by the work item and a brief progress note derived from that ticket's
  COMMENTS. When no comments exist, fall back to status.
  Format: "- [IN-1234] <summary> — <progress note>"
- Ground notes in actual comment text; do not speculate beyond the data.
- Put "Unassigned" last within each project section.
- No preamble, no closing remarks. Output plain markdown only.
"""


def _ensure_token() -> None:
    """Populate JIRA_API_TOKEN from SSM on first invocation (cached on warm starts)."""
    global _token_loaded
    if _token_loaded or os.environ.get("JIRA_API_TOKEN"):
        _token_loaded = True
        return
    param_name = os.environ.get("JIRA_TOKEN_SSM_PARAM")
    if not param_name:
        raise RuntimeError("JIRA_TOKEN_SSM_PARAM is not set and JIRA_API_TOKEN is empty")
    import boto3  # provided by the Lambda runtime

    ssm = boto3.client("ssm")
    resp = ssm.get_parameter(Name=param_name, WithDecryption=True)
    os.environ["JIRA_API_TOKEN"] = resp["Parameter"]["Value"]
    _token_loaded = True


def _date_argv(event: dict) -> list[str]:
    """Translate the window options in the event into rollup CLI flags."""
    if event.get("last_days") is not None:
        return ["--last-days", str(event["last_days"])]
    if event.get("week_of"):
        return ["--week-of", str(event["week_of"])]
    if event.get("from") and event.get("to"):
        return ["--from", str(event["from"]), "--to", str(event["to"])]
    return []


def _run_rollup(event: dict, as_json: bool) -> str:
    from rollup.cli import main

    argv = _date_argv(event)
    argv += ["--project", event.get("project", "IN")]
    if as_json:
        argv.append("--json")
    else:
        argv += ["--group-by", event.get("group_by", "person")]
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            main(argv)
    except SystemExit as exc:
        # rollup calls sys.exit(1) on missing config / bad flags.
        if exc.code:
            raise RuntimeError(buf.getvalue() or f"rollup exited with code {exc.code}") from exc
    return buf.getvalue()


def _family_rank(model_id: str):
    mid = model_id.lower()
    for i, fam in enumerate(_FAMILY_PREFS):
        if fam in mid:
            return i
    return None


def _embedded_date(model_id: str) -> int:
    """Pull a YYYYMMDD stamp out of a model id so newer versions sort first."""
    m = re.search(r"(\d{8})", model_id)
    return int(m.group(1)) if m else 0


def _rank_models(region: str) -> list[str]:
    """Discover invokable model ids (inference profiles + on-demand foundation
    models), ranked cheapest-suitable first."""
    import boto3

    bedrock = boto3.client("bedrock", region_name=region)
    # (family_rank, -date, profile_first, id) -> sorted ascending.
    scored = []

    try:
        profiles = bedrock.list_inference_profiles().get("inferenceProfileSummaries", [])
    except Exception:  # pragma: no cover - permissions / region quirks
        profiles = []
    for p in profiles:
        if p.get("status") not in (None, "ACTIVE"):
            continue
        pid = p.get("inferenceProfileId", "")
        rank = _family_rank(pid)
        if rank is not None:
            scored.append((rank, -_embedded_date(pid), 0, pid))

    try:
        fms = bedrock.list_foundation_models(byOutputModality="TEXT").get("modelSummaries", [])
    except Exception:  # pragma: no cover
        fms = []
    for m in fms:
        mid = m.get("modelId", "")
        if "ON_DEMAND" not in (m.get("inferenceTypesSupported") or []):
            continue
        if (m.get("modelLifecycle") or {}).get("status") not in (None, "ACTIVE"):
            continue
        rank = _family_rank(mid)
        if rank is not None:
            scored.append((rank, -_embedded_date(mid), 1, mid))

    scored.sort()
    ordered, seen = [], set()
    for _, _, _, mid in scored:
        if mid not in seen:
            seen.add(mid)
            ordered.append(mid)
    return ordered


def _summarize(tickets_json: str, region: str, group_by: str = "person"):
    """Summarize via Bedrock Converse, trying ranked models until one works."""
    import boto3
    from botocore.exceptions import ClientError

    global _cached_model
    runtime = boto3.client("bedrock-runtime", region_name=region)
    prompt = SYSTEM_PROMPT_BY_PROJECT if group_by == "project" else SYSTEM_PROMPT_BY_PERSON
    system = [{"text": prompt}]
    messages = [{"role": "user", "content": [
        {"text": "Summarize this Jira rollup data (JSON array of tickets):\n\n" + tickets_json}
    ]}]
    cfg = {"maxTokens": 4096, "temperature": 0.2}

    override = os.environ.get("BEDROCK_MODEL_ID")
    if override:
        order = [override]
    else:
        order = ([_cached_model] if _cached_model else []) + _rank_models(region)

    last_err = None
    tried = set()
    for model_id in order:
        if not model_id or model_id in tried:
            continue
        tried.add(model_id)
        try:
            resp = runtime.converse(
                modelId=model_id, system=system, messages=messages, inferenceConfig=cfg
            )
            _cached_model = model_id
            return model_id, resp["output"]["message"]["content"][0]["text"]
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            # Skip models we can't actually use; surface anything else.
            if code in ("AccessDeniedException", "ValidationException", "ResourceNotFoundException"):
                last_err = e
                continue
            raise

    raise RuntimeError(
        f"No usable Bedrock model found (tried {len(tried)}). Last error: {last_err}"
    )


def _subject(event: dict) -> str:
    if event.get("last_days") is not None:
        s = f"rollup: last {event['last_days']} days"
    elif event.get("week_of"):
        s = f"rollup: week of {event['week_of']}"
    elif event.get("from") and event.get("to"):
        s = f"rollup: {event['from']} to {event['to']}"
    else:
        s = "rollup: current week"
    return s[:100]  # SNS Subject: ASCII, no newlines, max 100 chars


def _publish_email(text: str, event: dict) -> None:
    topic = os.environ.get("SNS_TOPIC_ARN")
    if not topic:
        raise RuntimeError("SNS_TOPIC_ARN is not set")
    import boto3

    boto3.client("sns").publish(TopicArn=topic, Subject=_subject(event), Message=text)


def handler(event, context):
    event = event or {}
    # Merge any env overrides from the payload before anything else reads os.environ.
    for k, v in (event.get("env") or {}).items():
        os.environ[k] = str(v)
    _ensure_token()
    region = os.environ.get("BEDROCK_REGION") or os.environ.get("AWS_REGION") or "us-east-1"

    group_by = event.get("group_by", "person")
    model_id = None
    if event.get("raw"):
        text = _run_rollup(event, as_json=False)
    else:
        tickets_json = _run_rollup(event, as_json=True)
        if event.get("json"):
            text = tickets_json
        else:
            try:
                tickets = json.loads(tickets_json)
            except json.JSONDecodeError:
                tickets = None
            if tickets:
                model_id, text = _summarize(tickets_json, region, group_by)
            else:
                text = "No tickets found for this period."

    if event.get("email"):
        _publish_email(text, event)

    if event.get("debug"):
        return {"model": model_id, "summary": text}
    return text
