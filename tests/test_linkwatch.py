from buff import linkwatch


def test_bars_from_answer_times():
    assert linkwatch.bars([80.0, 90.0]) is None  # too little to judge
    assert linkwatch.bars([80.0] * 20) == 3
    assert linkwatch.bars([80.0] * 18 + [400.0, 350.0]) == 2  # a couple of late answers
    assert linkwatch.bars([80.0] * 19 + [None]) == 2          # one missed
    assert linkwatch.bars([80.0] * 18 + [None, None]) == 1    # several missed
    assert linkwatch.bars([300.0] * 10) == 1                  # everything late
    assert linkwatch.bars([None] * 5) == 1
