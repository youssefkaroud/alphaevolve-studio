"""Minimal, explicit AOP kernel: join points, pointcuts, and around advice.

Lower ``order`` wraps further outside (before higher orders on entry, after
higher orders on exit). Weaving is deterministic: ties break by ``aspect_id``.
Argument values are never captured on ``JoinPoint`` — only caller-supplied
safe summaries and an optional ``payload`` reference inspected in-place by
boundary aspects without formatting its values into messages.
"""

from __future__ import annotations

import fnmatch
import functools
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, ParamSpec, TypeVar

P = ParamSpec("P")
T = TypeVar("T")


@dataclass
class JoinPoint:
    """One invocation crossing an advised boundary."""

    point_id: str
    kind: str = "function"
    signature: str = "()"
    metadata: Mapping[str, Any] = field(default_factory=dict)
    payload: Any = None
    inspect_payload: bool = False
    context: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.context.setdefault("aspectTrail", [])


AroundAdvice = Callable[[JoinPoint, Callable[[], T]], T]
Pointcut = tuple[str, ...] | Callable[[JoinPoint], bool]


@dataclass(frozen=True)
class Aspect:
    aspect_id: str
    pointcut: Pointcut
    order: int
    around: AroundAdvice[Any]
    description: str = ""

    def matches(self, join_point: JoinPoint) -> bool:
        if callable(self.pointcut):
            return bool(self.pointcut(join_point))
        return any(fnmatch.fnmatchcase(join_point.point_id, pattern) for pattern in self.pointcut)


class AspectWeaver:
    """Registry and decorator/explicit-invocation weaver for ordered aspects."""

    def __init__(self) -> None:
        self._aspects: dict[str, Aspect] = {}

    def register(self, aspect: Aspect) -> Aspect:
        if not aspect.aspect_id or not isinstance(aspect.order, int) or isinstance(aspect.order, bool):
            raise ValueError("Aspect requires a non-empty aspect_id and integer order.")
        self._aspects[aspect.aspect_id] = aspect
        return aspect

    def unregister(self, aspect_id: str) -> None:
        self._aspects.pop(aspect_id, None)

    def clear(self) -> None:
        self._aspects.clear()

    def matching(self, join_point: JoinPoint) -> tuple[Aspect, ...]:
        return tuple(
            sorted(
                (aspect for aspect in self._aspects.values() if aspect.matches(join_point)),
                key=lambda item: (item.order, item.aspect_id),
            )
        )

    def describe(self) -> list[dict[str, Any]]:
        rows = []
        for aspect in sorted(self._aspects.values(), key=lambda item: (item.order, item.aspect_id)):
            patterns = (
                [f"<predicate:{aspect.pointcut.__name__}>"]
                if callable(aspect.pointcut)
                else list(aspect.pointcut)
            )
            rows.append(
                {
                    "id": aspect.aspect_id,
                    "order": aspect.order,
                    "pointcuts": patterns,
                    "description": aspect.description,
                }
            )
        return rows

    def invoke(
        self,
        point_id: str,
        target: Callable[[], T],
        *,
        kind: str = "operation",
        signature: str = "()",
        metadata: Mapping[str, Any] | None = None,
        payload: Any = None,
        inspect_payload: bool = False,
        join_point: JoinPoint | None = None,
    ) -> T:
        jp = join_point or JoinPoint(
            point_id=point_id,
            kind=kind,
            signature=signature,
            metadata={} if metadata is None else dict(metadata),
            payload=payload,
            inspect_payload=inspect_payload,
        )
        chain: Callable[[], T] = target
        for aspect in reversed(self.matching(jp)):
            inner = chain

            def make_step(current: Aspect, proceed: Callable[[], T]) -> Callable[[], T]:
                def step() -> T:
                    jp.context["aspectTrail"].append(f"enter:{current.aspect_id}")
                    try:
                        result = current.around(jp, proceed)
                    except BaseException:
                        jp.context["aspectTrail"].append(f"error:{current.aspect_id}")
                        raise
                    jp.context["aspectTrail"].append(f"exit:{current.aspect_id}")
                    return result

                return step

            chain = make_step(aspect, inner)
        return chain()

    def weave(
        self,
        function: Callable[P, T] | None = None,
        *,
        point_id: str | None = None,
        kind: str = "function",
        inspect_args: tuple[int | str, ...] = (),
    ) -> Callable[..., Any]:
        """Decorate ``function``; ``inspect_args`` names safe payload positions only."""

        def decorate(fn: Callable[P, T]) -> Callable[P, T]:
            target_id = point_id or f"{fn.__module__}.{fn.__qualname__}"

            @functools.wraps(fn)
            def advised(*args: P.args, **kwargs: P.kwargs) -> T:
                arg_types = [type(arg).__name__ for arg in args]
                kwarg_names = sorted(kwargs)
                signature = f"({', '.join([*arg_types, *kwarg_names])})"
                payload: Any = None
                for selector in inspect_args:
                    if isinstance(selector, int) and selector < len(args):
                        payload = args[selector]
                        break
                    if isinstance(selector, str) and selector in kwargs:
                        payload = kwargs[selector]
                        break
                return self.invoke(
                    target_id,
                    lambda: fn(*args, **kwargs),
                    kind=kind,
                    signature=signature,
                    payload=payload,
                    inspect_payload=bool(inspect_args),
                )

            setattr(advised, "__studio_pointcut__", target_id)
            return advised

        if function is not None:
            return decorate(function)
        return decorate
