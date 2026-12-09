"""Validated, secret-free specifications for customer product builds."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from opmf.products.registry import get_product_template

_PROJECT_NAME = re.compile(r"^[a-z][a-z0-9_]{2,47}$")


@dataclass(frozen=True, slots=True)
class ProductSpec:
    """A customer product request containing metadata only."""

    request_id: str
    product_type: str
    project_name: str
    display_name: str
    description: str

    def __post_init__(self) -> None:
        if not isinstance(self.request_id, str):
            raise TypeError("request_id must be a UUID string")
        try:
            canonical_id = str(UUID(self.request_id))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("request_id must be a canonical UUID") from exc
        if canonical_id != self.request_id:
            raise ValueError("request_id must use canonical UUID formatting")

        if not isinstance(self.product_type, str):
            raise TypeError("product_type must be a string")
        try:
            get_product_template(self.product_type)
        except KeyError as exc:
            raise ValueError(
                f"unsupported product_type: {self.product_type!r}"
            ) from exc
        if (
            not isinstance(self.project_name, str)
            or not _PROJECT_NAME.fullmatch(self.project_name)
        ):
            raise ValueError(
                "project_name must be 3-48 lowercase ASCII letters, digits, or underscores"
            )
        if (
            not isinstance(self.display_name, str)
            or not self.display_name.strip()
            or len(self.display_name) > 80
            or any(ord(char) < 32 or ord(char) == 127 for char in self.display_name)
        ):
            raise ValueError("display_name must contain 1-80 printable characters")
        if (
            not isinstance(self.description, str)
            or len(self.description) > 2_000
            or any(ord(char) < 32 and char not in "\n\t" for char in self.description)
        ):
            raise ValueError("description must be at most 2000 printable characters")

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> ProductSpec:
        """Create a spec from an exact, allowlisted JSON object."""
        allowed = {
            "request_id",
            "product_type",
            "project_name",
            "display_name",
            "description",
        }
        if not isinstance(value, Mapping) or set(value) != allowed:
            raise ValueError(
                "product request must contain exactly the approved metadata fields"
            )
        return cls(**dict(value))

    def to_dict(self) -> dict[str, str]:
        return {
            "request_id": self.request_id,
            "product_type": self.product_type,
            "project_name": self.project_name,
            "display_name": self.display_name,
            "description": self.description,
        }

    @property
    def fingerprint(self) -> str:
        encoded = json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()
