from vtekst.fetch import explain, find_links, host_of, is_link, safe_filename, short_link


def test_links_are_recognised():
    assert is_link("https://www.youtube.com/watch?v=jNQXAC9IVRw")
    assert is_link("  https://youtu.be/jNQXAC9IVRw?si=abc  ")
    assert is_link("http://example.com/podcast.mp3")
    assert not is_link("youtube.com/watch?v=1")  # not taken without https://, it may be just text
    assert not is_link("https://localhost")  # not a website
    assert not is_link("Привет, вот видео")
    assert not is_link("file:///C:/video.mp4")


def test_links_found_in_pasted_text():
    text = "смотри https://youtu.be/a1 и ещё\nhttps://www.youtube.com/watch?v=b2 , а это не ссылка"
    assert find_links(text) == ["https://youtu.be/a1", "https://www.youtube.com/watch?v=b2"]
    assert find_links("просто текст") == []


def test_host_and_short_label():
    assert host_of("https://www.youtube.com/watch?v=x") == "youtube.com"
    assert host_of("https://youtu.be/x") == "youtube.com"
    assert host_of("https://m.youtube.com/watch?v=x") == "youtube.com"
    assert host_of("https://vimeo.com/123") == "vimeo.com"
    assert short_link("https://www.youtube.com/watch?v=jNQXAC9IVRw") == "youtube.com/watch?v=jNQXAC9IVRw"


def test_titles_become_safe_file_names():
    assert safe_filename('Интервью: "что дальше?" / часть 2') == "Интервью что дальше часть 2"
    assert safe_filename("...") == "Расшифровка"
    assert safe_filename("CON") == "_CON"
    assert len(safe_filename("а" * 500)) == 120
    assert safe_filename("Лекция №5. ") == "Лекция №5"


def test_errors_are_explained_in_plain_words():
    assert "закрытое" in explain("ERROR: [youtube] abc: Private video. Sign in if you've been granted access")
    assert "недоступно" in explain("ERROR: [youtube] abc: Video unavailable. This video has been removed")
    assert "возрасту" in explain("ERROR: [youtube] abc: Sign in to confirm your age")
    assert "робот" in explain("ERROR: [youtube] abc: Sign in to confirm you’re not a bot")
    assert "интернетом" in explain("ERROR: [generic] x: Unable to download webpage: getaddrinfo failed")
    assert "не поддерживается" in explain("ERROR: Unsupported URL: https://example.com/")
    unknown = explain("ERROR: [youtube] abc: Something completely new happened")
    assert "Something completely new happened" in unknown and "Обновить загрузчик видео" in unknown


def test_downloaded_link_is_reused(tmp_path):
    from vtekst.fetch import Fetched, cached, prune, remember

    audio = tmp_path / "abc.webm"
    audio.write_bytes(b"x" * 10)
    remember("https://youtu.be/x", Fetched(audio, "Ролик", 12.0))
    again = cached("https://youtu.be/x", tmp_path)
    assert again is not None and again.path == audio and again.title == "Ролик"
    assert cached("https://youtu.be/other", tmp_path) is None
    (tmp_path / "half.webm.part").write_bytes(b"x")
    prune(tmp_path)
    assert audio.exists() and not (tmp_path / "half.webm.part").exists()
    audio.unlink()
    assert cached("https://youtu.be/x", tmp_path) is None  # the file is gone: download it again
