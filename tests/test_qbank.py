from ankiauto.qbank import parse, split_points

SAMPLE = """第一章 新时代坚持和发展中国特色社会主义

一、问答题 ()

1. 如何理解中国特色社会主义是根本成就?

【答案】

可以从以下方面理解:
(1)不是从天上掉下来的,是党和人民创造的。
(2)是党和人民的自主选择。

2. 怎样认识新的历史方位?

【答案】

中国特色社会主义进入新时代,是我国发展新的历史方位。
"""

CHOICE = """第一章 新时代坚持和发展中国特色社会主义

一、单项选择题 ()

1. 坚持总体国家安全观,归根到底是为了( )。[2023年考研政治真题]A. 顺应趋势B. 增强意识C. 破解难题D. 确保进程

【答案】 D

【解析】 这是解析。

一、简答题 ()

1. 简述两个结合。[广东财大2022年研]

【答案】 第一,结合中国实际。第二,结合传统文化。
"""


def test_subjective_cards_keep_verbatim_answer():
    cards = parse(SAMPLE)
    assert len(cards) == 2
    first = cards[0]
    assert first.front.startswith("如何理解")
    assert "(1) 不是从天上掉下来的" in first.back
    assert "(2) 是党和人民的自主选择" in first.back
    assert "课后习题" in first.tags and "第一章" in first.tags


def test_choice_card_carries_letter_option_and_analysis():
    cards = parse(CHOICE)
    choice = [card for card in cards if card.kind == "choice"]
    assert len(choice) == 1
    card = choice[0]
    assert card.front.endswith("( )") is False  # 题干保留原文括号
    assert card.back.startswith("答案：D")
    assert "确保进程" in card.back
    assert "解析：" in card.back
    assert "2023年考研政治真题" in card.tags


def test_second_part_is_tagged_as_exam_questions():
    cards = parse(CHOICE)
    subjective = [card for card in cards if card.kind == "subjective"]
    assert subjective and "考研真题" in subjective[0].tags
    assert "简答题" in subjective[0].tags


def test_split_points_puts_each_point_on_its_own_line():
    text = "开头。(1)第一点。(2)第二点。"
    assert split_points(text) == "开头。\n(1) 第一点。\n(2) 第二点。"
