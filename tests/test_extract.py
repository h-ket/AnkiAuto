from ankiauto.extract import detect_kind, normalize_cjk, reflow, strip_running_heads


def test_running_heads_are_removed():
    pages = [
        ["导 论 3", "第一页正文。"],
        ["导 论 4", "第二页正文。"],
        ["导 论 5", "第三页正文。"],
        ["12", "第四页正文。"],
    ]
    cleaned = strip_running_heads(pages)
    assert [lines[0] for lines in cleaned] == ["第一页正文。", "第二页正文。", "第三页正文。", "第四页正文。"]


def test_reflow_joins_lines_broken_mid_sentence():
    pages = [["中国特色社会主义是党和人民历经千辛万苦、", "付出巨大代价取得的根本成就。"]]
    lines = reflow(pages, "book")
    assert lines == ["中国特色社会主义是党和人民历经千辛万苦、付出巨大代价取得的根本成就。"]


def test_headings_stay_on_their_own_line():
    pages = [["第一节 方向决定道路", "正文第一句。"]]
    lines = reflow(pages, "book")
    assert "第一节 方向决定道路" in lines
    assert "正文第一句。" in lines


def test_bank_markers_survive_reflow():
    pages = [["1. 为什么?", "【答案】", "因为如此。"]]
    lines = reflow(pages, "bank")
    assert "1. 为什么?" in lines
    assert "【答案】" in lines


def test_detect_kind():
    assert detect_kind("题目\n【答案】\n【答案】\n【答案】") == "bank"
    assert detect_kind("这是一段课本正文。") == "book"


def test_cjk_normalization_repairs_halfwidth_punctuation_and_spaces():
    raw = "我们年 轻一代,要坚持;理论:联系实际."
    fixed = normalize_cjk(raw)
    assert "," not in fixed and ";" not in fixed
    assert "理论：联系实际。" in fixed
    assert "年 轻" not in fixed


def test_cjk_normalization_keeps_numbers_intact():
    text = "2013年9月，增长3.14%，编号(2)项"
    assert normalize_cjk(text) == "2013年9月，增长3.14%，编号（2）项"
