"""Evidence gate for turning a discovered resource into an integration proposal."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from opmf.resources.models import ResourceCandidate


class ResourceIntegrationRejected(ValueError):
    """A candidate lacks evidence required for core integration."""


@dataclass(frozen=True, slots=True)
class ResourceValidationEvidence:
    """Host-produced evidence from provenance, security, and sandbox checks."""

    candidate_id: str
    pinned_revision: str
    content_sha256: str
    license_id: str
    sbom_sha256: str
    security_scan_passed: bool
    sandbox_tests_passed: bool
    sandbox_network_disabled: bool
    provenance_verified: bool
    evidence_id: str


@dataclass(frozen=True, slots=True)
class ResourceIntegrationProposal:
    """A reviewable proposal; it does not mutate the production capability catalog."""

    proposal_id: str
    candidate_id: str
    target_capability: str
    source_url: str
    pinned_revision: str
    content_sha256: str
    license_id: str
    sbom_sha256: str
    validation_evidence_id: str
    created_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "proposal_id": self.proposal_id,
            "candidate_id": self.candidate_id,
            "target_capability": self.target_capability,
            "source_url": self.source_url,
            "pinned_revision": self.pinned_revision,
            "content_sha256": self.content_sha256,
            "license_id": self.license_id,
            "sbom_sha256": self.sbom_sha256,
            "validation_evidence_id": self.validation_evidence_id,
            "created_at": self.created_at,
            "status": "proposed",
        }


class ResourceIntegrationGate:
    """Reject resources without exact pinning, licensing, SBOM, and test evidence."""

    DEFAULT_ALLOWED_LICENSES = frozenset(
        {
            "MIT",
            "Apache-2.0",
            "BSD-2-Clause",
            "BSD-3-Clause",
            "ISC",
            "0BSD",
            "CC0-1.0",
            "CC-BY-4.0",
            "OFL-1.1",
            "Unlicense",
        }
    )

    def __init__(self, *, allowed_licenses: frozenset[str] | None = None) -> None:
        allowed = (
            self.DEFAULT_ALLOWED_LICENSES
            if allowed_licenses is None
            else frozenset(allowed_licenses)
        )
        if not allowed or any(
            not isinstance(value, str) or not value.strip() for value in allowed
        ):
            raise ValueError("allowed_licenses must be a non-empty set")
        self.allowed_licenses = allowed

    def propose(
        self,
        candidate: ResourceCandidate,
        evidence: ResourceValidationEvidence,
        *,
        target_capability: str,
    ) -> ResourceIntegrationProposal:
        """Create a proposal only when the complete host-produced evidence passes."""
        if not isinstance(candidate, ResourceCandidate):
            raise TypeError("candidate must be a ResourceCandidate")
        if not isinstance(evidence, ResourceValidationEvidence):
            raise TypeError("evidence must be ResourceValidationEvidence")
        if (
            not isinstance(target_capability, str)
            or not re.fullmatch(r"[a-z][a-z0-9_.-]{1,127}", target_capability)
        ):
            raise ValueError("target_capability must be a safe capability identifier")

        failures: list[str] = []
        if evidence.candidate_id != candidate.candidate_id:
            failures.append("candidate_mismatch")
        if (
            not isinstance(evidence.license_id, str)
            or candidate.license_id is None
            or evidence.license_id != candidate.license_id
        ):
            failures.append("license_unverified")
        elif evidence.license_id not in self.allowed_licenses:
            failures.append("license_not_allowlisted")

        revision_pattern = (
            r"(?:[0-9a-f]{40,64}|v?\d+\.\d+\.\d+"
            r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)"
        )
        if not isinstance(evidence.pinned_revision, str) or not re.fullmatch(
            revision_pattern, evidence.pinned_revision
        ):
            failures.append("revision_not_immutable")
        if (
            candidate.revision is not None
            and candidate.revision != evidence.pinned_revision
        ):
            failures.append("revision_mismatch")
        if not isinstance(evidence.content_sha256, str) or not re.fullmatch(
            r"[0-9a-f]{64}", evidence.content_sha256
        ):
            failures.append("content_hash_invalid")
        if not isinstance(evidence.sbom_sha256, str) or not re.fullmatch(
            r"[0-9a-f]{64}", evidence.sbom_sha256
        ):
            failures.append("sbom_hash_invalid")
        if (
            not isinstance(evidence.evidence_id, str)
            or not evidence.evidence_id.strip()
        ):
            failures.append("evidence_id_missing")
        if evidence.security_scan_passed is not True:
            failures.append("security_scan_not_passed")
        if evidence.sandbox_tests_passed is not True:
            failures.append("sandbox_tests_not_passed")
        if evidence.sandbox_network_disabled is not True:
            failures.append("sandbox_network_was_enabled")
        if evidence.provenance_verified is not True:
            failures.append("provenance_not_verified")
        if failures:
            raise ResourceIntegrationRejected(", ".join(failures))

        return ResourceIntegrationProposal(
            proposal_id=str(uuid4()),
            candidate_id=candidate.candidate_id,
            target_capability=target_capability,
            source_url=candidate.source_url,
            pinned_revision=evidence.pinned_revision,
            content_sha256=evidence.content_sha256,
            license_id=evidence.license_id,
            sbom_sha256=evidence.sbom_sha256,
            validation_evidence_id=evidence.evidence_id,
            created_at=datetime.now(UTC).isoformat(),
        )
