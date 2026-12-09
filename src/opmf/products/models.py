"""Validated, secret-free specifications for customer product builds."""
from __future__ import annotations
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

_NAME = re.compile(r"^[a-z][a-z0-9_]{2,47}$")
@dataclass(frozen=True, slots=True)
class ProductSpec:
    request_id: str
    product_type: str
    project_name: str
    display_name: str
    description: str

    def __post_init__(self) -> None:
        try:
            if str(UUID(self.request_id)) != self.request_id:
                raise ValueError("request_id must be a canonical UUID")
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("request_id must be a canonical UUID") from exc
        if self.product_type != "telegram.ai_support":
            raise ValueError("unsupported product_type")
        if not isinstance(self.project_name, str) or not _NAME.fullmatch(self.project_name):
            raise ValueError("project_name must be a safe lowercase project slug")
        if not isinstance(self.display_name, str) or not 1 <= len(self.display_name.strip()) <= 80:
            raise ValueError("display_name must be 1-80 characters")
        if not isinstance(self.description, str) or len(self.description) > 2000:
            raise ValueError("description must be at most 2000 characters")

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ProductSpec":
        allowed = {"request_id", "product_type", "project_name", "display_name", "description"}
        if not isinstance(value, Mapping) or set(value) != allowed:
            raise ValueError("product request must contain exactly the approved metadata fields")
        return cls(**dict(value))

    def to_dict(self) -> dict[str, str]:
        return {key: getattr(self, key) for key in ("request_id", "product_type", "project_name", "display_name", "description")}

    @property
    def fingerprint(self) -> str:
        data = json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        return hashlib.sha256(data).hexdigest()
