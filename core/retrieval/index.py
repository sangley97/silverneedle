"""A BM25 index over the chunks of one folder, and top-k search. Pure Python, no dependency, no network.

Words are compared without accents and in lower case (core.guide.run.plain_text), so "đổi" and "doi" match.
Common Vietnamese and English function words are not indexed. A search returns at most k chunks that share at
least one word with the question. An absolute score threshold is not used: the idf of a word depends on the size
of the folder, so a one-file skill would never pass it. Whether a chunk answers the question is decided later, by
the answerer and the reviewer, and not here.
"""

from __future__ import annotations

import math
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from core.guide.run import plain_text
from core.retrieval.chunk import Chunk, chunk_lines

MAX_FILE_BYTES = 200_000
SKIP_DIRS = {".git", "node_modules", "__pycache__"}
K1 = 1.2
B = 0.75
MIN_SCORE = 0.0  # a chunk must score above this, so at least one word of the question is in it
# A version number such as "1.4.0" is one word. A single digit is kept too: "1.4.0" must not vanish.
_WORD_RE = re.compile(r"[a-z0-9]+(?:\.[a-z0-9]+)+|[a-z0-9]+")
STOPWORDS = frozenset(
    "la va co cua cac mot duoc khong nay thi de voi trong cho tu khi nao gi the nen hay bi da se nhung o ra ve "
    "theo tai nhu vi neu do bang sao bao nhieu nhe a an for the and or of to in is are be do does it this that "
    "what how can on if with by as at an".split()
)


def tokens(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall(plain_text(text)) if (len(w) > 1 or w.isdigit()) and w not in STOPWORDS]


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


class Index:
    def __init__(self, chunks: list[Chunk]) -> None:
        self.chunks = chunks
        self._tf = [Counter(tokens(c.text)) for c in chunks]
        self._length = [sum(tf.values()) for tf in self._tf]
        self._average = (sum(self._length) / len(self._length)) if self._length else 1.0
        self._postings: dict[str, list[int]] = defaultdict(list)
        for index, tf in enumerate(self._tf):
            for term in tf:
                self._postings[term].append(index)

    def __len__(self) -> int:
        return len(self.chunks)

    def search(self, query: str, k: int = 3, min_score: float = MIN_SCORE) -> list[Hit]:
        if k < 1:
            raise ValueError("k must be at least 1")
        scores: dict[int, float] = defaultdict(float)
        total = len(self.chunks)
        for term in set(tokens(query)):
            postings = self._postings.get(term)
            if not postings:
                continue
            df = len(postings)
            idf = math.log(1 + (total - df + 0.5) / (df + 0.5))
            for index in postings:
                freq = self._tf[index][term]
                norm = K1 * (1 - B + B * self._length[index] / self._average)
                scores[index] += idf * freq * (K1 + 1) / (freq + norm)
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        return [Hit(self.chunks[i], score) for i, score in ranked[:k] if score > min_score]


def folder_chunks(root: Path) -> list[Chunk]:
    """Chunks of every text file under root, in path order. Links, binary files and big files are skipped."""
    root = Path(root)
    chunks: list[Chunk] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not (Path(dirpath) / d).is_symlink())
        for name in sorted(filenames):
            full = Path(dirpath) / name
            if full.is_symlink() or not full.is_file() or full.stat().st_size > MAX_FILE_BYTES:
                continue
            data = full.read_bytes()
            if b"\x00" in data[:8000]:
                continue
            lines = data.decode("utf-8", errors="replace").splitlines()
            chunks.extend(chunk_lines(full.relative_to(root).as_posix(), lines))
    return chunks


def build_index(root: Path) -> Index:
    return Index(folder_chunks(root))


def retrieve(root: Path, question: str, k: int = 3) -> list[Hit]:
    """The top k chunks of the folder for one question. An empty list when nothing matches."""
    return build_index(root).search(question, k=k)
