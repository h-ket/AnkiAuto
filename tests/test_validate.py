import pytest

from ankiauto.models import Card, Chunk
from ankiauto.profiles import PROFILES
from ankiauto.validate import dedupe, reason_label, validate, validate_all

STEM = PROFILES["stem"]
POLITICS = PROFILES["politics"]
LANG = PROFILES["lang"]


def chunk(text="高斯定理是静电场的基本定理之一。适用条件是电荷分布具有对称性。"):
    return Chunk(text=text, source="s.md", index=0)


def test_context_dependent_front_is_rejected():
    card = Card(kind="def", front="上述公式的含义是什么？", back="电通量")
    assert "context" in (validate(card, chunk(), STEM) or "")


def test_clean_card_passes():
    card = Card(kind="def", front="高斯定理的定义是什么？", back="穿过闭合曲面的电通量等于包围电荷除以介电常数")
    assert validate(card, chunk(), STEM) is None


def test_multiple_points_in_back_is_rejected():
    card = Card(kind="def", front="高斯定理说明什么？", back="第一句。第二句。第三句。第四句。")
    assert validate(card, chunk(), STEM)


def test_stem_back_limit_matches_prompt_at_forty_chars():
    acceptable = Card(kind="def", front="高斯定理说明什么？", back="电" * 40)
    too_long = Card(kind="def", front="高斯定理说明什么？", back="电" * 41)
    assert validate(acceptable, chunk(), STEM) is None
    assert "back longer than 40" in (validate(too_long, chunk(), STEM) or "")


def test_politics_drops_paraphrase_not_in_source():
    text = "社会存在决定社会意识，社会意识对社会存在具有反作用。"
    evidence = "社会存在决定社会意识。"
    card = Card(kind="point", front="社会存在和社会意识的关系？（2 点）", back="①社会存在决定社会意识 ②社会意识对社会存在具有反作用", evidence=text)
    assert validate(card, Chunk(text=text, source="p.md", index=0), POLITICS) is None
    paraphrase = Card(kind="point", front="社会存在和社会意识的关系？（2 点）", back="①存在决定意识 ②意识对社会存在具有反作用", evidence=text)
    assert "verbatim" in (validate(paraphrase, Chunk(text=text, source="p.md", index=0), POLITICS) or "")
    fake = Card(kind="point", front="社会存在和社会意识的关系？（2 点）", back="①社会存在决定社会意识 ②社会意识对社会存在具有反作用", evidence="社会存在决定社会意识形态")
    assert "evidence" in (validate(fake, Chunk(text=text, source="p.md", index=0), POLITICS) or "")


def test_politics_quote_needs_cloze_marker():
    text = "人民群众是历史的创造者。"
    good = Card(kind="quote", front="人民群众是{{c1::历史的创造者}}。", back="", evidence=text)
    assert validate(good, Chunk(text=text, source="p.md", index=0), POLITICS) is None
    rewritten = Card(kind="quote", front="人民群众是{{c1::历史的主人}}。", back="", evidence=text)
    assert "verbatim" in (validate(rewritten, Chunk(text=text, source="p.md", index=0), POLITICS) or "")
    bad = Card(kind="quote", front=text, back="", evidence=text)
    assert "cloze" in (validate(bad, Chunk(text=text, source="p.md", index=0), POLITICS) or "")


def test_point_count_must_match_declared():
    text = "生产力包括劳动者和劳动资料。"
    card = Card(kind="point", front="说明什么？（3 点）", back="①劳动者 ②劳动资料", evidence=text)
    assert "promises 3 points" in (validate(card, Chunk(text=text, source="p.md", index=0), POLITICS) or "")
    ok = Card(kind="point", front="说明什么？（2 点）", back="①劳动者 ②劳动资料", evidence=text)
    assert validate(ok, Chunk(text=text, source="p.md", index=0), POLITICS) is None


