output "role_arn" {
  value       = aws_iam_role.this.arn
  description = "IAM role ARN to annotate on the Kubernetes ServiceAccount"
}
