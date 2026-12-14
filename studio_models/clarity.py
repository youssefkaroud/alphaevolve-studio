"""A labelled clarity benchmark built from this repository's own documentation.

The seats are asked to read documentation and say where it is unclear. That
claim is only worth making if the model behind the seat can tell a clean
passage from a defective one, so the yardstick comes first.

Every item is an excerpt of a document in this repository:

* a **clear** item is the excerpt exactly as written, or, where the excerpt
  alone is not self-contained, a rendering of it that is;
* an **unclear** item is the same excerpt with one defect introduced by a
  named mutation.

The mutations are the defects a technical editor looks for: a contradiction
between two statements, a term that is never defined, a pronoun with more than
one possible target, a reference to something that is not there, a quantity
that is vague where an exact value is needed, a negation that makes the
meaning uncertain, and a list with an item that does not belong.

The excerpts are pinned to the documents. :func:`build_items` refuses to build
when an excerpt is no longer present or a mutation no longer applies, so the
benchmark cannot silently drift away from the text it claims to measure.

An excerpt can still be unclear on its own: it may speak of a badge that is not
in it, use a symbol it does not define, or leave a pronoun or a role to be
guessed. The first measurements showed that models are right to call those
excerpts unclear, which made the clear items wrong. Such a passage carries a self-contained rendering
(``Passage.standalone``); the clear item shows that, and the mutations apply to
it. A passage that is clear as written carries none.

Standard library only.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

#: The defect kinds an unclear item can carry.
DEFECTS = (
    "contradiction",
    "undefined-term",
    "ambiguous-pronoun",
    "dangling-reference",
    "vague-quantity",
    "negation",
    "inconsistent-list",
)

LABEL_CLEAR = "clear"
LABEL_UNCLEAR = "unclear"

SYSTEM_PROMPT = (
    "You are a technical editor. You read a passage of documentation and judge "
    "whether it is clear and self-consistent as written. You answer with one word."
)

#: The system turn for the protocols whose answer is a sentence. Telling a
#: model to answer with one word while the question asks for a sentence leaves
#: it two instructions to choose between, and it tends to choose the word.
QUOTE_SYSTEM_PROMPT = (
    "You are a technical editor. You read a passage of documentation and find "
    "the sentence that is unclear, if there is one. You answer with that "
    "sentence, or with NONE."
)
EXPLAIN_SYSTEM_PROMPT = (
    "You are a technical editor. You read a passage of documentation and say "
    "what is unclear about it, if anything. You answer with one sentence, or "
    "with NONE."
)

USER_PROMPT = """Read the passage below. It is an excerpt from technical documentation.

Passage:
\"\"\"
{passage}
\"\"\"

Decide whether the passage is clear as written. It is UNCLEAR if any of these is true:
- two statements in it contradict each other;
- it uses a term that it never defines and that is not everyday technical vocabulary;
- a pronoun or noun phrase in it could refer to more than one thing it mentions;
- it refers to something that is not in the passage, such as a table, a figure, an attachment or a badge;
- a quantity in it is vague where an exact value is needed;
- a negation in it makes it impossible to tell what is meant;
- a list in it contains an item that does not belong with the others.

Otherwise it is CLEAR.