def test_politics_distinguish_and_time_must_be_verbatim():
    text = "生产力决定生产关系，生产关系对生产力具有反作用。1921年召开了中共一大。"
    source = Chunk(text=text, source="p.md", index=0)
    good_dist = Card(
        kind="distinguish",
        front="生产力和生产关系各自的作用？",
        back="生产力：决定生产关系 ｜ 生产关系：对生产力具有反作用",
        evidence=text,
    )
    assert validate(good_dist, source, POLITICS) is None
    rewritten = Card(
        kind="distinguish",
        front="生产力和生产关系各自的作用？",
        back="生产力：决定生产关系 ｜ 生产关系：影响生产力",
        evidence=text,
    )
    assert "verbatim" in (validate(rewritten, source, POLITICS) or "")
    good_time = Card(kind="time", front="中共一大是哪一年召开的？", back="1921年", evidence="1921年召开了中共一大。")
    assert validate(good_time, source, POLITICS) is None
    wrong_time = Card(kind="time", front="中共一大是哪一年召开的？", back="1922年", evidence="1921年召开了中共一大。")
    assert "verbatim" in (validate(wrong_time, source, POLITICS) or "")


def test_politics_quality_gate_rejects_trivial_or_overlong_cards():
    text = "社会存在决定社会意识，社会意识对社会存在具有能动的反作用。"
    source = Chunk(text=text, source="p.md", index=0)
    two_blanks = Card(
        kind="quote",
        front="{{c1::社会存在}}决定{{c2::社会意识}}，社会意识对社会存在具有能动的反作用。",
        back="",
        evidence=text,
    )
    assert validate(two_blanks, source, POLITICS) == "quote must have exactly one cloze blank"
    tiny = Card(kind="quote", front="{{c1::意识}}。", back="", evidence="社会存在决定社会意识。")
    assert "too short" in (validate(tiny, source, POLITICS) or "")
    long_text = "社会存在决定社会意识，" + "社会意识对社会存在具有能动的反作用，" * 8 + "规律。"
    overlong = Card(
        kind="quote",
        front="社会存在决定社会意识，" + "社会意识对社会存在具有能动的反作用，" * 8 + "{{c1::规律}}。",
        back="",
        evidence=long_text,
    )
    assert "too long" in (validate(overlong, Chunk(text=long_text, source="p.md", index=0), POLITICS) or "")
    context_dependent = Card(
        kind="quote",
        front="这是{{c1::历史唯物主义}}的基本原理。",
        back="",
        evidence="这是历史唯物主义的基本原理。",
    )
    assert "omitted context" in (validate(context_dependent, Chunk(text="这是历史唯物主义的基本原理。", source="p.md", index=0), POLITICS) or "")
    one_point = Card(
        kind="point",
        front="社会存在和社会意识是什么关系？",
        back="社会存在决定社会意识。",
        evidence="社会存在决定社会意识。",
    )
    assert validate(one_point, source, POLITICS) is None
    many_points = Card(
        kind="point",
        front="包括哪些？（6 点）",
        back="①社会存在 ②社会意识 ③生产力 ④生产关系 ⑤经济基础 ⑥上层建筑",
        evidence="社会存在社会意识生产力生产关系经济基础上层建筑",
    )
    many_text = "社会存在社会意识生产力生产关系经济基础上层建筑"
    assert "more than 5" in (validate(many_points, Chunk(text=many_text, source="p.md", index=0), POLITICS) or "")
    good = Card(kind="quote", front="社会存在决定{{c1::社会意识}}。", back="", evidence="社会存在决定社会意识。")
    assert validate(good, source, POLITICS) is None


def test_quote_dedupe_ignores_blank_position_and_layout_punctuation():
    a = Card(kind="quote", front="社会存在决定{{c1::社会意识}}。", back="")
    b = Card(kind="quote", front="社会存在{{c1::决定}}社会意识。", back="")
    c = Card(kind="quote", front="人民群众是{{c1::历史的创造者}}。", back="")
    kept, dropped = dedupe([a, b, c])
    assert len(kept) == 2 and len(dropped) == 1 and kept[0] is a


