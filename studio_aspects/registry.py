"""Default Studio weaver composition (imports nothing from domain packages)."""

from __future__ import annotations

from .aspects import (
    CredentialBoundaryAspect,
    PayloadBudgetAspect,
    ProvenanceAspect,
    ReadinessSafetyAspect,
    TimingAspect,
)
from .core import AspectWeaver

_DEFAULT: AspectWeaver | None = None


def build_default_weaver() -> AspectWeaver:
    weaver = AspectWeaver()
    weaver.register(ReadinessSafetyAspect())
    weaver.register(CredentialBoundaryAspect())
    weaver.register(PayloadBudgetAspect())
    weaver.register(ProvenanceAspect())
    weaver.register(TimingAspect())
    return weaver


def default_weaver() -> AspectWeaver:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = build_default_weaver()
    return _DEFAULT


weave = default_weaver().weave
