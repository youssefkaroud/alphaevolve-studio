"""Five-mindset AI council for AlphaEvolve Studio.

One actor deliberates through five Studio-specific seats: Conductor/Architect,
Evolutionary Explorer, QUBO & Evidence Scientist, Integrity & Safety Adversary,
and Synthesizer/Arbiter. The offline engine is deterministic and rule/evidence
bound; a single-model prompt pack drives multi-round model deliberation without
putting credentials in the browser or weakening execution gates.

Workflow discipline (rubric-first framing, independent briefs, adversarial
cross-review, verified-vs-dropped findings, principle citations tied to concrete
decisions, and numbers bound to run count/spread/limiter) is adapted from
the MIT-licensed backnotprop/pstack concepts (Copyright (c) 2026 Lauren Tan);
see THIRD_PARTY_NOTICES.md and docs/ai-council-and-scores.md.
"""

from .context import INTENTS, CouncilContext, build_task_context
from .engine import SCHEMA_VERSION as TRANSCRIPT_SCHEMA_VERSION
from .engine import deliberated_verdict, run_offline_council, validate_transcript
from .principles import PRINCIPLES
from .prompt_pack import PROMPT_PACK_VERSION, build_prompt_pack

__all__ = [
    "INTENTS",
    "PRINCIPLES",
    "PROMPT_PACK_VERSION",
    "TRANSCRIPT_SCHEMA_VERSION",
    "CouncilContext",
    "build_task_context",
    "deliberated_verdict",
    "run_offline_council",
    "validate_transcript",
    "build_prompt_pack",
]
