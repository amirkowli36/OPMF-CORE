"""Host-owned registry of versioned customer product templates."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class ProductTemplate:
    """A registered product template package and version."""

    product_type: str
    package_name: str
    version: int


PRODUCT_TEMPLATES = MappingProxyType(
    {
        "telegram.ai_support": ProductTemplate(
            product_type="telegram.ai_support",
            package_name="opmf.products.template_files.telegram_ai_support",
            version=1,
        ),
        "instagram.dm_support": ProductTemplate(
            product_type="instagram.dm_support",
            package_name="opmf.products.template_files.instagram_dm_support",
            version=1,
        ),
    }
)


def get_product_template(product_type: str) -> ProductTemplate:
    """Return a template only when its type is registered by the host."""
    try:
        return PRODUCT_TEMPLATES[product_type]
    except (KeyError, TypeError) as exc:
        raise KeyError(f"product type is not registered: {product_type!r}") from exc
