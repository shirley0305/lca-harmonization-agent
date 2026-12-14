"""回答里的数字有没有出处（backend/app/agent/grounding.py，12/14）。"""

from app.agent.grounding import checked, grounded_in, numbers, ungrounded


def test_numbers_read_commas_percent_and_unicode_minus():
    text = "Total 828,200 kg CO2-eq (GWP100), 93.3% from C04 in Scope 3; range −31.0% to +2"
    assert numbers(text) == [828200.0, 93.3, 3.0, -31.0, 2.0]


def test_grounded_allows_rounding_percent_and_tonnes():
    sources = [828200.0, 0.931, 12.5]
    assert grounded_in(828000, sources)  # 四舍五入
    assert grounded_in(93.1, sources)  # 0.931 → 93.1%
    assert grounded_in(828.2, sources)  # 828.2 t = 828,200 kg
    assert not grounded_in(68100, sources)


def test_small_integers_and_years_are_not_checked():
    assert not checked(3) and not checked(2026)
    assert checked(21) and checked(0.5)


def test_ungrounded_lists_new_numbers_once():
    tools = '{"total": 828200, "with_other_factor": 896300, "change": "+8.2%"}'
    good = "The total would rise from 828,200 to 896,300 kg (+8.2%)."
    assert ungrounded(good, tools) == []
    made_up = "It shifts the total by 68,100 kg; that is 68,100 kg more, in 3 steps."
    assert ungrounded(made_up, tools) == [68100.0]
    # 问题里自己说的数不用查；前几轮的回答不算出处（调用方不传）
    assert ungrounded(
        "The 95% range is 571,600 to 1,211,000.", tools, "Give the 95% range."
    ) == [
        571600.0,
        1211000.0,
    ]
