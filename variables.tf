variable "aws_profile" {
  description = "AWS CLI named profile used for deployment."
  type        = string
  default     = "coaa"
}

variable "aws_region" {
  description = "AWS region to deploy into."
  type        = string
  default     = "us-east-1"
}

variable "function_name" {
  description = "Name of the Lambda function."
  type        = string
  default     = "rollup"
}

variable "jira_email" {
  description = "Jira account email (JIRA_EMAIL)."
  type        = string
  default     = "marty@insightsoftmax.com"
}

variable "jira_domain" {
  description = "Jira cloud domain (JIRA_DOMAIN)."
  type        = string
  default     = "insightsoftmax.atlassian.net"
}

variable "project_key" {
  description = "Jira project key (PROJECT_KEY)."
  type        = string
  default     = "IN"
}

variable "jira_token_path" {
  description = "Local path to a file containing the Jira API token. Read at apply time and stored in SSM."
  type        = string
  default     = "~/.ssh/jira_token"
}

variable "ssm_parameter_name" {
  description = "SSM Parameter Store name holding the Jira API token (SecureString)."
  type        = string
  default     = "/rollup/jira_api_token"
}

variable "report_recipients" {
  description = "Email addresses that receive the weekly report (subscribed to the SNS topic)."
  type        = list(string)
  default     = ["marty@insightsoftmax.com", "tommy@insightsoftmax.com"]
}

variable "report_last_days" {
  description = "Reporting window (days) used by the scheduled run."
  type        = number
  default     = 7
}

variable "schedule_expression" {
  description = "EventBridge Scheduler cron. Default: every Monday at 00:00."
  type        = string
  default     = "cron(0 0 ? * MON *)"
}

variable "schedule_timezone" {
  description = "IANA timezone for the schedule. America/New_York = Eastern wall-clock (tracks EST/EDT)."
  type        = string
  default     = "America/New_York"
}

variable "schedule_enabled" {
  description = "Whether the weekly schedule is enabled."
  type        = bool
  default     = true
}

variable "bedrock_model_id" {
  description = "Pin a specific Bedrock model id / inference profile. Empty = auto-discover the cheapest available Claude model at runtime."
  type        = string
  default     = ""
}

variable "bedrock_region" {
  description = "Region for Bedrock calls. Empty = use the Lambda's region."
  type        = string
  default     = ""
}

variable "lambda_runtime" {
  description = "Lambda Python runtime."
  type        = string
  default     = "python3.12"
}

variable "lambda_timeout" {
  description = "Lambda timeout in seconds."
  type        = number
  default     = 120
}

variable "lambda_memory" {
  description = "Lambda memory in MB."
  type        = number
  default     = 256
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the function."
  type        = number
  default     = 30
}
