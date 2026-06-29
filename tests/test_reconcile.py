from pmct.reconcile import reconcile_position


def test_within_tolerance_is_ok():
    assert reconcile_position(reconstructed=100.0, snapshot=100.05,
                              tolerance=0.1) is True


def test_beyond_tolerance_is_drift():
    assert reconcile_position(reconstructed=100.0, snapshot=120.0,
                              tolerance=0.1) is False


def test_exact_match_is_ok():
    assert reconcile_position(reconstructed=0.0, snapshot=0.0,
                              tolerance=0.1) is True
