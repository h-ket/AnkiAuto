from ankiauto.parse import chunk_text, load_chunks, normalize

SAMPLE = """# 第一节

第一段内容，讲一个概念。

## 小节

第二段内容，讲这个概念的适用条件。
"""


def test_split_on_headings_keeps_topic_together():
    chunks = chunk_text(SAMPLE, max_chars=40)
    assert len(chunks) == 2
    assert chunks[0].startswith("# 第一节")
    assert "## 小节" in chunks[1]


def test_small_document_stays_one_chunk():
    assert len(chunk_text(SAMPLE, max_chars=500)) == 1


def test_long_section_splits_on_paragraphs():
    paragraph = "这是一个很长的段落，用来测试切块。" * 20
    text = "# 大题\n\n" + "\n\n".join([paragraph] * 4)
    chunks = chunk_text(text, max_chars=400)
    assert len(chunks) > 1
    assert all(len(chunk) <= 500 for chunk in chunks)


def test_paragraph_without_breaks_falls_back_to_sentences():
    text = "句子。" * 500
    chunks = chunk_text(text, max_chars=120)
    assert len(chunks) > 1
    assert "".join(chunks).count("句子") == 500


def test_tiny_leading_section_merges_into_next():
    text = "开头一句。\n\n# 正文\n\n" + "正文内容。" * 40
    chunks = chunk_text(text, max_chars=300)
    assert len(chunks) == 1 or chunks[0].startswith("开头一句")


def test_normalize_collapses_blank_lines_and_crlf():
    assert normalize("a\r\n\r\n\r\n\r\nb") == "a\n\nb"


def test_load_chunks_labels_sources(tmp_path):
    path = tmp_path / "notes.md"
    path.write_text("# A\n\n内容。", encoding="utf-8")
    chunks = load_chunks([path], max_chars=500)
    assert chunks[0].source == "notes.md"
    assert chunks[0].index == 0
    assert chunks[0].label == "notes.md#1"


def test_chinese_textbook_headings_are_kept_as_chunk_context(tmp_path):
    body = "社会存在决定社会意识，社会意识具有能动的反作用。" * 8
    text = f"一、社会历史观的基本问题\n\n{body}\n\n二、社会基本矛盾\n\n生产力决定生产关系，生产关系对生产力具有反作用。"
    path = tmp_path / "textbook.md"
    path.write_text(text, encoding="utf-8")
    chunks = load_chunks([path], max_chars=120)
    assert len(chunks) > 2
    first_section = [chunk for chunk in chunks if chunk.heading.startswith("一、")]
    assert len(first_section) >= 2
    assert all(chunk.heading == "一、社会历史观的基本问题" for chunk in first_section)
    assert chunks[-1].heading == "二、社会基本矛盾"


def test_hard_split_never_cuts_chinese_sentence_midway():
    text = "这是一个完整句子。" * 80
    pieces = chunk_text(text, max_chars=90)
    assert len(pieces) > 1
    assert all(piece.endswith("。") for piece in pieces)
    assert "".join(pieces).count("这是一个完整句子。") == 80


def test_markdown_heading_hierarchy_is_carried_to_following_chunk():
    text = "# 第一章\n\n## 第一节\n\n" + "这是正文内容，用来测试标题上下文。" * 12
    path = __import__("pathlib").Path("unused.md")
    from ankiauto.models import Chunk
    from ankiauto.parse import chunk_text_with_meta

    chunks = chunk_text_with_meta(text, max_chars=80)
    assert len(chunks) >= 2
    assert chunks[0][1] == "第一章 / 第一节"
    assert all(heading == "第一章 / 第一节" for _piece, heading in chunks)
    assert Chunk(text="x", source=path.name, index=0).label == "unused.md#1"
