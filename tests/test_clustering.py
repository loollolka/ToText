import numpy as np

from vtekst.clustering import Fragment, group_fragments

DIM = 64


def voice(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=DIM)
    return v / np.linalg.norm(v)


def sample(base: np.ndarray, noise: float, rng: np.random.Generator) -> np.ndarray:
    v = base + rng.normal(scale=noise / np.sqrt(DIM), size=DIM)
    return v / np.linalg.norm(v)


def fragments_for(voices, per_voice=12, noise=0.5, duration=5.0, seed=0):
    rng = np.random.default_rng(seed)
    items, owner = [], {}
    for index, base in enumerate(voices):
        for _ in range(per_voice):
            fid = len(items)
            items.append(Fragment(fid, duration, sample(base, noise, rng)))
            owner[fid] = index
    return items, owner


def speakers_per_owner(mapping, owner):
    seen = {}
    for fid, speaker in mapping.items():
        seen.setdefault(owner[fid], set()).add(speaker)
    return seen


def test_finds_the_number_of_speakers():
    for count in (1, 2, 3, 5):
        items, owner = fragments_for([voice(i) for i in range(count)])
        mapping = group_fragments(items)
        assert len(set(mapping.values())) == count
        # every real person ended up in exactly one group
        assert all(len(s) == 1 for s in speakers_per_owner(mapping, owner).values())


def test_fixed_count_is_respected():
    items, _ = fragments_for([voice(i) for i in range(4)])
    for wanted in (2, 3, 4):
        assert len(set(group_fragments(items, wanted).values())) == wanted


def test_fixed_count_never_exceeds_available_fragments():
    items, _ = fragments_for([voice(1)], per_voice=2)
    assert len(set(group_fragments(items, 5).values())) <= 2


def test_short_noisy_scrap_joins_nearest_speaker():
    items, owner = fragments_for([voice(1), voice(2)])
    rng = np.random.default_rng(5)
    scrap = Fragment(len(items), 1.0, sample(voice(1), 1.2, rng))
    mapping = group_fragments(items + [scrap])
    assert len(set(mapping.values())) == 2
    assert mapping[scrap.id] == mapping[0]


def test_distinct_short_phrase_stays_a_separate_speaker():
    items, _ = fragments_for([voice(1), voice(2)], per_voice=6)
    guest = Fragment(len(items), 3.0, voice(99))
    mapping = group_fragments(items + [guest])
    assert len(set(mapping.values())) == 3


def test_scraps_in_a_long_recording_are_absorbed():
    # 3% of all speech: in a long recording, scraps of ten seconds are noise.
    items, _ = fragments_for([voice(1), voice(2)], per_voice=60, duration=10.0)
    rng = np.random.default_rng(3)
    odd = [Fragment(len(items) + k, 10.0, sample(voice(1 + k % 2), 1.6, rng)) for k in range(4)]
    assert len(set(group_fragments(items + odd).values())) == 2


def test_fragments_without_vector_are_left_out():
    items, _ = fragments_for([voice(1)], per_voice=3)
    blank = Fragment(100, 0.3, None)
    mapping = group_fragments(items + [blank])
    assert 100 not in mapping and len(mapping) == 3


def test_empty_input():
    assert group_fragments([]) == {}
    assert group_fragments([Fragment(0, 1.0, None)]) == {}


def test_speaker_zero_spoke_the_most():
    quiet, loud = fragments_for([voice(1)], per_voice=2)[0], fragments_for([voice(2)], per_voice=9, seed=1)[0]
    for offset, fragment in enumerate(loud):
        fragment.id = 100 + offset
    mapping = group_fragments(quiet + loud)
    assert mapping[100] == 0 and mapping[0] == 1
