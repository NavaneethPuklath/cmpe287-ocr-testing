"""Edit-distance kernels (NumPy-vectorised Levenshtein).

Row recurrence: new[j] = min(prev[j]+1, prev[j-1]+cost, new[j-1]+1). The last
term depends on the same row; writing t[j] = min(prev[j]+1, prev[j-1]+cost) gives
new[j] = min_k<=j (t[k] + j - k) = j + cummin(t[k] - k), which vectorises.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np


def _encode(a: Sequence, b: Sequence) -> tuple[np.ndarray, np.ndarray]:
    vocab: dict = {}
    ea = np.array([vocab.setdefault(x, len(vocab)) for x in a], dtype=np.int64)
    eb = np.array([vocab.setdefault(x, len(vocab)) for x in b], dtype=np.int64)
    return ea, eb


def levenshtein(a: Sequence, b: Sequence) -> int:
    """Edit distance between two sequences (strings or token lists)."""
    if len(a) == 0:
        return len(b)
    if len(b) == 0:
        return len(a)
    ea, eb = _encode(a, b)
    n = len(eb)
    idx = np.arange(n + 1, dtype=np.int64)
    prev = idx.copy()
    for i in range(1, len(ea) + 1):
        cost = (eb != ea[i - 1]).astype(np.int64)
        t = np.empty(n + 1, dtype=np.int64)
        t[0] = i
        t[1:] = np.minimum(prev[1:] + 1, prev[:-1] + cost)
        prev = idx + np.minimum.accumulate(t - idx)
    return int(prev[-1])


def semiglobal(pattern: Sequence, text: Sequence) -> tuple[int, int]:
    """Best edit distance of ``pattern`` against any substring of ``text``.
    Returns (distance, end_index_exclusive)."""
    m, n = len(pattern), len(text)
    if m == 0:
        return 0, 0
    if n == 0:
        return m, 0
    ep, et = _encode(pattern, text)
    idx = np.arange(n + 1, dtype=np.int64)
    prev = np.zeros(n + 1, dtype=np.int64)          # free start anywhere in text
    for i in range(1, m + 1):
        cost = (et != ep[i - 1]).astype(np.int64)
        t = np.empty(n + 1, dtype=np.int64)
        t[0] = i
        t[1:] = np.minimum(prev[1:] + 1, prev[:-1] + cost)
        prev = idx + np.minimum.accumulate(t - idx)
    end = int(np.argmin(prev))
    return int(prev[end]), end


def find_best_window(pattern: str, text: str) -> tuple[int, int, int]:
    """(distance, start, end) of the best approximate occurrence of pattern in text."""
    dist, end = semiglobal(pattern, text)
    if not pattern or not text:
        return dist, end, end
    # run again on reversed strings, restricted to text[:end], to locate the start
    _d2, rend = semiglobal(pattern[::-1], text[:end][::-1])
    start = end - rend
    return dist, start, end


@dataclass
class Alignment:
    substitutions: int
    deletions: int       # in reference, missing from hypothesis
    insertions: int      # extra in hypothesis
    hits: int
    ops: list[tuple[str, str | None, str | None]]   # (op, ref_token, hyp_token)

    @property
    def distance(self) -> int:
        return self.substitutions + self.deletions + self.insertions


def align(ref: Sequence[str], hyp: Sequence[str]) -> Alignment:
    """Full alignment with back-trace (used at word level)."""
    m, n = len(ref), len(hyp)
    er, eh = _encode(ref, hyp)
    d = np.zeros((m + 1, n + 1), dtype=np.int32)
    d[:, 0] = np.arange(m + 1)
    d[0, :] = np.arange(n + 1)
    idx = np.arange(n + 1, dtype=np.int64)
    for i in range(1, m + 1):
        cost = (eh != er[i - 1]).astype(np.int64)
        t = np.empty(n + 1, dtype=np.int64)
        t[0] = i
        t[1:] = np.minimum(d[i - 1, 1:] + 1, d[i - 1, :-1] + cost)
        d[i] = idx + np.minimum.accumulate(t - idx)
    i, j = m, n
    ops: list = []
    s = de = ins = hits = 0
    while i > 0 or j > 0:
        if i > 0 and j > 0 and d[i, j] == d[i - 1, j - 1] + (er[i - 1] != eh[j - 1]):
            if er[i - 1] == eh[j - 1]:
                ops.append(("equal", ref[i - 1], hyp[j - 1]))
                hits += 1
            else:
                ops.append(("substitute", ref[i - 1], hyp[j - 1]))
                s += 1
            i, j = i - 1, j - 1
        elif i > 0 and d[i, j] == d[i - 1, j] + 1:
            ops.append(("delete", ref[i - 1], None))
            de += 1
            i -= 1
        else:
            ops.append(("insert", None, hyp[j - 1]))
            ins += 1
            j -= 1
    ops.reverse()
    return Alignment(s, de, ins, hits, ops)
