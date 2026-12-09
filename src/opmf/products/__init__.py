"""Customer-facing product generation primitives."""

from opmf.products.capabilities import (
    CapabilityComposer,
    CapabilityCompositionError,
    CapabilityPlan,
    ProductProfile,
)
from opmf.products.factory import (
    ProductBuildFactory,
    ProductBuildResult,
    ProductRecoveryRequiredError,
    ProductRequestConflictError,
    ProductValidationError,
)
from opmf.products.models import ProductSpec
from opmf.products.planner import (
    ProductIntentError,
    ProductIntentPlanner,
    ProductPlan,
)
from opmf.products.registry import ProductTemplate, get_product_template
from opmf.products.validation import DockerProductValidator

__all__ = [
    "CapabilityComposer",
    "CapabilityCompositionError",
    "CapabilityPlan",
    "DockerProductValidator",
    "ProductBuildFactory",
    "ProductBuildResult",
    "ProductIntentError",
    "ProductIntentPlanner",
    "ProductPlan",
    "ProductProfile",
    "ProductRecoveryRequiredError",
    "ProductRequestConflictError",
    "ProductSpec",
    "ProductTemplate",
    "ProductValidationError",
    "get_product_template",
]
