"""InfraSpec — Pydantic-validated intermediate representation for infrastructure.

This module defines the structured specification that sits between Vision
extraction and HCL code generation.  Every field is validated at parse time
so that malformed CIDRs, invalid ports, and missing required values are
caught **before** any Terraform code is emitted.

Typical usage::

    from utils.infra_spec import InfraSpec, NetworkSpec, SubnetSpec

    spec = InfraSpec(
        provider="aws",
        region="us-east-1",
        networks=[
            NetworkSpec(
                name="main-vpc",
                cidr_block="10.0.0.0/16",
                subnets=[
                    SubnetSpec(name="public-1", cidr_block="10.0.1.0/24", is_public=True),
                ],
            )
        ],
    )
    print(spec.summary())
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def validate_cidr(cidr: str) -> str:
    """Validate a CIDR block string.

    Checks both the overall ``x.x.x.x/xx`` format and the numeric ranges of
    each octet (0-255) and the prefix length (0-32).

    Args:
        cidr: The CIDR block string to validate.

    Returns:
        The validated CIDR string (unchanged).

    Raises:
        ValueError: If *cidr* does not match the expected format or contains
            out-of-range values.
    """
    pattern = r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}/\d{1,2}$"
    if not re.match(pattern, cidr):
        raise ValueError(
            f"Invalid CIDR block: '{cidr}'. Expected format: x.x.x.x/xx"
        )

    ip_part, prefix_part = cidr.split("/")
    octets = ip_part.split(".")
    for octet in octets:
        if not (0 <= int(octet) <= 255):
            raise ValueError(
                f"Invalid CIDR block: '{cidr}'. Octet {octet} out of range 0-255"
            )

    prefix = int(prefix_part)
    if not (0 <= prefix <= 32):
        raise ValueError(
            f"Invalid CIDR block: '{cidr}'. Prefix /{prefix} out of range 0-32"
        )

    return cidr


# ---------------------------------------------------------------------------
# Resource spec models
# ---------------------------------------------------------------------------

class SubnetSpec(BaseModel):
    """Specification for a single subnet inside a VPC / VNet."""

    name: str
    cidr_block: str
    availability_zone: str = ""
    is_public: bool = False
    tags: dict[str, str] = {}

    @field_validator("cidr_block")
    @classmethod
    def _validate_cidr(cls, value: str) -> str:
        return validate_cidr(value)


class NetworkSpec(BaseModel):
    """Specification for a virtual network (VPC / VNet / VPC Network)."""

    name: str
    cidr_block: str
    region: str = ""
    availability_zones: list[str] = []
    subnets: list[SubnetSpec] = []
    enable_dns: bool = True
    tags: dict[str, str] = {}

    @field_validator("cidr_block")
    @classmethod
    def _validate_cidr(cls, value: str) -> str:
        return validate_cidr(value)


class SecurityRule(BaseModel):
    """A single ingress or egress rule within a security group."""

    description: str = ""
    from_port: int = 0
    to_port: int = 0
    protocol: str = "tcp"
    cidr_blocks: list[str] = []
    source_security_group_ref: str = ""

    @field_validator("from_port", "to_port")
    @classmethod
    def _validate_port(cls, value: int) -> int:
        if not (0 <= value <= 65535):
            raise ValueError(
                f"Port {value} out of range. Must be between 0 and 65535."
            )
        return value


class SecurityGroupSpec(BaseModel):
    """Specification for a cloud security group / NSG."""

    name: str
    description: str = ""
    ingress_rules: list[SecurityRule] = []
    egress_rules: list[SecurityRule] = []
    tags: dict[str, str] = {}


class ComputeSpec(BaseModel):
    """Specification for a compute instance (EC2 / VM / GCE)."""

    name: str
    instance_type: str = ""
    ami_or_image: str = ""
    subnet_ref: str = ""
    count: int = 1
    root_volume_size_gb: int = 30
    security_group_refs: list[str] = []
    user_data_script: str = ""
    tags: dict[str, str] = {}


class DatabaseSpec(BaseModel):
    """Specification for a managed database (RDS / Cloud SQL / Azure DB)."""

    name: str
    engine: str = ""
    engine_version: str = ""
    instance_class: str = ""
    allocated_storage_gb: int = 20
    multi_az: bool = True
    subnet_group_refs: list[str] = []
    security_group_refs: list[str] = []
    backup_retention_days: int = 7
    encrypted: bool = True
    tags: dict[str, str] = {}


class StorageBucketSpec(BaseModel):
    """Specification for an object-storage bucket (S3 / GCS / Azure Blob)."""

    name: str
    versioning: bool = True
    encryption: bool = True
    public_access_blocked: bool = True
    lifecycle_rules: list[dict] = []  # type: ignore[type-arg]
    tags: dict[str, str] = {}


class ListenerSpec(BaseModel):
    """Specification for a single load-balancer listener."""

    port: int = 443
    protocol: str = "HTTPS"
    target_port: int = 80
    target_protocol: str = "HTTP"
    certificate_arn: str = ""


class LoadBalancerSpec(BaseModel):
    """Specification for a load balancer (ALB / NLB / Azure LB)."""

    name: str
    type: str = "application"  # "application" or "network"
    internal: bool = False
    subnet_refs: list[str] = []
    security_group_refs: list[str] = []
    listeners: list[ListenerSpec] = []
    tags: dict[str, str] = {}


class DNSRecordSpec(BaseModel):
    """Specification for a DNS record (Route 53 / Cloud DNS / Azure DNS)."""

    name: str
    record_type: str = "A"
    zone_name: str = ""
    target: str = ""
    ttl: int = 300


class IAMRoleSpec(BaseModel):
    """Specification for an IAM role / service principal."""

    name: str
    description: str = ""
    assume_role_policy: str = ""
    managed_policy_arns: list[str] = []
    tags: dict[str, str] = {}


# ---------------------------------------------------------------------------
# Main container
# ---------------------------------------------------------------------------

class InfraSpec(BaseModel):
    """Top-level infrastructure specification.

    Acts as the single source of truth between the Vision extraction step
    and the HCL code-generation step.  All child resources are validated
    recursively on construction.
    """

    # -- Provider & environment metadata ------------------------------------
    provider: str = "azure"
    region: str = ""
    environment: str = "production"
    project_name: str = "infrastructure"
    description: str = ""
    default_tags: dict[str, str] = {}
    provider_version: str = ""
    terraform_version: str = ">= 1.5.0"

    # -- Resource collections -----------------------------------------------
    networks: list[NetworkSpec] = []
    compute_instances: list[ComputeSpec] = []
    security_groups: list[SecurityGroupSpec] = []
    databases: list[DatabaseSpec] = []
    storage_buckets: list[StorageBucketSpec] = []
    load_balancers: list[LoadBalancerSpec] = []
    dns_records: list[DNSRecordSpec] = []
    iam_roles: list[IAMRoleSpec] = []
    additional_resources: list[dict] = []  # type: ignore[type-arg]

    # -- Extraction metadata ------------------------------------------------
    extraction_confidence: float = 1.0
    extraction_notes: list[str] = []

    # -- Validators ---------------------------------------------------------

    @field_validator("provider")
    @classmethod
    def _validate_provider(cls, value: str) -> str:
        allowed = ("aws", "azure", "gcp")
        if value not in allowed:
            raise ValueError(
                f"Unsupported provider '{value}'. Must be one of {allowed}."
            )
        return value

    @field_validator("environment")
    @classmethod
    def _validate_environment(cls, value: str) -> str:
        allowed = ("dev", "staging", "production")
        if value not in allowed:
            raise ValueError(
                f"Invalid environment '{value}'. Must be one of {allowed}."
            )
        return value

    @field_validator("extraction_confidence")
    @classmethod
    def _validate_confidence(cls, value: float) -> float:
        if not (0.0 <= value <= 1.0):
            raise ValueError(
                f"extraction_confidence must be between 0.0 and 1.0, got {value}."
            )
        return value

    # -- Convenience methods ------------------------------------------------

    def resource_count(self) -> int:
        """Return the total number of typed resources plus additional resources."""
        return (
            len(self.networks)
            + len(self.compute_instances)
            + len(self.security_groups)
            + len(self.databases)
            + len(self.storage_buckets)
            + len(self.load_balancers)
            + len(self.dns_records)
            + len(self.iam_roles)
            + len(self.additional_resources)
        )

    def summary(self) -> str:
        """Return a human-readable summary of this infrastructure specification."""
        total_subnets = sum(len(n.subnets) for n in self.networks)
        total_rules = sum(
            len(sg.ingress_rules) + len(sg.egress_rules)
            for sg in self.security_groups
        )

        lines: list[str] = [
            "InfraSpec Summary:",
            f"  Provider: {self.provider} | Region: {self.region} | Environment: {self.environment}",
            f"  Confidence: {self.extraction_confidence}",
            f"  Networks: {len(self.networks)} | Subnets: {total_subnets}",
            f"  Security Groups: {len(self.security_groups)} | Rules: {total_rules}",
            f"  Compute: {len(self.compute_instances)} | Databases: {len(self.databases)}",
            f"  Load Balancers: {len(self.load_balancers)} | Storage: {len(self.storage_buckets)}",
            f"  IAM Roles: {len(self.iam_roles)} | DNS Records: {len(self.dns_records)}",
            f"  Additional Resources: {len(self.additional_resources)}",
        ]

        if self.extraction_notes:
            lines.append("  Extraction Notes:")
            for note in self.extraction_notes:
                lines.append(f"    - {note}")

        return "\n".join(lines)
