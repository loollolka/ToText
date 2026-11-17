from vtekst.engine import plan_attempts


def test_plenty_of_video_memory_uses_full_format_first():
    assert plan_attempts("accurate", True, 7500) == [
        ("cuda", "float16"), ("cuda", "int8_float16"), ("cpu", "int8"),
    ]


def test_tight_video_memory_uses_compact_format():
    # другие программы заняли половину 8-гигабайтной карты
    assert plan_attempts("accurate", True, 4100) == [("cuda", "int8_float16"), ("cpu", "int8")]
    assert plan_attempts("fast", True, 2000) == [("cuda", "int8_float16"), ("cpu", "int8")]


def test_busy_video_card_falls_back_to_processor():
    assert plan_attempts("accurate", True, 1500) == [("cpu", "int8")]


def test_unknown_free_memory_takes_the_safe_format():
    assert plan_attempts("accurate", True, None) == [("cuda", "int8_float16"), ("cpu", "int8")]


def test_no_video_card():
    assert plan_attempts("fast", False, None) == [("cpu", "int8")]


def test_batch_size_follows_free_video_memory():
    from vtekst.engine import batch_size_for

    assert batch_size_for("accurate", "cuda", 6000) == 8
    assert batch_size_for("accurate", "cuda", 2000) == 3
    assert batch_size_for("accurate", "cuda", 900) == 1  # тесно, но по одному куску
    assert batch_size_for("fast", "cuda", 2000) == 8
    assert batch_size_for("accurate", "cuda", None) == 2
    assert batch_size_for("accurate", "cpu", None) == 4
