# ---------------------------------------------------------------------------
# Import blocks for an existing `rollup` deployment in the coaa account
# (AWS account 376129860391, region us-east-1).
#
# Usage:
#   terraform plan    # shows what will be imported (review for drift)
#   terraform apply   # performs the import into state
#
# After a successful import you may delete this file — the resources stay in
# state. Excluded by design:
#   - terraform_data.build         (local-only; re-runs the packaging step)
#   - data.* (archive_file, iam_policy_document, aws_caller_identity)
#                                  (data sources are read every plan, not stored)
# ---------------------------------------------------------------------------

# --- Secret -----------------------------------------------------------------

import {
  to = aws_ssm_parameter.jira_token
  id = "/rollup/jira_api_token"
}

# --- Lambda IAM -------------------------------------------------------------

import {
  to = aws_iam_role.lambda
  id = "rollup-lambda-role"
}

# Inline role policy id form: "<role-name>:<policy-name>".
import {
  to = aws_iam_role_policy.lambda
  id = "rollup-lambda-role:rollup-policy"
}

# --- Lambda + logs ----------------------------------------------------------

import {
  to = aws_cloudwatch_log_group.lambda
  id = "/aws/lambda/rollup"
}

import {
  to = aws_lambda_function.rollup
  id = "rollup"
}

# --- SNS (email delivery) ---------------------------------------------------

import {
  to = aws_sns_topic.report
  id = "arn:aws:sns:us-east-1:376129860391:rollup-report"
}

# for_each subscriptions: the `to` key must match the recipient address, and
# the id is the full subscription ARN (topic ARN + subscription UUID).
import {
  to = aws_sns_topic_subscription.recipients["marty@insightsoftmax.com"]
  id = "arn:aws:sns:us-east-1:376129860391:rollup-report:b804e431-66e3-4cb4-b2d9-24647e621284"
}

import {
  to = aws_sns_topic_subscription.recipients["tommy@insightsoftmax.com"]
  id = "arn:aws:sns:us-east-1:376129860391:rollup-report:557c0a48-8baa-4747-b3a6-677fecca962a"
}

# --- Scheduler IAM ----------------------------------------------------------

import {
  to = aws_iam_role.scheduler
  id = "rollup-scheduler-role"
}

import {
  to = aws_iam_role_policy.scheduler
  id = "rollup-scheduler-role:rollup-scheduler-policy"
}

# --- Weekly schedule --------------------------------------------------------

# Scheduler id form: "<group-name>/<schedule-name>" (default group).
import {
  to = aws_scheduler_schedule.weekly
  id = "default/rollup-weekly"
}
