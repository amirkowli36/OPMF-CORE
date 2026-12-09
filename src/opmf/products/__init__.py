"""Customer-facing product generation primitives."""

from opmf.products.factory import (
    ProductBuildFactory,
    ProductBuildResult,
    ProductRecoveryRequiredError,
    ProductRequestConflictError,
    ProductValidationError,
)
from opmf.products.models import ProductSpec
from opmf.products.registry import ProductTemplate, get_product_template
from opmf.products.validation import DockerProductValidator

__all__ = [
    "DockerProductValidator",
    "ProductBuildFactory",
    "ProductBuildResult",
    "ProductRecoveryRequiredError",
    "ProductRequestConflictError",
    "ProductSpec",
    "ProductTemplate",
    "ProductValidationError",
    "get_product_template",
]
