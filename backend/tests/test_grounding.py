"""回答里的数字有没有出处（backend/app/agent/grounding.py，12/14）。"""

from app.agent.grounding import checked, grounded_in, numbers, ungrounded


def test_numbers_read_commas_percent_and_unicode_minus():
    text = "Total 512,400 kg CO2-eq (GWP100), 61.5% from C04 in Scope 3; range −31.0% to +2"
    assert numbers(text) == [512400.0, 61.5, 3.0, -31.0, 2.0]


def test_grounded_allows_rounding_percent_and_tonnes():
    sources = [512400.0, 0.613, 12.5]
    assert grounded_in(512000, sources)  # 四舍五入
    assert grounded_in(61.3, sources)  # 0.613 → 61.3%
    assert grounded_in(512.4, sources)  # 512.4 t = 512,400 kg
    assert not grounded_in(41700, sources)


def test_small_integers_and_years_are_not_checked():
    assert not checked(3) and not checked(2026)
    assert checked(21) and checked(0.5)


def test_ungrounded_lists_new_numbers_once():
    tools = '{"total": 512400, "with_other_factor": 554100, "change": "+8.1%"}'
    good = "The total would rise from 512,400 to 554,100 kg (+8.1%)."
    assert ungrounded(good, tools) == []
    made_up = "It shifts the total by 41,700 kg; that is 41,700 kg more, in 3 steps."
    assert ungrounded(made_up, tools) == [41700.0]
    # 问题里自己说的数不用查；前几轮的回答不算出处（调用方不传）
    assert ungrounded(
        "The 95% range is 351,200 to 744,000.", tools, "Give the 95% range."
    ) == [
        351200.0,
        744000.0,
    ]
