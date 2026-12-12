from esg.eval.parallel import overlap


def test_overlap_is_intersection_over_union() -> None:
    assert overlap({1, 2, 3}, {2, 3, 4}) == 0.5
    assert overlap(set(), set()) == 1.0
    assert overlap({("scope1", 2025)}, {("scope1", 2025)}) == 1.0