def test_vocab_requires_lemma_in_example_and_cloze():
    good = Card(
        kind="vocab",
        fields={
            "lemma": "mitigate",
            "pos": "v.",
            "meaning": "减轻",
            "example": "The drug helps mitigate the symptoms.",
            "example_cloze": "The drug helps {{c1::mitigate}} the symptoms.",
        },
    )
    assert validate(good, chunk(), LANG) is None
    bad = Card(
        kind="vocab",
        fields={"lemma": "mitigate", "meaning": "减轻", "example": "It helps.", "example_cloze": "It helps."},
    )
    assert validate(bad, chunk(), LANG)


def test_vocab_meaning_limit_matches_prompt_at_fifteen_chars():
    fields = {
        "lemma": "mitigate", "meaning": "减" * 15,
        "example": "The drug helps mitigate the symptoms.", "example_cloze": "The drug helps {{c1::mitigate}} the symptoms.",
    }
    assert validate(Card(kind="vocab", fields=fields), chunk(), LANG) is None
    fields["meaning"] = "减" * 16
    assert "meaning longer than 15" in (validate(Card(kind="vocab", fields=fields), chunk(), LANG) or "")


def test_dedupe_keeps_first_occurrence():
    cards = [
        Card(kind="def", front="高斯定理是什么？", back="A"),
        Card(kind="def", front="高斯定理是什么？", back="B"),
    ]
    kept, dropped = dedupe(cards)
    assert len(kept) == 1 and len(dropped) == 1
    assert kept[0].back == "A"


def test_rejection_reason_has_chinese_ui_label():
    assert reason_label("point back is not verbatim from evidence") == "要点简答的答案没有逐字来自原文依据"
    assert "原文填空" in reason_label("quote has no cloze blank ({{c1::...}})")
    assert "知识计划" in reason_label("card kind def does not match planned kind quote")


def test_apply_variant_requires_verbatim_premises_and_answer_anchor():
    text = "牛顿第二定律：F=ma。质量不变时，合力加倍则加速度加倍。"
    chunk_obj = Chunk(text=text, source="physics.md", index=0)
    evidence = "质量不变时，合力加倍则加速度加倍。"
    card = Card(
        kind="apply", front="质量不变时，若合力变为原来的 2 倍，加速度怎样变化？", back="加速度加倍",
        evidence=evidence,
        fields={"_variant_operation": "application", "_variant_basis": "合力加倍", "_variant_answer_basis": "加速度加倍"},
    )
    assert validate(card, chunk_obj, STEM) is None
    wrong_operation = Card(**{**card.__dict__, "fields": {**card.fields, "_variant_operation": "guess"}})
    assert "supported variant operation" in (validate(wrong_operation, chunk_obj, STEM) or "")
    missing_premise = Card(**{**card.__dict__, "fields": {**card.fields, "_variant_basis": ""}})
    assert "no source premises" in (validate(missing_premise, chunk_obj, STEM) or "")
    invented_premise = Card(**{**card.__dict__, "fields": {**card.fields, "_variant_basis": "摩擦力忽略不计"}})
    assert "not found verbatim in evidence" in (validate(invented_premise, chunk_obj, STEM) or "")
    unanchored_back = Card(**{**card.__dict__, "back": "无法判断"})
    assert "grounded answer anchor" in (validate(unanchored_back, chunk_obj, STEM) or "")
    assert "原文前提" in reason_label("apply card has no source premises")


def test_validate_all_partitions():
    cards = [
        Card(kind="def", front="高斯定理是什么？", back="A"),
        Card(kind="def", front="本图说明了什么？", back="B"),
    ]
    kept, dropped = validate_all(cards, chunk(), STEM)
    assert [card.back for card in kept] == ["A"]
    assert len(dropped) == 1
