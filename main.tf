provider "aws" {
  profile = var.aws_profile
  region  = var.aws_region
}

data "aws_caller_identity" "current" {}

# ---------------------------------------------------------------------------
# Package: handler.py + the vendored rollup package (stdlib-only, no pip deps).
# The rollup sources live in ./rollup (vendored copy) so this folder is
# self-contained — apply no longer reads from ../src. The build step copies
# sources into ./build, then archive_file zips it. `depends_on` defers the
# archive read until apply, after the build runs.
# ---------------------------------------------------------------------------

resource "terraform_data" "build" {
  triggers_replace = [
    filesha256("${path.module}/handler.py"),
    filesha256("${path.module}/rollup/cli.py"),
    filesha256("${path.module}/rollup/__init__.py"),
  ]

  provisioner "local-exec" {
    working_dir = path.module
    command     = <<-EOT
      rm -rf build
      mkdir -p build/rollup
      cp handler.py build/
      cp rollup/*.py build/rollup/
    EOT
  }
}

data "archive_file" "lambda" {
  type        = "zip"
  source_dir  = "${path.module}/build"
  output_path = "${path.module}/dist/rollup_lambda.zip"

  depends_on = [terraform_data.build]
}

# ---------------------------------------------------------------------------
# Secret: Jira API token stored as an SSM SecureString.
# ---------------------------------------------------------------------------

resource "aws_ssm_parameter" "jira_token" {
  name        = var.ssm_parameter_name
  description = "Jira API token used by the rollup Lambda."
  type        = "SecureString"
  value       = trimspace(file(pathexpand(var.jira_token_path)))
}

# ---------------------------------------------------------------------------
# IAM
# ---------------------------------------------------------------------------

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  name               = "${var.function_name}-lambda-role"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

data "aws_iam_policy_document" "lambda" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda.arn}:*"]
  }

  statement {
    sid       = "ReadJiraToken"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.jira_token.arn]
  }

  # SecureString uses the AWS-managed key alias/aws/ssm; scope decrypt to SSM.
  statement {
    sid       = "DecryptViaSsm"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.aws_region}.amazonaws.com"]
    }
  }

  # Discover which models are available so the function can pick one at runtime.
  statement {
    sid = "DiscoverBedrockModels"
    actions = [
      "bedrock:ListFoundationModels",
      "bedrock:ListInferenceProfiles",
      "bedrock:GetFoundationModel",
      "bedrock:GetInferenceProfile",
    ]
    resources = ["*"]
  }

  # Invoke the chosen Claude model (Converse). Inference profiles route to the
  # underlying foundation models across regions, so both ARN shapes are needed.
  statement {
    sid = "InvokeBedrock"
    actions = [
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
      "bedrock:Converse",
      "bedrock:ConverseStream",
    ]
    resources = [
      "arn:aws:bedrock:*::foundation-model/*",
      "arn:aws:bedrock:*:${data.aws_caller_identity.current.account_id}:inference-profile/*",
      "arn:aws:bedrock:*:${data.aws_caller_identity.current.account_id}:application-inference-profile/*",
    ]
  }

  # Publish the report to the SNS topic for email delivery.
  statement {
    sid       = "PublishReport"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.report.arn]
  }
}

resource "aws_iam_role_policy" "lambda" {
  name   = "${var.function_name}-policy"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}

# ---------------------------------------------------------------------------
# Lambda
# ---------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${var.function_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "rollup" {
  function_name    = var.function_name
  role             = aws_iam_role.lambda.arn
  runtime          = var.lambda_runtime
  handler          = "handler.handler"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  timeout          = var.lambda_timeout
  memory_size      = var.lambda_memory

  environment {
    variables = {
      JIRA_EMAIL           = var.jira_email
      JIRA_DOMAIN          = var.jira_domain
      PROJECT_KEY          = var.project_key
      JIRA_TOKEN_SSM_PARAM = aws_ssm_parameter.jira_token.name
      # Empty => function auto-discovers the cheapest available Claude model and
      # uses the Lambda's own region. Set to pin a specific model / region.
      BEDROCK_MODEL_ID = var.bedrock_model_id
      BEDROCK_REGION   = var.bedrock_region
      SNS_TOPIC_ARN    = aws_sns_topic.report.arn
    }
  }

  depends_on = [
    aws_iam_role_policy.lambda,
    aws_cloudwatch_log_group.lambda,
  ]
}
