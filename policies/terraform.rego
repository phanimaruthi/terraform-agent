# policies/terraform.rego
# Organization-specific OPA policies for Terraform.
# These are checked by conftest during validation.
#
# Add your organization's policies here. Examples below.

package main

# Deny resources without required tags
deny[msg] {
    resource := input.resource[type][name]
    required_tags := {"Environment", "Owner", "Project", "ManagedBy"}
    provided_tags := {tag | resource.tags[tag]}
    missing := required_tags - provided_tags
    count(missing) > 0
    msg := sprintf("Resource %s.%s is missing required tags: %v", [type, name, missing])
}

# Deny overly permissive security group rules (0.0.0.0/0 on non-443/80 ports)
deny[msg] {
    sg := input.resource.aws_security_group[name]
    ingress := sg.ingress[_]
    ingress.cidr_blocks[_] == "0.0.0.0/0"
    not ingress.from_port == 443
    not ingress.from_port == 80
    msg := sprintf("Security group %s allows 0.0.0.0/0 on port %d — must be restricted", [name, ingress.from_port])
}

# Deny unencrypted storage
deny[msg] {
    bucket := input.resource.aws_s3_bucket[name]
    not bucket.server_side_encryption_configuration
    msg := sprintf("S3 bucket %s must have server-side encryption enabled", [name])
}

# Deny unencrypted RDS
deny[msg] {
    db := input.resource.aws_db_instance[name]
    not db.storage_encrypted
    msg := sprintf("RDS instance %s must have storage encryption enabled", [name])
}

# Warn on large instance types in non-production
warn[msg] {
    instance := input.resource.aws_instance[name]
    large_types := {"m5.4xlarge", "m5.8xlarge", "m5.12xlarge", "m5.16xlarge", "m5.24xlarge", "c5.9xlarge", "c5.18xlarge", "r5.4xlarge", "r5.8xlarge", "r5.12xlarge"}
    large_types[instance.instance_type]
    msg := sprintf("Instance %s uses large instance type %s — verify this is intentional", [name, instance.instance_type])
}

# Deny public RDS instances
deny[msg] {
    db := input.resource.aws_db_instance[name]
    db.publicly_accessible == true
    msg := sprintf("RDS instance %s must not be publicly accessible", [name])
}

# Deny S3 buckets without versioning
warn[msg] {
    bucket := input.resource.aws_s3_bucket_versioning[name]
    bucket.versioning_configuration.status != "Enabled"
    msg := sprintf("S3 bucket versioning %s should have versioning enabled", [name])
}