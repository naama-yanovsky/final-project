import os

import pytest

os.environ["EMBEDDINGS"] = "offline"        # בדיקות הקוד אינן קוראות לשירות חיצוני

from wallet.service import check_books
from wallet.testkit import World


@pytest.fixture
def w(tmp_path):
    world = World(tmp_path / "wallet.db")
    yield world
    books = check_books(world.path)          # בסוף כל בדיקה: הספרים מאוזנים
    assert books["balanced"] and books["wallets_match_ledger"], books


def code(r):
    return r.get("error", {}).get("code") or r.get("code")
