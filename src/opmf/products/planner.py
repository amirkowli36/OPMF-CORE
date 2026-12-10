"""Natural-language product intent resolution over host-registered profiles."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import ClassVar
from uuid import uuid4

from opmf.products.capabilities import (
    CapabilityComposer,
    CapabilityPlan,
    get_product_profile,
)
from opmf.products.models import ProductSpec


class ProductIntentError(ValueError):
    """A natural-language request cannot be mapped safely to one product profile."""

    def __init__(self, message: str, *, code: str = "invalid_request") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ProductPlan:
    """A product specification joined to its composed capability blueprint."""

    spec: ProductSpec
    capability_plan: CapabilityPlan
    planner_version: str = "1"

    def to_dict(self) -> dict[str, object]:
        return {
            "planner_version": self.planner_version,
            "product": self.spec.to_dict(),
            "blueprint": self.capability_plan.to_dict(),
        }


class ProductIntentPlanner:
    """Resolve recognized product requests without inventing unsupported products.

    This first planner deliberately uses a small, auditable vocabulary. A later
    model-backed planner can propose intents, but registered profiles and the
    deterministic composer remain the authority for what OPMF can build.
    """

    _INTENTS: ClassVar[dict[str, tuple[str, ...]]] = {
        "instagram.dm_support": (
            "instagram bot",
            "instagram dm bot",
            "instagram dm support",
            "ربات اینستاگرام",
            "ربات اینستاگرامی",
            "ربات دایرکت اینستاگرام",
            "ربات پشتیبانی اینستاگرام",
        ),
        "telegram.ai_support": (
            "telegram bot",
            "telegram support bot",
            "telegram ai support",
            "ربات تلگرام",
            "ربات تلگرامی",
            "ربات پشتیبانی تلگرام",
        ),
    }
    _NON_BOT_PRODUCT_CONTEXTS: ClassVar[tuple[str, ...]] = (
        "website",
        "web site",
        "web application",
        "web app",
        "online store",
        "e-commerce",
        "ecommerce",
        "mobile app",
        "وب سایت",
        "سایت",
        "فروشگاه اینترنتی",
        "اپلیکیشن",
        "برنامه موبایل",
        "سامانه",
    )
    _UNSUPPORTED_INSTAGRAM_FEATURES: ClassVar[tuple[str, ...]] = (
        "کامنت به دایرکت",
        "ارسال دایرکت با کامنت",
        "پاسخ خصوصی به کامنت",
        "comment-to-dm",
        "comment to dm",
        "private reply to comment",
    )
    _DEFAULT_PROJECT_NAMES: ClassVar[dict[str, str]] = {
        "instagram.dm_support": "instagram_automation_bot",
        "telegram.ai_support": "telegram_ai_support_bot",
    }

    def __init__(self, composer: CapabilityComposer | None = None) -> None:
        self.composer = composer or CapabilityComposer()

    @staticmethod
    def _normalize(value: str) -> str:
        normalized = unicodedata.normalize("NFKC", value).casefold()
        normalized = normalized.translate(
            str.maketrans({"ي": "ی", "ك": "ک", "\u200c": " "})
        )
        return " ".join(normalized.split())

    def identify(self, request_text: str) -> str:
        """Return one registered product type or raise an explicit intent error."""
        if not isinstance(request_text, str) or not request_text.strip():
            raise ProductIntentError("request_text must be a non-empty string")
        if len(request_text) > 2_000:
            raise ProductIntentError("request_text exceeds 2000 characters")

        normalized = self._normalize(request_text)
        has_instagram_context = any(
            self._normalize(alias) in normalized
            for alias in ("instagram", "اینستاگرام")
        )
        has_unsupported_instagram_feature = any(
            self._normalize(alias) in normalized
            for alias in self._UNSUPPORTED_INSTAGRAM_FEATURES
        )
        if has_instagram_context and has_unsupported_instagram_feature:
            raise ProductIntentError(
                "Instagram comment-triggered private replies are not implemented "
                "in the current registered template",
                code="unsupported_capability",
            )

        # A channel mention inside a website, store, or app request does not make
        # the whole request a Telegram/Instagram bot. Route such composite product
        # requests to discovery instead of silently selecting the wrong template.
        if any(
            self._normalize(alias) in normalized
            for alias in self._NON_BOT_PRODUCT_CONTEXTS
        ):
            normalized = ""
        matches = [
            product_type
            for product_type, aliases in self._INTENTS.items()
            if any(self._normalize(alias) in normalized for alias in aliases)
        ]
        if not matches:
            raise ProductIntentError(
                "no registered product profile matches this request; "
                "the request must not be converted into an unrelated template",
                code="unknown_product",
            )
        if len(matches) > 1:
            raise ProductIntentError(
                "request matches multiple product profiles; choose one product "
                "channel per build",
                code="ambiguous_product",
            )
        return matches[0]

    def plan(
        self,
        request_text: str,
        *,
        request_id: str | None = None,
        project_name: str | None = None,
        display_name: str | None = None,
        requested_capabilities: tuple[str, ...] = (),
    ) -> ProductPlan:
        """Produce a validated ProductSpec and its complete capability blueprint."""
        product_type = self.identify(request_text)
        normalized_request = self._normalize(request_text)
        if product_type == "instagram.dm_support" and any(
            self._normalize(alias) in normalized_request
            for alias in self._UNSUPPORTED_INSTAGRAM_FEATURES
        ):
            raise ProductIntentError(
                "Instagram comment-triggered private replies are not implemented "
                "in the current registered template",
                code="unsupported_capability",
            )
        capability_plan = self.composer.compose(
            product_type,
            requested=requested_capabilities,
        )
        profile = get_product_profile(product_type)
        spec = ProductSpec(
            request_id=request_id if request_id is not None else str(uuid4()),
            product_type=product_type,
            project_name=project_name or self._DEFAULT_PROJECT_NAMES[product_type],
            display_name=display_name or profile.display_name,
            description=request_text.strip(),
        )
        return ProductPlan(
            spec=spec,
            capability_plan=capability_plan,
        )
