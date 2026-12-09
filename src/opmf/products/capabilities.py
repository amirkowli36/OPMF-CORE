"""Declarative product capability catalog and deterministic composition."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from types import MappingProxyType


class CapabilityCompositionError(ValueError):
    """A product profile cannot safely provide the requested capability set."""


@dataclass(frozen=True, slots=True)
class CapabilityDefinition:
    """A host-owned, versioned capability description."""

    capability_id: str
    description: str
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ProductProfile:
    """A complete product baseline plus explicitly supported optional features."""

    profile_id: str
    product_type: str
    version: int
    display_name: str
    default_capabilities: tuple[str, ...]
    optional_capabilities: tuple[str, ...] = ()

    @property
    def available_capabilities(self) -> tuple[str, ...]:
        return self.default_capabilities + self.optional_capabilities


@dataclass(frozen=True, slots=True)
class CapabilityPlan:
    """The deterministic, dependency-ordered capabilities in one product."""

    profile_id: str
    product_type: str
    profile_version: int
    capabilities: tuple[CapabilityDefinition, ...]

    @property
    def capability_ids(self) -> tuple[str, ...]:
        return tuple(item.capability_id for item in self.capabilities)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "profile_id": self.profile_id,
            "product_type": self.product_type,
            "profile_version": self.profile_version,
            "capabilities": [
                {
                    "id": item.capability_id,
                    "description": item.description,
                    "dependencies": list(item.dependencies),
                }
                for item in self.capabilities
            ],
        }


CAPABILITY_DEFINITIONS = MappingProxyType(
    {
        "storage.sqlite_conversation_history": CapabilityDefinition(
            capability_id="storage.sqlite_conversation_history",
            description="Persist bounded per-user conversation history in SQLite.",
        ),
        "assistant.openai_compatible_responses": CapabilityDefinition(
            capability_id="assistant.openai_compatible_responses",
            description="Generate support responses through a customer-configured "
            "OpenAI-compatible chat-completions endpoint.",
            dependencies=("storage.sqlite_conversation_history",),
        ),
        "privacy.forget_command": CapabilityDefinition(
            capability_id="privacy.forget_command",
            description="Allow a user to clear the conversation history stored "
            "for their own conversation.",
            dependencies=("storage.sqlite_conversation_history",),
        ),
        "telegram.long_polling": CapabilityDefinition(
            capability_id="telegram.long_polling",
            description="Receive Telegram updates using the Bot API long-polling flow.",
        ),
        "telegram.standard_commands": CapabilityDefinition(
            capability_id="telegram.standard_commands",
            description="Provide the registered start, help, health, and forget "
            "commands supported by the Telegram template.",
        ),
        "instagram.inbound_dm_webhook": CapabilityDefinition(
            capability_id="instagram.inbound_dm_webhook",
            description="Receive supported Instagram text DMs through the official "
            "webhook and reply using the Instagram Messaging API.",
            dependencies=(
                "instagram.webhook_signature_validation",
                "instagram.idempotent_inbox",
            ),
        ),
        "instagram.webhook_signature_validation": CapabilityDefinition(
            capability_id="instagram.webhook_signature_validation",
            description="Verify webhook subscription challenges and Meta "
            "X-Hub-Signature-256 signatures.",
        ),
        "instagram.idempotent_inbox": CapabilityDefinition(
            capability_id="instagram.idempotent_inbox",
            description="Persist inbound message events with duplicate suppression "
            "and conservative handling of uncertain outbound results.",
            dependencies=("storage.sqlite_conversation_history",),
        ),
        "instagram.response_window_guard": CapabilityDefinition(
            capability_id="instagram.response_window_guard",
            description="Enforce the conservative 24-hour user-initiated messaging "
            "window before sending a DM response.",
        ),
        "instagram.automation_disclosure": CapabilityDefinition(
            capability_id="instagram.automation_disclosure",
            description="Include the configured automation disclosure in a "
            "recipient's first automated reply.",
        ),
    }
)


PRODUCT_PROFILES = MappingProxyType(
    {
        "telegram.ai_support": ProductProfile(
            profile_id="telegram.ai_support.v1",
            product_type="telegram.ai_support",
            version=1,
            display_name="Telegram AI Support Bot",
            default_capabilities=(
                "storage.sqlite_conversation_history",
                "telegram.long_polling",
                "assistant.openai_compatible_responses",
                "telegram.standard_commands",
                "privacy.forget_command",
            ),
        ),
        "instagram.dm_support": ProductProfile(
            profile_id="instagram.dm_support.v1",
            product_type="instagram.dm_support",
            version=1,
            display_name="Instagram AI DM Support Bot",
            default_capabilities=(
                "storage.sqlite_conversation_history",
                "instagram.webhook_signature_validation",
                "instagram.idempotent_inbox",
                "instagram.inbound_dm_webhook",
                "assistant.openai_compatible_responses",
                "privacy.forget_command",
                "instagram.response_window_guard",
                "instagram.automation_disclosure",
            ),
        ),
    }
)


def get_product_profile(product_type: str) -> ProductProfile:
    """Return a host-registered product profile."""
    try:
        return PRODUCT_PROFILES[product_type]
    except (KeyError, TypeError) as exc:
        raise KeyError(f"product profile is not registered: {product_type!r}") from exc


class CapabilityComposer:
    """Resolve a product's baseline and dependencies without executing code."""

    def compose(
        self,
        product_type: str,
        *,
        requested: Iterable[str] = (),
    ) -> CapabilityPlan:
        profile = get_product_profile(product_type)
        requested_items = tuple(requested)
        if any(
            not isinstance(item, str) or not item.strip()
            for item in requested_items
        ):
            raise CapabilityCompositionError(
                "requested capabilities must be non-empty identifiers"
            )
        if len(set(requested_items)) != len(requested_items):
            raise CapabilityCompositionError("requested capabilities must be unique")

        allowed = set(profile.available_capabilities)
        unavailable = sorted(set(requested_items) - allowed)
        if unavailable:
            raise CapabilityCompositionError(
                "capabilities are not available for this product profile: "
                + ", ".join(unavailable)
            )

        ordered: list[CapabilityDefinition] = []
        resolved: set[str] = set()
        visiting: set[str] = set()

        def visit(capability_id: str) -> None:
            if capability_id in resolved:
                return
            if capability_id in visiting:
                raise CapabilityCompositionError(
                    f"capability dependency cycle detected at {capability_id!r}"
                )
            definition = CAPABILITY_DEFINITIONS.get(capability_id)
            if definition is None:
                raise CapabilityCompositionError(
                    f"capability definition is missing: {capability_id!r}"
                )

            visiting.add(capability_id)
            for dependency in definition.dependencies:
                if dependency not in allowed:
                    raise CapabilityCompositionError(
                        f"profile {profile.profile_id!r} does not include required "
                        f"dependency {dependency!r}"
                    )
                visit(dependency)
            visiting.remove(capability_id)
            resolved.add(capability_id)
            ordered.append(definition)

        for capability_id in (*profile.default_capabilities, *requested_items):
            visit(capability_id)

        return CapabilityPlan(
            profile_id=profile.profile_id,
            product_type=profile.product_type,
            profile_version=profile.version,
            capabilities=tuple(ordered),
        )
