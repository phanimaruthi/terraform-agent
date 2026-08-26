"""
utils/spec_extractor.py — Phase 1.3: Spec Extraction
=====================================================
Converts the raw architecture JSON produced by the Vision Agent (Phase 1.1)
into a fully validated :class:`InfraSpec` Pydantic model.

The extraction pipeline:

1. Reads the ``resources`` list from the Vision Agent output.
2. Categorises each resource by its Terraform type prefix into typed specs
   (NetworkSpec, ComputeSpec, DatabaseSpec, etc.).
3. Extracts CIDRs, ports, instance types, and other properties from each
   resource's ``properties`` dict.
4. Catches and gracefully handles Pydantic validation errors per resource,
   appending notes and lowering ``extraction_confidence`` rather than
   aborting the entire extraction.
5. Returns a ready-to-use ``InfraSpec`` suitable for HCL code generation.

Typical usage::

    from utils.spec_extractor import extract_and_validate

    raw = vision_agent.analyze(diagram_path)
    spec = extract_and_validate(raw, cloud_provider="aws", is_image_input=True)
    print(spec.summary())
"""

import json
import logging
import re
from typing import Any
from pathlib import Path

from pydantic import ValidationError

from utils.infra_spec import (
    InfraSpec,
    NetworkSpec,
    SubnetSpec,
    SecurityGroupSpec,
    SecurityRule,
    ComputeSpec,
    DatabaseSpec,
    StorageBucketSpec,
    LoadBalancerSpec,
    ListenerSpec,
    DNSRecordSpec,
    IAMRoleSpec,
)

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Type-matching patterns (matched against the resource ``type`` string)
# ---------------------------------------------------------------------------

_NETWORK_PATTERNS = ("vpc", "virtual_network", "compute_network")
_SUBNET_PATTERNS = ("subnet",)
_SECURITY_GROUP_PATTERNS = ("security_group", "nsg", "network_security")
_COMPUTE_PATTERNS = ("instance", "vm", "virtual_machine", "ecs")
_DATABASE_PATTERNS = (
    "db_instance", "rds", "database", "sql", "cosmosdb", "dynamodb",
)
_STORAGE_PATTERNS = ("s3_bucket", "storage_account", "storage_bucket")
_LOAD_BALANCER_PATTERNS = (
    "lb", "load_balancer", "application_gateway", "front_door",
)
_DNS_PATTERNS = ("route53", "dns", "private_dns")
_IAM_PATTERNS = ("iam_role", "role_assignment", "service_account")

# Confidence penalty applied for each resource that fails validation.
_CONFIDENCE_PENALTY_PER_ERROR = 0.05


def _type_contains(resource_type: str, patterns: tuple[str, ...]) -> bool:
    """Return ``True`` if *resource_type* contains any of the *patterns*.

    The comparison is performed on the lowercased type string so that
    mixed-case Terraform type names are matched correctly.
    """
    lowered = resource_type.lower()
    return any(pat in lowered for pat in patterns)


# ---------------------------------------------------------------------------
# SpecExtractor
# ---------------------------------------------------------------------------

