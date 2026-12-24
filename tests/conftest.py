"""The tests use a data folder of their own and show no windows, so they can run
next to an installed copy without touching its settings."""

import os
import shutil
import tempfile

DATA = tempfile.mkdtemp(prefix="totext-tests-")
os.environ["TOTEXT_DATA"] = DATA
os.environ.pop("QT_QPA_PLATFORM", None)  # "offscreen" has no fonts, and the PDF tests need them
os.environ.pop("TOTEXT_LANG", None)

import pytest  # noqa: E402 - the folder has to be set before the program is imported

from vtekst import i18n  # noqa: E402


@pytest.fixture(autouse=True)
def russian():
    """The first tests were written for the Russian texts. A test in English asks for `english`."""
    i18n.set_language("ru")
    yield
    i18n.set_language("ru")


@pytest.fixture
def english(russian):
    i18n.set_language("en")


@pytest.fixture(scope="session")
def application():
    from vtekst.app import create_application

    yield create_application()


def pytest_sessionfinish():
    shutil.rmtree(DATA, ignore_errors=True)
