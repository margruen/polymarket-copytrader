from pmct.category import parse_categories, category_blocked


def test_parse_categories_lowercases_and_splits():
    assert parse_categories("Sports, Games , ") == frozenset({"sports", "games"})
    assert parse_categories("") == frozenset()


def test_category_blocked_matches_case_insensitively():
    ex = parse_categories("sports")
    assert category_blocked(["Sports", "MLB", "baseball"], ex) is True
    assert category_blocked(["Politics", "Geopolitics"], ex) is False
    assert category_blocked(["Sports"], frozenset()) is False  # no exclude -> allow
