from pmct.category import parse_categories, category_blocked, keep_market


def test_parse_categories_lowercases_and_splits():
    assert parse_categories("Sports, Games , ") == frozenset({"sports", "games"})
    assert parse_categories("") == frozenset()


def test_category_blocked_matches_case_insensitively():
    ex = parse_categories("sports")
    assert category_blocked(["Sports", "MLB", "baseball"], ex) is True
    assert category_blocked(["Politics", "Geopolitics"], ex) is False
    assert category_blocked(["Sports"], frozenset()) is False  # no exclude -> allow


def test_keep_market_allow_list():
    inc = parse_categories("politics,economy,crypto")
    none = frozenset()
    # allow-list: keep only matching categories
    assert keep_market(["Politics", "Trump"], inc, none) is True
    assert keep_market(["Crypto", "Bitcoin"], inc, none) is True
    assert keep_market(["Sports", "Soccer"], inc, none) is False   # not allowed
    assert keep_market(["Weather"], inc, none) is False            # not allowed
    # empty include -> allow all (minus exclude)
    assert keep_market(["Weather"], none, none) is True
    assert keep_market(["Sports"], none, parse_categories("sports")) is False
