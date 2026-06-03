# Remote state in S3 with native state locking (use_lockfile, Terraform >= 1.10).
# The lock is an S3 object alongside the state, so no DynamoDB table is needed.
# Backend blocks can't use variables — values are literal on purpose.
terraform {
  backend "s3" {
    bucket       = "rollup-tfstate-376129860391"
    key          = "rollup/terraform.tfstate"
    region       = "us-east-1"
    profile      = "coaa"
    encrypt      = true
    use_lockfile = true
  }
}
