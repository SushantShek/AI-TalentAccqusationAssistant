"""Match resume claims to topic-sheet topics (design doc section 7, merge step 1).

The design calls for embedding similarity (pgvector) with a conservative threshold. The
prototype ships a lexical token-overlap matcher that needs no model or database; the
:class:`EmbeddingTopicMatcher` is the hook for the pgvector-backed matcher: give it an
embedding function and the planner uses it unchanged.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from typing import Protocol

from interview_agent.core.models import ResumeClaim, Topic

DEFAULT_MATCH_THRESHOLD = 0.18

_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "the",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "at",
        "by",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "into",
        "over",
        "under",
        "using",
        "used",
        "use",
        "via",
        "per",
        "or",
        "not",
        "but",
        "also",
        "than",
        "then",
        "so",
        "such",
        "which",
        "who",
        "whom",
        "whose",
        "where",
        "when",
        "while",
        "will",
        "would",
        "can",
        "could",
        "should",
        "may",
        "might",
        "must",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "doing",
        "done",
        "i",
        "we",
        "you",
        "he",
        "she",
        "they",
        "them",
        "our",
        "your",
        "their",
        "my",
        "me",
        "us",
        "about",
        "across",
        "after",
        "before",
        "between",
        "during",
        "through",
        "within",
        "without",
        "up",
        "down",
        "out",
        "off",
    ]
)

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#.]*")

# Light synonym folding so "k8s" matches "kubernetes" and "aws" matches "cloud".
_SYNONYMS: dict[str, str] = {
    "k8s": "kubernetes",
    "postgres": "postgresql",
    "pg": "postgresql",
    "js": "javascript",
    "ts": "typescript",
    "ci/cd": "cicd",
    "ci": "cicd",
    "cd": "cicd",
    "ml": "machine-learning",
    "aws": "cloud",
    "gcp": "cloud",
    "azure": "cloud",
    "microservice": "microservices",
    "queue": "queues",
    "cache": "caching",
    "consistent": "consistency",
    "partition": "partitioning",
    "partitioned": "partitioning",
    "idempotent": "idempotency",
    "test": "testing",
    "tests": "testing",
    "tested": "testing",
    "distributed": "distributed",
    "concurrent": "concurrency",
    "garbage": "gc",
    "jvm": "java",
}


def _stem(token: str) -> str:
    """Very small suffix stripper; good enough for overlap matching of technical terms."""
    token = _SYNONYMS.get(token, token)
    for suffix in ("ations", "ation", "ings", "ing", "ers", "ies", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 4:
            return token[: -len(suffix)]
    return token


def tokenize(text: str) -> set[str]:
    tokens = _TOKEN_RE.findall(text.lower())
    out: set[str] = set()
    for tok in tokens:
        tok = tok.strip(".")
        if not tok or tok in _STOPWORDS or (len(tok) < 2 and not tok.isdigit()):
            continue
        out.add(_stem(tok))
    return out


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / len(a | b)


class TopicMatcher(Protocol):
    """Similarity in [0, 1] between a resume claim and a topic; the planner thresholds it."""

    def score(self, claim: ResumeClaim, topic: Topic) -> float: ...


def topic_text(topic: Topic) -> str:
    parts = [topic.name, *topic.subtopics]
    return " ".join(parts)


def claim_text(claim: ResumeClaim) -> str:
    return " ".join([claim.text, *claim.technologies])


class LexicalTopicMatcher:
    """Token-overlap matcher.

    Score is the larger of (a) Jaccard similarity between the claim tokens (text plus
    technologies) and the topic tokens (name plus subtopics), and (b) a containment score:
    the share of topic tokens that appear in the claim, which rewards a claim that names
    the topic exactly even when the claim is long. Technologies count double because they
    are the most reliable signal in a resume.
    """

    def __init__(self, *, containment_weight: float = 0.75) -> None:
        self._containment_weight = containment_weight

    def score(self, claim: ResumeClaim, topic: Topic) -> float:
        topic_tokens = tokenize(topic_text(topic))
        claim_tokens = tokenize(claim.text)
        tech_tokens = tokenize(" ".join(claim.technologies))
        all_claim = claim_tokens | tech_tokens
        if not topic_tokens or not all_claim:
            return 0.0
        jac = jaccard(all_claim, topic_tokens)
        containment = len(topic_tokens & all_claim) / len(topic_tokens)
        tech_hit = 1.0 if tech_tokens & topic_tokens else 0.0
        score = max(jac, self._containment_weight * containment, 0.5 * tech_hit)
        # A single-token topic name hit (e.g. "Kafka") is a strong match on its own.
        name_tokens = tokenize(topic.name)
        if name_tokens and name_tokens <= all_claim:
            score = max(score, 0.9)
        return round(min(1.0, score), 4)


EmbedFn = Callable[[str], Sequence[float]]


class EmbeddingTopicMatcher:
    """Hook for the embedding-based matcher (pgvector in production).

    ``embed`` maps text to a vector; the score is cosine similarity rescaled to [0, 1].
    Embeddings are memoised per text so a plan generation embeds each topic once.
    """

    def __init__(self, embed: EmbedFn) -> None:
        self._embed = embed
        self._cache: dict[str, Sequence[float]] = {}

    def _vector(self, text: str) -> Sequence[float]:
        if text not in self._cache:
            self._cache[text] = self._embed(text)
        return self._cache[text]

    def score(self, claim: ResumeClaim, topic: Topic) -> float:
        a = self._vector(claim_text(claim))
        b = self._vector(topic_text(topic))
        return round(cosine_to_unit(a, b), 4)


def cosine_to_unit(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    cos = dot / (na * nb)
    return max(0.0, min(1.0, (cos + 1.0) / 2.0))