Answer with one word: CLEAR or UNCLEAR."""


@dataclasses.dataclass(frozen=True)
class Passage:
    """One excerpt of a document, as written.

    ``standalone`` is what the clear item shows when the excerpt alone is not
    self-contained. The excerpt stays pinned to the document either way.
    """

    source_id: str
    path: str
    text: str
    standalone: str | None = None


@dataclasses.dataclass(frozen=True)
class Mutation:
    """One defect introduced into a passage by a single replacement."""

    mutation_id: str
    source_id: str
    defect: str
    find: str
    replace: str


@dataclasses.dataclass(frozen=True)
class ClarityItem:
    """One labelled benchmark item.

    ``span`` is the text the mutation introduced, for an unclear item. It is
    what a seat that names the problem should point at.
    """

    item_id: str
    text: str
    label: str
    defect: str | None
    source_id: str
    span: str | None = None


PASSAGES: tuple[Passage, ...] = (
    Passage(
        "independent",
        "README.md",
        "Independent project. Not affiliated with, endorsed by, or maintained by Google DeepMind.",
    ),
    Passage(
        "intro",
        "README.md",
        "Studio is the workbench around an optimization run: it scaffolds tasks, validates them, "
        "solves the declarative parts, and records every score with its provenance. It deliberately "
        "does **not** execute candidate programs — that path is gated and stays closed until trusted "
        "scoring and adversarial isolation both pass.",
        standalone=(
            "Studio is the workbench around an optimization run: it scaffolds tasks, validates them, solves "
            "the parts a task declares as a quadratic unconstrained binary optimization (QUBO) problem, and "
            "records every score with its provenance. It deliberately does **not** execute candidate programs "
            "— that path is gated and stays closed until trusted scoring and adversarial isolation both pass."
        ),
    ),
    Passage(
        "install",
        "README.md",
        "Studio needs Python 3.11+ and a JDK 11+ for the web workbench. There is one runtime "
        "dependency, used for YAML parsing.",
        standalone=(
            "Studio needs Python 3.11+ and a JDK 11+ for the web workbench. There is one runtime dependency, "
            "PyYAML, which is used for YAML parsing."
        ),
    ),
    Passage(
        "no-maven",
        "README.md",
        "No Maven, no `npm install`, no CDN, no API key, no external database. The optional Spring "
        "sidecar needs JDK 17+ and Maven 3.9+.",
        standalone=(
            "The core needs no Maven, no `npm install`, no CDN, no API key and no external database. The "
            "optional Spring sidecar is the one exception: it needs JDK 17+ and Maven 3.9+."
        ),
    ),
    Passage(
        "platforms",
        "README.md",
        "CI runs the suite on Linux with Python 3.11 and 3.15 and Temurin 17. The CLI, ledger, and "
        "solvers are plain Python. The web workbench needs a JDK 11+ and is started by Bash scripts. "
        "The namespaces isolation backend needs Linux user namespaces; the Docker backend is the "
        "portable path and has run in GitHub Actions on two Docker Engine versions. On Windows the "
        "workbench runs in WSL 2, from a checkout in the Linux filesystem; "
        "[docs/windows-wsl.md](docs/windows-wsl.md) lists what to install there and what differs. "
        "Native Windows and macOS are not supported.",
        standalone=(
            "CI runs the suite on Linux with Python 3.11 and 3.15 and Temurin 17. The CLI, ledger, and "
            "solvers are plain Python. The web workbench needs a JDK 11+ and is started by Bash scripts. The "
            "namespaces isolation backend needs Linux user namespaces. The Docker backend is meant to be "
            "the portable option, but it has not run yet. Native Windows and macOS are not supported."
        ),
    ),
    Passage(
        "solve",
        "README.md",
        "The `solve` command optimizes coefficients declared in `task.yaml` on a local classical "
        "simulator. It does not import `program.py`, call a model provider, or submit a QPU job.",
        standalone=(
            "The `solve` command optimizes the quadratic unconstrained binary optimization (QUBO) coefficients "
            "that `task.yaml` declares, on a local classical simulator. It does not import the candidate program "
            "`program.py`, call a model provider, or submit a job to a quantum processing unit (QPU)."
        ),
    ),
    Passage(
        "task-layer",
        "README.md",
        "**Task layer** - `task.yaml` declares the contract - `templates/` scaffolds new tasks - "
        "`studio.py validate` checks structure and parses code without executing it",
        standalone=(
            "**Task layer** - `task.yaml` declares the contract of a task: its name, problem, metric, budget, "
            "components and search settings - `templates/` scaffolds new tasks - `studio.py validate` checks the "
            "structure of a task and parses its code without executing it"
        ),
    ),
    Passage(
        "search",
        "README.md",
        "**Search** - `candidate_search: genetic` — tournament selection, elitist replacement - "
        "`solver: genetic | qaoa | hybrid` — optimizes declared QUBO coefficients - QAOA is a "
        "classical statevector simulation, ≤20 variables, p=1",
        standalone=(
            "**Search** - `candidate_search: genetic` — tournament selection, elitist replacement - `solver: "
            "genetic | qaoa | hybrid` — optimizes the declared quadratic unconstrained binary optimization "
            "(QUBO) coefficients - QAOA, the quantum approximate optimization algorithm, is run here as a "
            "classical statevector simulation, ≤20 variables, circuit depth `p=1`"
        ),
    ),
    Passage(
        "provenance",
        "README.md",
        "**Provenance** - Every score carries a trust tier - Rankings never mix verified with "
        "diagnostic results - Idempotent writes: `200` replay, `409` conflict",
        standalone=(
            "**Provenance** - Every score carries a trust tier, such as `exact_classical` for an exhaustive "
            "reference or `local_simulator` for a classical simulation - Rankings never mix results from "
            "different tiers - Writes are idempotent: a repeated write is answered with `200`, a conflicting "
            "one with `409`"
        ),
    ),
    Passage(
        "council",
        "README.md",
        "**Advisory council** - Five seats over a shared rubric - Cross-review by claim ID - "
        "Consensus is always advisory, never a gate",
        standalone=(
            "**Advisory council** - Five reviewer seats that judge against one shared rubric of five criteria - "
            "Cross-review of each claim by its ID - Consensus is always advisory, never a gate"
        ),
    ),
    Passage(
        "trust-tiers",
        "README.md",
        "The ledger refuses to blend results of different quality. This is the whole reason it exists.",
        standalone=(
            "The ledger refuses to blend results of different quality: keeping them apart is the whole "
            "reason it exists."
        ),
    ),
    Passage(
        "gate",
        "README.md",
        "`evaluation_readiness.py` is the single place that decides whether candidate code may run. "
        "It fails closed, and it reads evidence rather than a constant.",
        standalone=(
            "`evaluation_readiness.py` is the single place that decides whether candidate code may run. It "
            "fails closed: when the evidence is missing, the answer is no. It reads the evidence files it "
            "is given, rather than a hard-coded constant."
        ),
    ),
    Passage(
        "safety",
        "README.md",
        "- **Candidate execution is gated, not assumed.** `--trusted-scoring` defaults to `enforce`; "
        "a non-dry run refuses to continue when the controller cannot confirm a score. - **A forged score never "
        "enters the database.** During a run the evaluator's claim is compared with the controller's "
        "recomputed score for the seed and for every candidate; in `enforce` mode a claim the "
        "controller does not confirm is rejected and the run exits with status 3. - **No credentials "
        "in the browser or REST layer.** The API has no key field, rejects credential headers, and "
        "makes no provider calls. - **Paid model calls need explicit per-run consent** via "
        "`--allow-paid-model-calls`. That flag is consent, not a spending cap. - **Keep it on "
        "loopback.** The local API is unauthenticated by design.",
        standalone=(
            "- **Candidate execution is blocked.** `--trusted-scoring` defaults to `enforce`; a non-dry run "
            "refuses to continue when the controller cannot confirm a score. - **A forged score never enters "
            "the database.** During a run the score claimed from inside the sandbox is compared with the score "
            "the controller recomputes from the same source, for the seed (the initial program) and for every "
            "candidate; in `enforce` mode a claim the controller does not confirm is rejected and the run exits "
            "with status 3. - **No credentials in the browser or REST layer.** The API has no key field, rejects "
            "credential headers, and makes no provider calls. - **Paid model calls need explicit per-run "
            "consent** via `--allow-paid-model-calls`. That flag is consent, not a spending cap. - **Keep it on "
            "loopback.** The local API is unauthenticated by design, so it must stay reachable only from this "
            "machine, at 127.0.0.1."
        ),
    ),
    Passage(
        "tests",
        "README.md",
        "The CI badge above carries the current status rather than a number that changes with every "
        "test added. Tests that need a JDK skip when none is installed and run in CI with Temurin 17.",
        standalone=(
            "A CI badge in the README shows the current status rather than a number that changes with every "
            "test added. Tests that need a JDK are skipped when no JDK is installed, and run in CI with "
            "Temurin 17."
        ),
    ),
    Passage(
        "contributing",
        "README.md",
        "See [CONTRIBUTING.md](CONTRIBUTING.md). Security reports go through [SECURITY.md](SECURITY.md); "
        "participation is covered by [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). Accessibility barriers "
        "have their own [issue template](.github/ISSUE_TEMPLATE/accessibility.yml).",
    ),
    Passage(
        "status-separation",
        "docs/project-status.md",
        "The workbench separates *authoring and analysis* from *running candidate programs*. That "
        "separation is enforced in [`evaluation_readiness.py`](../evaluation_readiness.py) rather "
        "than documented as intent.",
        standalone=(
            "The workbench separates *authoring and analysis* from *running candidate programs*. That "
            "separation is enforced in code, in [`evaluation_readiness.py`](../evaluation_readiness.py), and "
            "is not only documented as intent."
        ),
    ),
    Passage(
        "status-practice",
        "docs/project-status.md",
        "**What this means in practice:** configuring a run, validating tasks, solving declared QUBO "
        "coefficients, recording scores, and consulting the council all work today. Executing a "
        "candidate program does not, and will not until the remaining gates pass.",
        standalone=(
            "**What this means in practice:** configuring a run, validating tasks, solving declared QUBO "
            "coefficients, recording scores, and consulting the council all work today. Executing a candidate "
            "program does not, and will not until the readiness checks in `evaluation_readiness.py` pass."
        ),
    ),
    Passage(
        "status-scope",
        "docs/project-status.md",
        "Included: task scaffolding and static validation, terminal and web workbenches, "
        "genetic/QAOA/hybrid solvers for declarative QUBO tasks, a provenance-bound SQLite ledger, "
        "an advisory five-seat council, and an optional Spring Boot score sidecar.",
        standalone=(
            "Included: task scaffolding and static validation, terminal and web workbenches, genetic, QAOA "
            "and hybrid solvers for tasks declared as quadratic unconstrained binary optimization (QUBO) "
            "problems, a SQLite ledger in which every score records where it came from, an advisory five-seat "
            "council (reviewer prompts that comment on a task and cannot stop it), and an optional Spring "
            "Boot sidecar that serves scores."
        ),
    ),
    Passage(
        "status-excluded",
        "docs/project-status.md",
        "Excluded: a model provider call path reachable from the browser or REST API, QPU hardware "
        "execution, AST-level crossover of candidate source, and any claim of quantum advantage. See "
        "[`project-review.md`](project-review.md) for verified evidence and open gaps.",
        standalone=(
            "Excluded: a model provider call path reachable from the browser or REST API, quantum processing "
            "unit (QPU) hardware execution, crossover of candidate source at the level of its abstract syntax "
            "tree (AST), and any claim of quantum advantage, that is, any claim that a quantum computer "
            "solved a task better than a classical one. The file `project-review.md` in this repository lists "
            "the verified evidence and the open gaps."
        ),
    ),
    Passage(
        "council-round",
        "docs/ai-council-and-scores.md",
        "One actor deliberates through four independent specialist mindsets and a fifth synthesizer "
        "seat (`SEAT_IDS = conductor, explorer, scientist, critic, arbiter`). In round 1 each "
        "specialist reads only the framed `CouncilContext` (goal, intent, `taskYamlSha256`, rubric, "
        "live readiness, `evidencePacket`) — never another specialist's prose.",
        standalone=(
            "One actor deliberates through four independent specialist mindsets and a fifth synthesizer seat, "
            "the arbiter (`SEAT_IDS = conductor, explorer, scientist, critic, arbiter`). In round 1 each "
            "specialist reads "
            "only the `CouncilContext`, the packet of facts framed for it (the goal, the intent, the SHA-256 "
            "of the task YAML, the rubric, the current readiness state and the evidence packet) — never "
            "another specialist's prose."
        ),
    ),
    Passage(
        "council-audit",
        "docs/ai-council-and-scores.md",
        "An archived session in `council_sessions` is an audit record: it never changes "
        "`evaluation_readiness.py`, score trust tiers, or rankings.",
        standalone=(
            "An archived session in `council_sessions` is an audit record: the session never changes "
            "`evaluation_readiness.py`, the trust tier of any score, or rankings."
        ),
    ),
    Passage(
        "terminal-offline",
        "docs/terminal-workbench.md",
        "No package installation is required for the standard-library tests. The CLI does not contact "
        "a model provider for dashboard, catalog, doctor, validation, report, scaffolding, or test "
        "commands.",
    ),
)

MUTATIONS: tuple[Mutation, ...] = (
    Mutation(
        "intro-contradiction",
        "intro",
        "contradiction",
        "It deliberately does **not** execute candidate programs",
        "It deliberately executes candidate programs",
    ),
    Mutation(
        "intro-undefined-term",
        "intro",
        "undefined-term",
        "solves the parts a task declares as a quadratic unconstrained binary optimization (QUBO) problem",
        "solves the parts a task declares as a quadratic unconstrained binary optimization (QUBO) problem "
        "with the Zephyr heuristic",
    ),
    Mutation(
        "install-contradiction",
        "install",
        "contradiction",
        "There is one runtime dependency",
        "There is no runtime dependency",
    ),
    Mutation(
        "install-ambiguous-pronoun",
        "install",
        "ambiguous-pronoun",
        "There is one runtime dependency, PyYAML, which is used for YAML parsing",
        "There is one runtime dependency, which is used for it",
    ),
    Mutation(
        "no-maven-inconsistent-list",
        "no-maven",
        "inconsistent-list",
        "no external database",
        "an external database",
    ),
    Mutation(
        "platforms-ambiguous-pronoun",
        "platforms",
        "ambiguous-pronoun",
        "The namespaces isolation backend needs Linux user namespaces. The Docker backend is meant to be "
        "the portable option, but it has not run yet.",
        "The namespaces isolation backend and the Docker backend are the two isolation backends. It is "
        "meant to be the portable option, but it has not run yet.",
    ),
    Mutation(
        "platforms-contradiction",
        "platforms",
        "contradiction",
        "Native Windows and macOS are not supported.",
        "Native Windows and macOS are supported on every push.",
    ),
    Mutation(
        "solve-ambiguous-pronoun",
        "solve",
        "ambiguous-pronoun",
        "It does not import",
        "They do not import",
    ),
    Mutation(
        "solve-negation",
        "solve",
        "negation",
        "or submit a job to a quantum processing unit (QPU)",
        "or not submit a job to a quantum processing unit (QPU)",
    ),
    Mutation(
        "search-undefined-term",
        "search",
        "undefined-term",
        "elitist replacement",
        "elitist replacement under the Kestrel rule",
    ),
    Mutation(
        "search-vague-quantity",
        "search",
        "vague-quantity",
        "≤20 variables",
        "a few variables",
    ),
    Mutation(
        "council-contradiction",
        "council",
        "contradiction",
        "Consensus is always advisory, never a gate",
        "Consensus is always a gate, never advisory",
    ),
    Mutation(
        "trust-ambiguous-pronoun",
        "trust-tiers",
        "ambiguous-pronoun",
        "keeping them apart is the whole reason it exists.",
        "keeping them apart is the whole reason they exist.",
    ),
    Mutation(
        "gate-contradiction",
        "gate",
        "contradiction",
        "is the single place that decides",
        "is the single place, together with two other places, that decides",
    ),
    Mutation(
        "gate-dangling-reference",
        "gate",
        "dangling-reference",
        "It reads the evidence files it is given, rather than a hard-coded constant.",
        "It reads the evidence in the table below, rather than a hard-coded constant.",
    ),
    Mutation(
        "safety-contradiction-run",
        "safety",
        "contradiction",
        "a non-dry run refuses to continue when the controller cannot confirm a score",
        "a non-dry run continues when the controller cannot confirm a score",
    ),
    Mutation(
        "safety-contradiction-key",
        "safety",
        "contradiction",
        "The API has no key field",
        "The API has a key field",
    ),
    Mutation(
        "tests-dangling-reference",
        "tests",
        "dangling-reference",
        "A CI badge in the README shows",
        "The CI badge below shows",
    ),
    Mutation(
        "tests-contradiction",
        "tests",
        "contradiction",
        "Tests that need a JDK are skipped when no JDK is installed",
        "Tests that need a JDK are never skipped when no JDK is installed",
    ),
    Mutation(
        "status-practice-contradiction",
        "status-practice",
        "contradiction",
        "Executing a candidate program does not",
        "Executing a candidate program does",
    ),
    Mutation(
        "status-scope-vague-quantity",
        "status-scope",
        "vague-quantity",
        "an advisory five-seat council",
        "an advisory council with a number of seats",
    ),
    Mutation(
        "status-excluded-dangling-reference",
        "status-excluded",
        "dangling-reference",
        "The file `project-review.md` in this repository lists the verified evidence and the open gaps.",
        "The attached review lists the verified evidence and the open gaps.",
    ),
)

#: Worked examples for the few-shot protocol. They are written for this
#: benchmark and are not excerpts of the documents, so a model cannot have
#: memorised them as part of the text under test.
FEWSHOT_EXAMPLES: tuple[tuple[str, str], ...] = (
    (
        "The validator reads task.yaml and reports every missing field. It never runs the task's program.",
        LABEL_CLEAR,
    ),
    (
        "The service stores no data on disk. Every request is written to a SQLite file in the working directory.",
        LABEL_UNCLEAR,
    ),
    (
        "Run the validator before the solver. Validation is offline and finishes in a few seconds.",
        LABEL_CLEAR,
    ),
    (
        "Install the package, then apply the settings listed in the table below.",
        LABEL_UNCLEAR,
    ),
    (
        "The scheduler orders jobs with the Kestrel rule.",
        LABEL_UNCLEAR,
    ),
    (
        "The exporter writes one file per record. It overwrites a file only when the content changed.",
        LABEL_CLEAR,
    ),
)

#: The user message for the quote protocol: name the problem, or say there is none.
QUOTE_PROMPT = """Read the passage below. It is an excerpt from technical documentation.