class SpecExtractor:
    """Converts raw Vision Agent output into a validated :class:`InfraSpec`.

    The extractor walks each item in the ``resources`` list, matches its
    Terraform ``type`` field against known patterns, and delegates to a
    type-specific helper method that builds the corresponding Pydantic
    model.  Resources that don't match any known pattern are collected in
    ``additional_resources``.

    Validation errors on individual resources are caught and recorded as
    extraction notes rather than aborting the entire pipeline.
    """

    def __init__(self) -> None:
        self._log = logging.getLogger(f"{__name__}.{self.__class__.__name__}")

    # ── Public API ────────────────────────────────────────────────────────

    def extract(
        self,
        architecture_json: dict[str, Any],
        cloud_provider: str = "azure",
    ) -> InfraSpec:
        """Convert raw Vision Agent JSON to a validated :class:`InfraSpec`.

        Args:
            architecture_json: The raw dict returned by
                :meth:`VisionAgent.extract_architecture`.  Expected keys are
                ``resources``, ``cloud_provider``, ``topology_type``, and
                ``description``.
            cloud_provider: Fallback cloud provider if not present in the
                JSON payload.

        Returns:
            A fully validated :class:`InfraSpec` instance.

        Raises:
            ValueError: If the JSON contains no ``resources`` list at all.
        """
        # 1. Provider & description ----------------------------------------
        provider = (
            architecture_json.get("cloud_provider", "").lower().strip()
            or cloud_provider.lower().strip()
        )
        # Normalise common aliases
        provider = {"amazon": "aws", "google": "gcp", "microsoft": "azure"}.get(
            provider, provider
        )
        description = architecture_json.get("description", "")
        topology = architecture_json.get("topology_type", "")
        if topology and description:
            description = f"[{topology}] {description}"

        resources: list[dict[str, Any]] = architecture_json.get("resources", [])
        if not isinstance(resources, list):
            raise ValueError(
                "SpecExtractor: 'resources' key is missing or not a list."
            )

        self._log.info(
            "Starting spec extraction — %d resources, provider=%s",
            len(resources),
            provider,
        )

        # 2. Collection buckets -------------------------------------------
        networks: list[NetworkSpec] = []
        standalone_subnets: list[SubnetSpec] = []
        security_groups: list[SecurityGroupSpec] = []
        compute_instances: list[ComputeSpec] = []
        databases: list[DatabaseSpec] = []
        storage_buckets: list[StorageBucketSpec] = []
        load_balancers: list[LoadBalancerSpec] = []
        dns_records: list[DNSRecordSpec] = []
        iam_roles: list[IAMRoleSpec] = []
        additional_resources: list[dict[str, Any]] = []
        extraction_notes: list[str] = []
        confidence: float = 1.0

        # 3. Categorise each resource -------------------------------------
        for resource in resources:
            res_type: str = resource.get("type", "")
            res_id: str = resource.get("id", "unknown")

            try:
                if _type_contains(res_type, _SUBNET_PATTERNS):
                    # Must check subnet BEFORE network because "subnet"
                    # is a substring of some network-related types.
                    result = self._to_subnet(resource)
                    if result is not None:
                        standalone_subnets.append(result)

                elif _type_contains(res_type, _NETWORK_PATTERNS):
                    result = self._to_network(resource)
                    if result is not None:
                        networks.append(result)

                elif _type_contains(res_type, _SECURITY_GROUP_PATTERNS):
                    result = self._to_security_group(resource)
                    if result is not None:
                        security_groups.append(result)

                elif _type_contains(res_type, _DATABASE_PATTERNS):
                    result = self._to_database(resource)
                    if result is not None:
                        databases.append(result)

                elif _type_contains(res_type, _COMPUTE_PATTERNS):
                    result = self._to_compute(resource)
                    if result is not None:
                        compute_instances.append(result)

                elif _type_contains(res_type, _STORAGE_PATTERNS):
                    result = self._to_storage(resource)
                    if result is not None:
                        storage_buckets.append(result)

                elif _type_contains(res_type, _LOAD_BALANCER_PATTERNS):
                    result = self._to_load_balancer(resource)
                    if result is not None:
                        load_balancers.append(result)

                elif _type_contains(res_type, _DNS_PATTERNS):
                    result = self._to_dns(resource)
                    if result is not None:
                        dns_records.append(result)

                elif _type_contains(res_type, _IAM_PATTERNS):
                    result = self._to_iam(resource)
                    if result is not None:
                        iam_roles.append(result)

                else:
                    additional_resources.append(
                        {
                            "id": res_id,
                            "type": res_type,
                            "name": resource.get("name", res_id),
                            "properties": resource.get("properties", {}),
                        }
                    )
                    self._log.debug(
                        "Resource '%s' (type=%s) has no typed mapping — "
                        "added to additional_resources.",
                        res_id,
                        res_type,
                    )

            except ValidationError as exc:
                note = (
                    f"Validation error on resource '{res_id}' "
                    f"(type={res_type}): {exc}"
                )
                self._log.warning(note)
                extraction_notes.append(note)
                confidence = max(0.0, confidence - _CONFIDENCE_PENALTY_PER_ERROR)

            except Exception as exc:  # noqa: BLE001
                note = (
                    f"Unexpected error extracting resource '{res_id}' "
                    f"(type={res_type}): {exc}"
                )
                self._log.warning(note)
                extraction_notes.append(note)
                confidence = max(0.0, confidence - _CONFIDENCE_PENALTY_PER_ERROR)

        # 4. Attach standalone subnets to parent networks -----------------
        self._attach_subnets(networks, standalone_subnets, extraction_notes)

        # 5. Image-based confidence warning --------------------------------
        if architecture_json.get("_is_image_input"):
            extraction_notes.append(
                "Content was extracted from an image using LLM vision. "
                "Values may require human verification."
            )
            confidence = min(confidence, 0.8)

        # 6. Assemble & validate the top-level InfraSpec -------------------
        try:
            spec = InfraSpec(
                provider=provider,
                description=description,
                networks=networks,
                compute_instances=compute_instances,
                security_groups=security_groups,
                databases=databases,
                storage_buckets=storage_buckets,
                load_balancers=load_balancers,
                dns_records=dns_records,
                iam_roles=iam_roles,
                additional_resources=additional_resources,
                extraction_confidence=round(confidence, 2),
                extraction_notes=extraction_notes,
            )
        except ValidationError as exc:
            self._log.error(
                "Top-level InfraSpec validation failed: %s. "
                "Falling back to minimal spec.",
                exc,
            )
            # Return a minimal valid spec with all notes preserved
            extraction_notes.append(f"Top-level InfraSpec validation error: {exc}")
            spec = InfraSpec(
                provider="azure",
                description=description,
                additional_resources=additional_resources,
                extraction_confidence=max(0.0, round(confidence - 0.2, 2)),
                extraction_notes=extraction_notes,
            )

        self._log.info(
            "Spec extraction complete — %d typed resources, %d additional, "
            "confidence=%.2f",
            spec.resource_count() - len(spec.additional_resources),
            len(spec.additional_resources),
            spec.extraction_confidence,
        )
        return spec

    # ── Type-specific helpers ─────────────────────────────────────────────

    def _to_network(self, resource: dict[str, Any]) -> NetworkSpec | None:
        """Extract a :class:`NetworkSpec` from a raw resource dict.

        Args:
            resource: A single resource dict with ``name``, ``properties``, etc.

        Returns:
            A validated ``NetworkSpec``, or ``None`` if validation fails.
        """
        props = resource.get("properties", {}) or {}
        name = resource.get("name", resource.get("id", "network"))
        cidr = props.get(
            "cidr_block",
            props.get("address_space", props.get("cidr", "10.0.0.0/16")),
        )
        region = props.get("region", props.get("location", ""))
        enable_dns = props.get("enable_dns", props.get("enable_dns_support", True))
        tags = props.get("tags", {})

        try:
            return NetworkSpec(
                name=name,
                cidr_block=cidr,
                region=region,
                enable_dns=bool(enable_dns),
                tags=tags if isinstance(tags, dict) else {},
            )
        except ValidationError as exc:
            self._log.warning(
                "Failed to create NetworkSpec for '%s': %s", name, exc
            )
            return None

    def _to_subnet(self, resource: dict[str, Any]) -> SubnetSpec | None:
        """Extract a :class:`SubnetSpec` from a raw resource dict.

        Args:
            resource: A single resource dict with ``name``, ``properties``, etc.

        Returns:
            A validated ``SubnetSpec``, or ``None`` if validation fails.
        """
        props = resource.get("properties", {}) or {}
        name = resource.get("name", resource.get("id", "subnet"))
        cidr = props.get(
            "cidr_block",
            props.get("address_prefix", props.get("cidr", "10.0.1.0/24")),
        )
        az = props.get(
            "availability_zone",
            props.get("zone", ""),
        )
        is_public = props.get(
            "is_public",
            props.get("map_public_ip_on_launch", False),
        )
        tags = props.get("tags", {})

        try:
            return SubnetSpec(
                name=name,
                cidr_block=cidr,
                availability_zone=str(az),
                is_public=bool(is_public),
                tags=tags if isinstance(tags, dict) else {},
            )
        except ValidationError as exc:
            self._log.warning(
                "Failed to create SubnetSpec for '%s': %s", name, exc
            )
            return None

    def _to_security_group(
        self, resource: dict[str, Any]
    ) -> SecurityGroupSpec | None:
        """Extract a :class:`SecurityGroupSpec` from a raw resource dict.

        Supports both flat rule lists and the ``ingress``/``egress`` sub-keys
        commonly produced by the Vision Agent.

        Args:
            resource: A single resource dict.

        Returns:
            A validated ``SecurityGroupSpec``, or ``None`` if validation fails.
        """
        props = resource.get("properties", {}) or {}
        name = resource.get("name", resource.get("id", "security-group"))
        description = props.get("description", "")
        tags = props.get("tags", {})

        ingress_rules = self._parse_security_rules(
            props.get("ingress_rules", props.get("ingress", []))
        )
        egress_rules = self._parse_security_rules(
            props.get("egress_rules", props.get("egress", []))
        )

        try:
            return SecurityGroupSpec(
                name=name,
                description=str(description),
                ingress_rules=ingress_rules,
                egress_rules=egress_rules,
                tags=tags if isinstance(tags, dict) else {},
            )
        except ValidationError as exc:
            self._log.warning(
                "Failed to create SecurityGroupSpec for '%s': %s", name, exc
            )
            return None

    def _to_compute(self, resource: dict[str, Any]) -> ComputeSpec | None:
        """Extract a :class:`ComputeSpec` from a raw resource dict.

        Args:
            resource: A single resource dict.

        Returns:
            A validated ``ComputeSpec``, or ``None`` if validation fails.
        """
        props = resource.get("properties", {}) or {}
        name = resource.get("name", resource.get("id", "instance"))
        instance_type = props.get(
            "instance_type",
            props.get("vm_size", props.get("machine_type", "")),
        )
        ami = props.get(
            "ami",
            props.get("ami_or_image", props.get("image", "")),
        )
        subnet_ref = props.get("subnet_ref", props.get("subnet_id", ""))
        count = props.get("count", 1)
        root_volume = props.get(
            "root_volume_size_gb",
            props.get("disk_size_gb", 30),
        )
        sg_refs = props.get(
            "security_group_refs",
            props.get("security_groups", []),
        )
        user_data = props.get("user_data_script", props.get("user_data", ""))
        tags = props.get("tags", {})

        try:
            return ComputeSpec(
                name=name,
                instance_type=str(instance_type),
                ami_or_image=str(ami),
                subnet_ref=str(subnet_ref),
                count=int(count) if count else 1,
                root_volume_size_gb=int(root_volume) if root_volume else 30,
                security_group_refs=sg_refs if isinstance(sg_refs, list) else [],
                user_data_script=str(user_data),
                tags=tags if isinstance(tags, dict) else {},
            )
        except (ValidationError, TypeError, ValueError) as exc:
            self._log.warning(
                "Failed to create ComputeSpec for '%s': %s", name, exc
            )
            return None

    def _to_database(self, resource: dict[str, Any]) -> DatabaseSpec | None:
        """Extract a :class:`DatabaseSpec` from a raw resource dict.

        Args:
            resource: A single resource dict.

        Returns:
            A validated ``DatabaseSpec``, or ``None`` if validation fails.
        """
        props = resource.get("properties", {}) or {}
        name = resource.get("name", resource.get("id", "database"))
        engine = props.get("engine", props.get("sku_name", ""))
        engine_version = props.get("engine_version", props.get("version", ""))
        instance_class = props.get(
            "instance_class",
            props.get("db_instance_class", props.get("sku", "")),
        )
        storage = props.get(
            "allocated_storage_gb",
            props.get("allocated_storage", props.get("storage_mb", 20)),
        )
        multi_az = props.get("multi_az", props.get("zone_redundant", True))
        subnet_refs = props.get("subnet_group_refs", props.get("subnet_group", []))
        sg_refs = props.get(
            "security_group_refs",
            props.get("security_groups", []),
        )
        backup = props.get(
            "backup_retention_days",
            props.get("backup_retention_period", 7),
        )
        encrypted = props.get("encrypted", props.get("storage_encrypted", True))
        tags = props.get("tags", {})

        # Normalise subnet_refs to a list
        if isinstance(subnet_refs, str):
            subnet_refs = [subnet_refs] if subnet_refs else []

        try:
            return DatabaseSpec(
                name=name,
                engine=str(engine),
                engine_version=str(engine_version),
                instance_class=str(instance_class),
                allocated_storage_gb=int(storage) if storage else 20,
                multi_az=bool(multi_az),
                subnet_group_refs=subnet_refs if isinstance(subnet_refs, list) else [],
                security_group_refs=sg_refs if isinstance(sg_refs, list) else [],
                backup_retention_days=int(backup) if backup else 7,
                encrypted=bool(encrypted),
                tags=tags if isinstance(tags, dict) else {},
            )
        except (ValidationError, TypeError, ValueError) as exc:
            self._log.warning(
                "Failed to create DatabaseSpec for '%s': %s", name, exc
            )
            return None

    def _to_storage(self, resource: dict[str, Any]) -> StorageBucketSpec | None:
        """Extract a :class:`StorageBucketSpec` from a raw resource dict.

        Args:
            resource: A single resource dict.

        Returns:
            A validated ``StorageBucketSpec``, or ``None`` if validation fails.
        """
        props = resource.get("properties", {}) or {}
        name = resource.get("name", resource.get("id", "bucket"))
        versioning = props.get("versioning", props.get("versioning_enabled", True))
        encryption = props.get("encryption", props.get("encryption_enabled", True))
        public_blocked = props.get(
            "public_access_blocked",
            props.get("block_public_access", True),
        )
        lifecycle = props.get("lifecycle_rules", [])
        tags = props.get("tags", {})

        try:
            return StorageBucketSpec(
                name=name,
                versioning=bool(versioning),
                encryption=bool(encryption),
                public_access_blocked=bool(public_blocked),
                lifecycle_rules=lifecycle if isinstance(lifecycle, list) else [],
                tags=tags if isinstance(tags, dict) else {},
            )
        except ValidationError as exc:
            self._log.warning(
                "Failed to create StorageBucketSpec for '%s': %s", name, exc
            )
            return None

    def _to_load_balancer(
        self, resource: dict[str, Any]
    ) -> LoadBalancerSpec | None:
        """Extract a :class:`LoadBalancerSpec` from a raw resource dict.

        Args:
            resource: A single resource dict.

        Returns:
            A validated ``LoadBalancerSpec``, or ``None`` if validation fails.
        """
        props = resource.get("properties", {}) or {}
        name = resource.get("name", resource.get("id", "load-balancer"))
        lb_type = props.get("type", props.get("lb_type", "application"))
        internal = props.get("internal", props.get("scheme", False))
        # Normalise "internal" from scheme string
        if isinstance(internal, str):
            internal = internal.lower() == "internal"
        subnet_refs = props.get("subnet_refs", props.get("subnets", []))
        sg_refs = props.get(
            "security_group_refs",
            props.get("security_groups", []),
        )
        raw_listeners = props.get("listeners", [])
        tags = props.get("tags", {})

        listeners: list[ListenerSpec] = []
        for lis in raw_listeners if isinstance(raw_listeners, list) else []:
            try:
                listeners.append(
                    ListenerSpec(
                        port=int(lis.get("port", 443)),
                        protocol=str(lis.get("protocol", "HTTPS")),
                        target_port=int(lis.get("target_port", 80)),
                        target_protocol=str(lis.get("target_protocol", "HTTP")),
                        certificate_arn=str(lis.get("certificate_arn", "")),
                    )
                )
            except (ValidationError, TypeError, ValueError) as exc:
                self._log.warning(
                    "Skipping invalid listener on '%s': %s", name, exc
                )

        try:
            return LoadBalancerSpec(
                name=name,
                type=str(lb_type),
                internal=bool(internal),
                subnet_refs=subnet_refs if isinstance(subnet_refs, list) else [],
                security_group_refs=sg_refs if isinstance(sg_refs, list) else [],
                listeners=listeners,
                tags=tags if isinstance(tags, dict) else {},
            )
        except ValidationError as exc:
            self._log.warning(
                "Failed to create LoadBalancerSpec for '%s': %s", name, exc
            )
            return None

    def _to_dns(self, resource: dict[str, Any]) -> DNSRecordSpec | None:
        """Extract a :class:`DNSRecordSpec` from a raw resource dict.

        Args:
            resource: A single resource dict.

        Returns:
            A validated ``DNSRecordSpec``, or ``None`` if validation fails.
        """
        props = resource.get("properties", {}) or {}
        name = resource.get("name", resource.get("id", "dns-record"))
        record_type = props.get(
            "record_type",
            props.get("type", "A"),
        )
        zone = props.get("zone_name", props.get("zone", ""))
        target = props.get("target", props.get("value", props.get("records", "")))
        # Flatten list targets to comma-separated string
        if isinstance(target, list):
            target = ", ".join(str(t) for t in target)
        ttl = props.get("ttl", 300)

        try:
            return DNSRecordSpec(
                name=name,
                record_type=str(record_type).upper(),
                zone_name=str(zone),
                target=str(target),
                ttl=int(ttl) if ttl else 300,
            )
        except (ValidationError, TypeError, ValueError) as exc:
            self._log.warning(
                "Failed to create DNSRecordSpec for '%s': %s", name, exc
            )
            return None

    def _to_iam(self, resource: dict[str, Any]) -> IAMRoleSpec | None:
        """Extract an :class:`IAMRoleSpec` from a raw resource dict.

        Args:
            resource: A single resource dict.

        Returns:
            A validated ``IAMRoleSpec``, or ``None`` if validation fails.
        """
        props = resource.get("properties", {}) or {}
        name = resource.get("name", resource.get("id", "iam-role"))
        description = props.get("description", "")
        assume_policy = props.get(
            "assume_role_policy",
            props.get("policy", props.get("assume_role_policy_document", "")),
        )
        # If the assume_role_policy is a dict, serialise to JSON string
        if isinstance(assume_policy, dict):
            assume_policy = json.dumps(assume_policy)
        managed_arns = props.get(
            "managed_policy_arns",
            props.get("policies", []),
        )
        tags = props.get("tags", {})

        try:
            return IAMRoleSpec(
                name=name,
                description=str(description),
                assume_role_policy=str(assume_policy),
                managed_policy_arns=managed_arns if isinstance(managed_arns, list) else [],
                tags=tags if isinstance(tags, dict) else {},
            )
        except ValidationError as exc:
            self._log.warning(
                "Failed to create IAMRoleSpec for '%s': %s", name, exc
            )
            return None

    # ── Internal utilities ────────────────────────────────────────────────

    def _parse_security_rules(
        self, raw_rules: Any
    ) -> list[SecurityRule]:
        """Parse a list of raw rule dicts into :class:`SecurityRule` instances.

        Invalid individual rules are silently skipped with a warning log.

        Args:
            raw_rules: A list of dicts, each representing one security rule.

        Returns:
            A list of validated ``SecurityRule`` instances.
        """
        if not isinstance(raw_rules, list):
            return []

        rules: list[SecurityRule] = []
        for entry in raw_rules:
            if not isinstance(entry, dict):
                continue
            try:
                cidr_blocks = entry.get("cidr_blocks", entry.get("source", []))
                if isinstance(cidr_blocks, str):
                    cidr_blocks = [cidr_blocks]

                rules.append(
                    SecurityRule(
                        description=str(entry.get("description", "")),
                        from_port=int(entry.get("from_port", entry.get("port", 0))),
                        to_port=int(entry.get("to_port", entry.get("port", 0))),
                        protocol=str(entry.get("protocol", "tcp")),
                        cidr_blocks=cidr_blocks if isinstance(cidr_blocks, list) else [],
                        source_security_group_ref=str(
                            entry.get("source_security_group_ref", "")
                        ),
                    )
                )
            except (ValidationError, TypeError, ValueError) as exc:
                self._log.warning("Skipping invalid security rule: %s", exc)
        return rules

    def _attach_subnets(
        self,
        networks: list[NetworkSpec],
        standalone_subnets: list[SubnetSpec],
        extraction_notes: list[str],
    ) -> None:
        """Attach standalone subnets to their parent networks where possible.

        If only one network exists, all standalone subnets are attached to it.
        Otherwise, subnets whose CIDR falls within a network's CIDR are
        attached to that network.  Any remaining orphan subnets are wrapped
        in a synthetic ``NetworkSpec`` to preserve them.

        Args:
            networks: The mutable list of extracted networks.
            standalone_subnets: Subnets extracted independently from their
                parent networks.
            extraction_notes: Mutable list to which informational notes
                are appended.
        """
        if not standalone_subnets:
            return

        if len(networks) == 1:
            networks[0].subnets.extend(standalone_subnets)
            self._log.debug(
                "Attached %d standalone subnets to single network '%s'.",
                len(standalone_subnets),
                networks[0].name,
            )
            return

        orphans: list[SubnetSpec] = []
        for subnet in standalone_subnets:
            attached = False
            for net in networks:
                if self._cidr_contains(net.cidr_block, subnet.cidr_block):
                    net.subnets.append(subnet)
                    attached = True
                    break
            if not attached:
                orphans.append(subnet)

        if orphans:
            note = (
                f"{len(orphans)} subnet(s) could not be matched to a parent "
                f"network and were placed in a synthetic 'unattached-subnets' "
                f"network."
            )
            extraction_notes.append(note)
            self._log.info(note)
            networks.append(
                NetworkSpec(
                    name="unattached-subnets",
                    cidr_block="0.0.0.0/0",
                    subnets=orphans,
                )
            )

    @staticmethod
    def _cidr_contains(network_cidr: str, subnet_cidr: str) -> bool:
        """Check whether *subnet_cidr* is numerically within *network_cidr*.

        This is a best-effort heuristic; it will return ``False`` for any
        malformed CIDR rather than raising an exception.

        Args:
            network_cidr: The outer network's CIDR (e.g. ``10.0.0.0/16``).
            subnet_cidr: The candidate subnet CIDR (e.g. ``10.0.1.0/24``).

        Returns:
            ``True`` if the subnet falls within the network, ``False`` otherwise.
        """
        try:
            net_ip, net_prefix = network_cidr.split("/")
            sub_ip, sub_prefix = subnet_cidr.split("/")

            net_prefix_len = int(net_prefix)
            sub_prefix_len = int(sub_prefix)
            if sub_prefix_len < net_prefix_len:
                return False

            def _ip_to_int(ip: str) -> int:
                parts = ip.split(".")
                return (
                    int(parts[0]) << 24
                    | int(parts[1]) << 16
                    | int(parts[2]) << 8
                    | int(parts[3])
                )

            mask = (0xFFFFFFFF << (32 - net_prefix_len)) & 0xFFFFFFFF
            return (_ip_to_int(net_ip) & mask) == (_ip_to_int(sub_ip) & mask)
        except (ValueError, IndexError):
            return False


# ---------------------------------------------------------------------------
# Convenience function
# ---------------------------------------------------------------------------

def extract_and_validate(
    architecture_json: dict[str, Any],
    cloud_provider: str = "azure",
    is_image_input: bool = False,
) -> InfraSpec:
    """Convenience function for Phase 1.3 spec extraction.

    Instantiates a :class:`SpecExtractor`, runs extraction and validation,
    and optionally applies an image-input confidence cap.

    Args:
        architecture_json: Raw dict from the Vision Agent.
        cloud_provider: Fallback cloud provider string.
        is_image_input: If ``True``, appends a confidence warning and caps
            ``extraction_confidence`` at 0.7.

    Returns:
        A validated :class:`InfraSpec`.
    """
    extractor = SpecExtractor()
    spec = extractor.extract(architecture_json, cloud_provider)
    if is_image_input:
        spec.extraction_notes.append(
            "CONFIDENCE WARNING: Content was extracted from an image using LLM vision. "
            "CIDRs, IPs, port numbers, and instance types MUST be verified by a human."
        )
        if spec.extraction_confidence > 0.7:
            spec.extraction_confidence = 0.7
    return spec
