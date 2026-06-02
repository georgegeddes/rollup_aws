output "function_name" {
  description = "Deployed Lambda function name."
  value       = aws_lambda_function.rollup.function_name
}

output "function_arn" {
  description = "Deployed Lambda function ARN."
  value       = aws_lambda_function.rollup.arn
}

output "log_group" {
  description = "CloudWatch Logs group for the function."
  value       = aws_cloudwatch_log_group.lambda.name
}

output "ssm_parameter_name" {
  description = "SSM parameter holding the Jira API token."
  value       = aws_ssm_parameter.jira_token.name
}

output "sns_topic_arn" {
  description = "SNS topic the report is emailed through."
  value       = aws_sns_topic.report.arn
}

output "report_recipients" {
  description = "Subscribed report recipients (must confirm the SNS email once)."
  value       = var.report_recipients
}

output "schedule" {
  description = "Weekly schedule summary."
  value       = "${aws_scheduler_schedule.weekly.schedule_expression} (${aws_scheduler_schedule.weekly.schedule_expression_timezone}) — ${aws_scheduler_schedule.weekly.state}"
}

output "invoke_command" {
  description = "On-demand invocation that prints the report as plain text."
  value       = "./invoke.sh            # current week, plain stdout"
}

output "invoke_command_raw" {
  description = "Raw aws-cli invocation (response is a JSON-encoded string; pipe through invoke.sh for clean text)."
  value = format(
    "aws lambda invoke --profile %s --region %s --function-name %s --cli-binary-format raw-in-base64-out --payload '{}' /dev/stdout",
    var.aws_profile, var.aws_region, aws_lambda_function.rollup.function_name
  )
}