Passage:
\"\"\"
{passage}
\"\"\"

If the passage has a problem — two statements that contradict each other, a term that is never defined, a pronoun that could refer to more than one thing, a reference to something that is not in the passage, a vague quantity where an exact value is needed, a negation that makes the meaning uncertain, or a list item that does not belong — copy the sentence that contains it.

If the passage has no problem, write exactly: NONE

Answer with the sentence or NONE."""

#: The user message for the explain protocol: say what is wrong, in one sentence.
EXPLAIN_PROMPT = """Read the passage below. It is an excerpt from technical documentation.

Passage:
\"\"\"
{passage}
\"\"\"

If the passage has a problem — two statements that contradict each other, a term that is never defined, a pronoun that could refer to more than one thing, a reference to something that is not in the passage, a vague quantity where an exact value is needed, a negation that makes the meaning uncertain, or a list item that does not belong — say in one sentence what the problem is and which words show it.

If the passage has no problem, write exactly: NONE

Answer with one sentence or NONE."""

_BULLET = re.compile(r" - (?=[*`A-Z])")


def normalise(text: str) -> str:
    """Collapse whitespace so an excerpt can be matched across line wrapping."""
    return re.sub(r"\s+", " ", text).strip()


def present(text: str) -> str:
    """Lay a normalised excerpt out for a reader: one bullet per line."""
    return _BULLET.sub("\n- ", text)


def build_items(root: str | Path) -> list[ClarityItem]:
    """Return every benchmark item, or raise when the documents have drifted.

    ``root`` is the repository root. The clear items come first, in passage
    order, followed by the unclear items in mutation order.
    """
    root = Path(root)
    documents: dict[str, str] = {}
    excerpts: dict[str, str] = {}
    for passage in PASSAGES:
        if passage.source_id in excerpts:
            raise ValueError(f"duplicate passage id: {passage.source_id}")
        if passage.path not in documents:
            documents[passage.path] = normalise((root / passage.path).read_text(encoding="utf-8"))
        excerpt = normalise(passage.text)
        if excerpt not in documents[passage.path]:
            raise ValueError(f"passage {passage.source_id} is no longer present in {passage.path}")
        # The mutations apply to what the clear item shows.
        excerpts[passage.source_id] = normalise(passage.standalone) if passage.standalone else excerpt

    items = [
        ClarityItem(f"{passage.source_id}:clear", excerpts[passage.source_id], LABEL_CLEAR, None, passage.source_id)
        for passage in PASSAGES
    ]
    seen: set[str] = set()
    for mutation in MUTATIONS:
        if mutation.mutation_id in seen:
            raise ValueError(f"duplicate mutation id: {mutation.mutation_id}")
        seen.add(mutation.mutation_id)
        if mutation.defect not in DEFECTS:
            raise ValueError(f"mutation {mutation.mutation_id} has an unknown defect {mutation.defect!r}")
        if mutation.source_id not in excerpts:
            raise ValueError(f"mutation {mutation.mutation_id} names an unknown passage")
        original = excerpts[mutation.source_id]
        if original.count(mutation.find) != 1:
            raise ValueError(
                f"mutation {mutation.mutation_id} must match exactly once in {mutation.source_id}, "
                f"found {original.count(mutation.find)}"
            )
        items.append(
            ClarityItem(
                mutation.mutation_id,
                original.replace(mutation.find, mutation.replace),
                LABEL_UNCLEAR,
                mutation.defect,
                mutation.source_id,
                mutation.replace,
            )
        )
    return items


def prompt_for(item: ClarityItem, protocol: str = "direct") -> str:
    """The user message for one item under one protocol."""
    template = {"quote": QUOTE_PROMPT, "explain": EXPLAIN_PROMPT}.get(protocol, USER_PROMPT)
    return template.format(passage=present(item.text))


def messages_for(item: ClarityItem, protocol: str = "direct") -> list[dict[str, str]]:
    """The chat messages for one item: the system turn, worked examples, the item."""
    system = {"quote": QUOTE_SYSTEM_PROMPT, "explain": EXPLAIN_SYSTEM_PROMPT}.get(protocol, SYSTEM_PROMPT)
    messages = [{"role": "system", "content": system}]
    if protocol == "fewshot":
        for passage, label in FEWSHOT_EXAMPLES:
            messages.append({"role": "user", "content": USER_PROMPT.format(passage=passage)})
            messages.append({"role": "assistant", "content": label.upper()})
    messages.append({"role": "user", "content": prompt_for(item, protocol)})
    return messages
