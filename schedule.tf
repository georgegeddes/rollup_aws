# ---------------------------------------------------------------------------
# Email delivery: SNS topic + one email subscription per recipient.
# Note: each recipient must click the confirmation link AWS emails them once;
# Terraform cannot auto-confirm email subscriptions.
# ---------------------------------------------------------------------------

resource "aws_sns_topic" "report" {
  name = "${var.function_name}-report"
}

resource "aws_sns_topic_subscription" "recipients" {
  for_each  = toset(var.report_recipients)
  topic_arn = aws_sns_topic.report.arn
  protocol  = "email"
  endpoint  = each.value
}

# ---------------------------------------------------------------------------
# Weekly schedule (EventBridge Scheduler — timezone-aware, unlike plain rules).
# Fires every Monday 00:00 Eastern and invokes the Lambda for the last 7 days
# with email delivery on.
# ---------------------------------------------------------------------------

data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${var.function_name}-scheduler-role"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
}

data "aws_iam_policy_document" "scheduler" {
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.rollup.arn]
  }
}

resource "aws_iam_role_policy" "scheduler" {
  name   = "${var.function_name}-scheduler-policy"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler.json
}

resource "aws_scheduler_schedule" "weekly" {
  name        = "${var.function_name}-weekly"
  description = "Weekly rollup: last ${var.report_last_days} days, emailed to recipients."

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = var.schedule_expression
  schedule_expression_timezone = var.schedule_timezone
  state                        = var.schedule_enabled ? "ENABLED" : "DISABLED"

  target {
    arn      = aws_lambda_function.rollup.arn
    role_arn = aws_iam_role.scheduler.arn
    input = jsonencode({
      last_days = var.report_last_days
      email     = true
    })
  }
}
