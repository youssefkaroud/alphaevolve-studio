"""Language models for the council seats, and the yardstick they are measured on.

The seats do not decide anything: each one reads, proposes a finding, and the
arbiter checks the finding against the repository. A proposal is only useful
if the model behind it can tell a real defect from a clean passage, so the
package starts with the measurement:

``studio_models.clarity``
    A labelled clarity benchmark built from this repository's own
    documentation. Standard library only.
``studio_models.evaluate_clarity``
    Runs one language model over that benchmark and reports its accuracy.
    Needs ``torch`` and ``transformers``; see ``requirements-seats.txt``.
``studio_models.corpora``
    The reading lists of the five seats: public-domain books mirrored on
    GitHub, and the slice of this repository each seat is responsible for.

Nothing here is imported by the CLI, the API or the test suite's default path,
so the project keeps its no-required-dependency property.
"""

from __future__ import annotations

__all__ = ["clarity", "corpora", "evaluate_clarity"]
