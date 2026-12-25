"""Groups pieces of speech by voice: the heart of telling the speakers apart.

The input is "pieces": short stretches with one person speaking in each, and the
voiceprint of every piece. The output says which piece belongs to which person.

The idea: the most similar pieces are joined first. A joined group is longer and its
voiceprint is more reliable, so the bigger the group, the stricter the threshold.
At the end, short leftovers go to the most similar speaker.

Pure functions without sound and models: the tests check them.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Fragment:
    """A piece of speech of one person."""

    id: int
    duration: float  # how many seconds of sound went into the voiceprint
    vector: np.ndarray | None  # a voiceprint of unit length; None: not enough sound


@dataclass(frozen=True)
class Params:
    # The similarity threshold depends on the length of the shorter piece: a short piece
    # gives a noisy voiceprint, and the same person looks less like themselves in it.
    sim_long: float = 0.65
    sim_short: float = 0.50
    long_s: float = 8.0
    short_s: float = 2.0
    # A leftover shorter than this counts as a scrap and goes to the most similar
    # speaker...
    absorb_below: float = 4.0
    # ...unless it is like nobody else: then it is a separate person who said
    # a single phrase.
    keep_new_sim: float = 0.30
    keep_new_s: float = 2.5


class _State:
    """The groups while they are being joined. The similarity matrix is updated row by row."""

    def __init__(self, fragments: list[Fragment]):
        self.members = [[f.id] for f in fragments]
        self.duration = np.array([f.duration for f in fragments], dtype=np.float64)
        weights = np.maximum(self.duration, 1e-3)[:, None]
        self.total = np.stack([f.vector for f in fragments]).astype(np.float64) * weights
        self.alive = np.ones(len(fragments), dtype=bool)
        self.unit = self.total / np.maximum(
            np.linalg.norm(self.total, axis=1, keepdims=True), 1e-12
        )
        self.sims = self.unit @ self.unit.T
        np.fill_diagonal(self.sims, -np.inf)

    @property
    def count(self) -> int:
        return int(self.alive.sum())

    def merge_pair(self, i: int, j: int) -> tuple[int, int]:
        """Joins two groups; the smaller one goes into the bigger one."""
        keep, drop = (i, j) if self.duration[i] >= self.duration[j] else (j, i)
        self.members[keep] += self.members[drop]
        self.members[drop] = []
        self.duration[keep] += self.duration[drop]
        self.total[keep] += self.total[drop]
        self.alive[drop] = False
        self.unit[keep] = self.total[keep] / max(np.linalg.norm(self.total[keep]), 1e-12)
        row = self.unit @ self.unit[keep]
        row[~self.alive] = -np.inf
        row[keep] = -np.inf
        self.sims[keep, :] = row
        self.sims[:, keep] = row
        self.sims[drop, :] = -np.inf
        self.sims[:, drop] = -np.inf
        return keep, drop

    def most_similar(self) -> tuple[int, int]:
        i, j = np.unravel_index(int(np.argmax(self.sims)), self.sims.shape)
        return int(i), int(j)


def _threshold(duration: np.ndarray, p: Params) -> np.ndarray:
    part = np.clip((duration - p.short_s) / (p.long_s - p.short_s), 0.0, 1.0)
    return p.sim_short + part * (p.sim_long - p.sim_short)


def _run(state: _State, p: Params, floor: int, auto: bool) -> None:
    """floor: never leave fewer groups than this (the number of speakers was set by hand)."""
    # 1. Join the most similar pairs while the similarity is above the threshold.
    # "allowed" holds the similarities that passed it; after every join only the row
    # of the new group is calculated again.
    shorter = np.minimum.outer(state.duration, state.duration)
    allowed = np.where(state.sims >= _threshold(shorter, p), state.sims, -np.inf)
    while state.count > floor:
        i, j = np.unravel_index(int(np.argmax(allowed)), allowed.shape)
        if not np.isfinite(allowed[i, j]):
            break
        keep, drop = state.merge_pair(int(i), int(j))
        need = _threshold(np.minimum(state.duration, state.duration[keep]), p)
        row = np.where(state.sims[keep] >= need, state.sims[keep], -np.inf)
        allowed[keep, :] = row
        allowed[:, keep] = row
        allowed[drop, :] = -np.inf
        allowed[:, drop] = -np.inf

    # 2. Give the short leftovers to the most similar speaker. In a long recording
    # anything below 3% of all speech counts as short too: this is what laughter,
    # interjections and interruptions look like.
    limit = max(p.absorb_below, 0.03 * float(state.duration[state.alive].sum()))
    while state.count > floor:
        moved = False
        for k in (int(k) for k in np.argsort(state.duration) if state.alive[k]):
            if state.duration[k] >= limit:
                break
            target = int(np.argmax(state.sims[k]))
            distinct = state.sims[k, target] < p.keep_new_sim
            if auto and distinct and state.duration[k] >= p.keep_new_s:
                continue  # like nobody else: a separate person
            state.merge_pair(target, k)
            moved = True
            break
        if not moved:
            break


def group_fragments(
    fragments: list[Fragment],
    num_speakers: int | None = None,
    params: Params = Params(),
) -> dict[int, int]:
    """Returns: index of the piece → number of the speaker (0 is the one who spoke most).

    num_speakers=None: the number of speakers is worked out automatically. Pieces without
    a voiceprint are left out: they are placed later, by their neighbors in time.
    """
    usable = [f for f in fragments if f.vector is not None]
    if not usable:
        return {}

    state = _State(usable)
    if num_speakers is None:
        _run(state, params, floor=1, auto=True)
    else:
        _run(state, params, floor=num_speakers, auto=False)
        # More groups are left than people. If there is a pair that is clearly alike, it is
        # one person; otherwise the smallest group goes to the nearest one.
        while state.count > num_speakers:
            i, j = state.most_similar()
            if state.sims[i, j] < params.sim_short:
                i = min((k for k in range(len(usable)) if state.alive[k]), key=lambda k: state.duration[k])
                j = int(np.argmax(state.sims[i]))
            state.merge_pair(i, j)

    alive = [k for k in range(len(usable)) if state.alive[k]]
    alive.sort(key=lambda k: -state.duration[k])
    mapping: dict[int, int] = {}
    for speaker, k in enumerate(alive):
        for member in state.members[k]:
            mapping[member] = speaker
    return mapping
