"""Deterministic question intent selection for the RepoAtlas assistant.

The intent never calls a model. It chooses a small set of retrieval and
structural-context hints so the same question produces the same evidence plan.
"""

from __future__ import annotations

from dataclasses import dataclass

_INTENTS = {
    "coverage": (
        "coverage report",
        "runtime coverage",
        "uncovered lines",
        "coverage evidence",
        "coverage current",
        "stale coverage",
        "no runtime coverage",
        "line coverage",
    ),
    "test_impact": (
        "which tests",
        "test impact",
        "tests should",
        "run after",
        "test coverage",
        "affected tests",
        "uncovered",
        "tests exercise",
        "tests could",
    ),
    "call_graph": (
        "who calls",
        "caller",
        "callee",
        "call graph",
        "calls this",
        "called by",
        "invokes",
        "invoked by",
        "function call",
    ),
    "change_impact": (
        "what could break",
        "what breaks",
        "impact",
        "affect",
        "dependent",
        "dependencies",
        "change this",
        "modify this",
    ),
    "authentication_flow": (
        "auth",
        "authentication",
        "login",
        "logout",
        "token",
        "session",
        "oauth",
        "jwt",
        "password",
    ),
    "api_endpoint_flow": (
        "endpoint",
        "route",
        "router",
        "handler",
        "controller",
        "request lifecycle",
        "request flow",
        "http",
    ),
    "dependency_analysis": (
        "import",
        "depends",
        "dependency",
        "module",
        "uses",
    ),
    "bug_investigation": (
        "bug",
        "error",
        "exception",
        "crash",
        "failing",
        "failure",
        "traceback",
    ),
    "architecture": (
        "architecture",
        "structure",
        "component",
        "overview",
        "diagram",
    ),
    "onboarding": (
        "onboard",
        "new developer",
        "getting started",
        "start working",
        "understand the project",
        "codebase",
    ),
    "explain_function": (
        "function",
        "method",
        "class",
        "what does",
        "how does",
    ),
}

_FOLLOW_UP_MARKERS = (
    "it",
    "its",
    "that",
    "this",
    "these",
    "those",
    "they",
    "them",
    "their",
    "which",
    "what about",
    "and ",
    "also ",
    "then ",
)


@dataclass(frozen=True, slots=True)
class QuestionIntent:
    name: str
    reason: str
    include_graph: bool
    graph_mode: str


def _last_user_message(history: list[dict[str, str]]) -> str | None:
    for turn in reversed(history):
        if turn.get("role") == "user" and turn.get("content"):
            return turn["content"]
    return None


def _is_follow_up(question: str) -> bool:
    folded = f" {question.strip().casefold()} "
    return any(marker in folded for marker in _FOLLOW_UP_MARKERS) or len(question) < 55


def classify_question(
    question: str, history: list[dict[str, str]] | None = None
) -> QuestionIntent:
    folded = question.casefold()
    for name, triggers in _INTENTS.items():
        if any(trigger in folded for trigger in triggers):
            graph_modes = {
                "coverage": ("none", False),
                "test_impact": ("none", False),
                "call_graph": ("statistics", True),
                "change_impact": ("incoming", True),
                "dependency_analysis": ("both", True),
                "architecture": ("statistics", True),
                "onboarding": ("statistics", True),
                "authentication_flow": ("both", True),
                "api_endpoint_flow": ("both", True),
            }
            mode, include_graph = graph_modes.get(name, ("none", False))
            return QuestionIntent(
                name=name,
                reason=f"matched intent terms for {name.replace('_', ' ')}",
                include_graph=include_graph,
                graph_mode=mode,
            )

    if history and _is_follow_up(question):
        return QuestionIntent(
            name="follow_up",
            reason="short/contextual follow-up; prior user turn informs retrieval",
            include_graph=True,
            graph_mode="both",
        )

    return QuestionIntent(
        name="general",
        reason="no specialised intent matched; using broad repository retrieval",
        include_graph=False,
        graph_mode="none",
    )


def retrieval_question(
    question: str, history: list[dict[str, str]] | None = None
) -> str:
    """Use the prior user turn only for short/contextual follow-ups."""
    prior = _last_user_message(history or [])
    if prior and _is_follow_up(question):
        combined = f"{prior} {question}".strip()
        return combined[:500]
    return question


def intent_limitations(intent: QuestionIntent) -> list[str]:
    limitations = [
        "Answers use static analysis and retrieved evidence; runtime behaviour may differ.",
        "A valid citation shows which source was used; it does not prove every sentence.",
    ]
    if intent.name == "change_impact":
        limitations.append(
            "Only direct inbound dependencies are shown; transitive impact analysis is not implemented."
        )
    if intent.name in {"architecture", "onboarding"}:
        limitations.append(
            "Non-code documentation is not content-indexed; architecture answers use code and graph facts."
        )
    if intent.name in {"dependency_analysis", "change_impact"}:
        limitations.append(
            "Import edges are static declarations, not verified runtime calls."
        )
    if intent.name in {"call_graph", "change_impact"}:
        limitations.append(
            "Function call facts are static and exclude unresolved, dynamic and external calls."
        )
    if intent.name in {"test_impact", "change_impact"}:
        limitations.append(
            "Test relationships are potential static coverage, not runtime execution or guaranteed failures."
        )
    if intent.name in {"coverage", "change_impact", "test_impact"}:
        limitations.append(
            "Aggregate coverage evidence does not identify which individual test executed a function, and line coverage does not prove assertion or behavioural correctness."
        )
    return limitations
