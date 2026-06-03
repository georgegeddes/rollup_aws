# rollup — Terraform (AWS Lambda)

Deploys the `rollup` weekly Jira report as an on-demand AWS Lambda, using the
`coaa` AWS profile. By default the function runs the report and then summarizes
it per assignee with a Bedrock Claude model chosen at runtime.

## What it creates

- **Lambda function** (`rollup`) packaging `handler.py` + the vendored `rollup`
  package at `./rollup/` (stdlib-only, no pip layer needed).
- **SSM SecureString** (`/rollup/jira_api_token`) holding the Jira API token,
  read from `~/.ssh/jira_token` at apply time. The token is fetched at runtime
  by the handler — it is **not** a plaintext Lambda env var.
- **IAM role/policy** scoped to CloudWatch Logs + reading/decrypting that one
  parameter.
- **CloudWatch log group** with retention.

Non-secret config is set as Lambda env vars: `JIRA_EMAIL`, `JIRA_DOMAIN`,
`PROJECT_KEY`, and `JIRA_TOKEN_SSM_PARAM` (the SSM name).

## Prerequisites

- Terraform >= 1.5, the AWS CLI, and the `coaa` profile configured
  (`aws configure --profile coaa`).
- `~/.ssh/jira_token` containing the Jira API token (already present).

## Deploy

```bash
terraform init
terraform apply
```

> The build step shells out to copy the vendored sources (`handler.py` +
> `rollup/`) into `build/` before zipping. The folder is self-contained — apply
> does not read from `../src`. If the upstream CLI changes, re-sync the vendored
> copy with `cp ../src/rollup/*.py rollup/`.

## Invoke (on-demand)

Use `invoke.sh` — it calls the Lambda and prints the report as plain,
multi-line text on stdout. The single argument is the JSON payload (default
`{}`).

**Reporting window** (pick one; default is the current week):

```bash
./invoke.sh                                          # current week (Sat–Sun)
./invoke.sh '{"last_days": 7}'                       # trailing 7 days
./invoke.sh '{"last_days": 30}'                      # trailing 30 days
./invoke.sh '{"week_of": "2026-02-09"}'              # the week containing that date
./invoke.sh '{"from": "2026-02-01", "to": "2026-02-14"}'  # explicit range
```

**Output mode** (default is the AI per-assignee summary):

```bash
./invoke.sh '{"raw": true}'      # rollup's pretty-printed text, no AI summary
./invoke.sh '{"json": true}'     # raw rollup JSON, no AI summary
./invoke.sh '{"debug": true}'    # {"model": <id used>, "summary": <text>}
./invoke.sh '{"email": true}'    # also send the result via the SNS topic
```

**Combine a window with an output mode** — keys merge:

```bash
./invoke.sh '{"last_days": 30, "raw": true}'             # last 30 days, plain text
./invoke.sh '{"week_of": "2026-02-09", "json": true}'    # that week, raw JSON
./invoke.sh '{"last_days": 7, "email": true}'            # weekly report, emailed now
./invoke.sh '{"from": "2026-02-01", "to": "2026-02-14", "debug": true}'
./invoke.sh '{"last_days": 7, "project": "IN,POH", "env": {"BEDROCK_REGION": "us-west-2"}}'  # multiple projects + env override
```

**Pipe / post-process** the output like any other command:

```bash
./invoke.sh '{"json": true}' | jq '.[].key'              # ticket keys only
./invoke.sh '{"last_days": 7}' > report.txt              # save the summary
```

**Without `invoke.sh`** (raw AWS CLI — note the response is a JSON-encoded
string with escaped `\n`, which is why `invoke.sh` exists to decode it):

```bash
aws lambda invoke \
  --profile coaa --region us-east-1 --function-name rollup \
  --cli-binary-format raw-in-base64-out \
  --payload '{"last_days": 7}' /dev/stdout
```

The payload selects the reporting window and the output mode (all optional):

| Payload                                      | Result                                              |
|----------------------------------------------|-----------------------------------------------------|
| `{}`                                         | current week, **AI summary per assignee**           |
| `{"last_days": 7}`                           | last 7 days, AI summary                             |
| `{"week_of": "2026-02-09"}`                  | that week, AI summary                               |
| `{"from": "2026-02-01", "to": "2026-02-14"}` | explicit range, AI summary                          |
| `{"raw": true}`                              | rollup's pretty-printed text (no summarization)     |
| `{"json": true}`                             | raw rollup JSON (no summarization)                  |
| `{"debug": true}`                            | `{"model": <chosen id>, "summary": ...}`            |

(Window + output flags combine, e.g. `{"last_days": 30, "raw": true}`.)

The handler returns its result as a bare string. Lambda always wraps a return
value as JSON, so a direct `aws lambda invoke` yields a single quoted/escaped
string — `invoke.sh` decodes it back to real newlines (no `jq` needed, just
`python3`). A config/usage error surfaces as a Lambda `FunctionError`. Progress
lines (`Fetching tickets...`) go to CloudWatch Logs (`/aws/lambda/rollup`).

## Weekly schedule + email

An EventBridge **Scheduler** fires **every Monday at 00:00 Eastern**
(`America/New_York`, so it tracks EST/EDT), invoking the Lambda with
`{"last_days": 7, "email": true}`. The function builds the summary and publishes
it to an **SNS topic**, which fans out to the recipients in `report_recipients`
(default: `marty@` and `tommy@insightsoftmax.com`).

> **One-time step:** SNS sends each recipient a confirmation email on first
> apply — they must click the link before they'll receive reports. Terraform
> cannot auto-confirm email subscriptions, so the subscription shows as
> "Pending confirmation" until then.

Relevant variables: `report_recipients` (list), `report_last_days` (7),
`schedule_expression` (`cron(0 0 ? * MON *)`), `schedule_timezone`
(`America/New_York`), `schedule_enabled` (`true`). For fixed-offset EST
year-round, set `schedule_timezone = "EST"`.

Trigger the emailed report manually any time:

```bash
./invoke.sh '{"last_days": 7, "email": true}'
```

## Summarization (Bedrock)

The default output is a stand-up-style rollup grouped by assignee, with 5–10
bullets each describing what they did / are working on, generated by a Bedrock
**Claude** model. The function **chooses the model at runtime**: it lists the
account's inference profiles + on-demand foundation models, keeps only Claude,
ranks them cheapest-tier-first (Haiku → Sonnet → Opus, newest version within a
tier), and tries them in order — skipping any that aren't access-enabled. The
chosen model is cached for the life of a warm container.

- Enable Claude model access in the **Bedrock console** for the deploy region,
  or model invocation will fail with `AccessDenied` for every candidate.
- Pin a model with `-var bedrock_model_id='us.anthropic.claude-haiku-4-5-20251001-v1:0'`
  (skips discovery). Use `-var bedrock_region=...` to call Bedrock in another region.
- `{"debug": true}` reports which model id was actually used.

## Rotating the token

Update `~/.ssh/jira_token`, then `terraform apply` to push the new value into
SSM. (Or update the SSM parameter directly — the Lambda reads it on each cold
start.)

## Notable variables

Override via `-var` or a `*.tfvars` file: `aws_region` (default `us-east-1`),
`function_name`, `jira_token_path`, `ssm_parameter_name`, `lambda_timeout`,
`lambda_memory`, `log_retention_days`.
