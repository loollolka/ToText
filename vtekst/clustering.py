"""Группировка кусочков речи по голосу — сердце разделения по говорящим.

На входе «кусочки»: короткие отрезки, на каждом из которых говорит один человек,
и голосовой отпечаток каждого. На выходе — какой кусочек какому человеку
принадлежит.

Идея: самые похожие кусочки объединяются первыми. Объединённая группа длиннее,
её отпечаток надёжнее, поэтому чем больше группа, тем строже порог похожести.
Короткие остатки в конце уходят к самому похожему говорящему.

Чистые функции без звука и моделей — их проверяют тесты.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Fragment:
    """Кусочек речи одного человека."""

    id: int
    duration: float  # сколько секунд звука ушло на отпечаток
    vector: np.ndarray | None  # отпечаток единичной длины; None — звука слишком мало


@dataclass(frozen=True)
class Params:
    # Порог похожести зависит от длины меньшего из двух кусков: короткий кусок
    # даёт шумный отпечаток, и тот же человек на нём похож на себя слабее.
    sim_long: float = 0.65
    sim_short: float = 0.50
    long_s: float = 8.0
    short_s: float = 2.0
    # Остаток короче этого считается обрывком и уходит к самому похожему
    # говорящему...
    absorb_below: float = 4.0
    # ...кроме случая, когда он ни на кого не похож: тогда это отдельный человек,
    # сказавший одну фразу.
    keep_new_sim: float = 0.30
    keep_new_s: float = 2.5


class _State:
    """Группы в ходе объединения. Матрица похожести обновляется по одной строке."""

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
        """Объединяет две группы; меньшая вливается в большую."""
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
    """floor — меньше стольких групп не оставлять (число говорящих задано вручную)."""
    # 1. Объединяем самые похожие пары, пока похожесть выше порога.
    # «allowed» — похожести, прошедшие порог; после каждого объединения
    # пересчитывается только строка новой группы.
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

    # 2. Короткие остатки отдаём самому похожему говорящему. В длинной записи
    # «коротким» считается и то, что меньше 3% всей речи: на настоящих
    # совещаниях так выглядят смех, междометия и перебивания.
    limit = max(p.absorb_below, 0.03 * float(state.duration[state.alive].sum()))
    while state.count > floor:
        moved = False
        for k in (int(k) for k in np.argsort(state.duration) if state.alive[k]):
            if state.duration[k] >= limit:
                break
            target = int(np.argmax(state.sims[k]))
            distinct = state.sims[k, target] < p.keep_new_sim
            if auto and distinct and state.duration[k] >= p.keep_new_s:
                continue  # ни на кого не похож — отдельный человек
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
    """Возвращает: номер кусочка → номер говорящего (0 — кто говорил больше всех).

    num_speakers=None — число говорящих определяется само. Кусочки без отпечатка
    в ответ не попадают: их пристраивают по соседству во времени.
    """
    usable = [f for f in fragments if f.vector is not None]
    if not usable:
        return {}

    state = _State(usable)
    if num_speakers is None:
        _run(state, params, floor=1, auto=True)
    else:
        _run(state, params, floor=num_speakers, auto=False)
        # Групп осталось больше, чем людей. Если есть явно похожая пара — это
        # один человек; иначе самая маленькая группа уходит к ближайшей.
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
