"""Five-mindset AI council for AlphaEvolve Studio.

One actor deliberates through five Studio-specific seats: Conductor/Architect,
Evolutionary Explorer, QUBO & Evidence Scientist, Integrity & Safety Adversary,
and Synthesizer/Arbiter. The offline engine is deterministic and rule/evidence
bound; a single-model prompt pack drives multi-round model deliberation without
putting credentials in the browser or weakening execution gates. With explicit
per-run consent a model may also sit in each seat (``studio_council.model_seats``):
it can add validated claims and a stricter vote, never a weaker one, and the
engine still computes the verdict.

Workflow discipline (rubric-first framing, independent briefs, adversarial
cross-review, verified-vs-dropped findings, principle citations tied to concrete
decisions, and numbers bound to run count/spread/limiter) is adapted from
the MIT-licensed backnotprop/pstack concepts (Copyright (c) 2026 Lauren Tan);
see THIRD_PARTY_NOTICES.md and docs/ai-council-and-scores.md.
"""

from .context import INTENTS, CouncilContext, build_task_context
from .engine import SCHEMA_VERSION as TRANSCRIPT_SCHEMA_VERSION
from .engine import deliberated_verdict, run_offline_council, validate_transcript
from .model_seats import MAX_SEAT_CALLS, run_model_council
from .principles import PRINCIPLES
from .prompt_pack import PROMPT_PACK_VERSION, build_prompt_pack

__all__ = [
    "INTENTS",
    "MAX_SEAT_CALLS",
    "PRINCIPLES",
    "PROMPT_PACK_VERSION",
    "TRANSCRIPT_SCHEMA_VERSION",
    "CouncilContext",
    "build_task_context",
    "deliberated_verdict",
    "run_model_council",
    "run_offline_council",
    "validate_transcript",
    "build_prompt_pack",
]
