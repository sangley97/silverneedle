"""Chunks, BM25 index and top-k search. No network, no model: the fixture folder is copied into tmp_path."""

import shutil
from pathlib import Path

import pytest

from core.retrieval.chunk import MAX_CHUNK_CHARS, chunk_lines, file_date
from core.retrieval.index import Index, build_index, folder_chunks, retrieve

FIXTURE = Path(__file__).resolve().parent.parent / "evals" / "fixtures" / "rag" / "doi-don-vi"


def test_chunk_keeps_its_file_and_its_first_and_last_line():
    lines = ["# Tiêu đề", "", "Dòng một.", "Dòng hai.", "", "Đoạn sau."]
    chunks = chunk_lines("a.md", lines)
    assert [(c.file, c.start, c.end) for c in chunks] == [("a.md", 1, 6)]  # one section, one chunk
    assert chunks[0].text == "\n".join(lines)
    for chunk in chunks:  # the text is exactly the lines it names, so a citation can be checked against the file
        assert chunk.text == "\n".join(lines[chunk.start - 1:chunk.end])


def test_heading_always_starts_a_new_chunk():
    chunks = chunk_lines("a.md", ["# Một", "chữ", "## Hai", "chữ nữa"])
    assert [(c.start, c.end) for c in chunks] == [(1, 2), (3, 4)]
    assert chunks[1].text == "## Hai\nchữ nữa"


def test_chunks_stay_within_the_size_limit_unless_one_line_is_longer():
    lines = [f"câu số {n} có vài chữ để đủ dài." for n in range(200)]
    chunks = chunk_lines("long.md", lines)
    assert all(len(c.text) <= MAX_CHUNK_CHARS for c in chunks)
    assert chunks[0].start == 1 and chunks[-1].end == 200
    assert all(a.end + 1 == b.start for a, b in zip(chunks, chunks[1:]))  # no line is lost or repeated
    giant = chunk_lines("g.md", ["x" * (MAX_CHUNK_CHARS * 2)])
    assert [(c.start, c.end) for c in giant] == [(1, 1)]


def test_search_finds_the_chunk_that_matches_without_accents():
    chunks = chunk_lines("doc.md", ["# Mã lỗi", "", "E104: số không đọc được.", "", "# Giới hạn", "", "Tối đa 20 cặp giá trị."])
    index = Index(chunks)
    top = index.search("gioi han cap gia tri", k=1)
    assert len(top) == 1 and top[0].chunk.start == 5
    assert index.search("doi don vi", k=5) == []  # no word of the question is in this folder


def test_search_returns_at_most_k_hits_best_first():
    lines = [line for n in range(10) for line in (f"## Mục {n}", f"kết quả tìm kiếm số {n}")]
    chunks = chunk_lines("doc.md", lines)
    assert len(chunks) == 10
    hits = Index(chunks).search("kết quả tìm kiếm", k=3, min_score=0.0)
    assert len(hits) == 3
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)


def test_folder_chunks_skip_links_binary_and_big_files(tmp_path):
    root = tmp_path / "src"
    (root / "docs").mkdir(parents=True)
    (root / "node_modules").mkdir()
    (root / "docs" / "a.md").write_text("# A\n\nnội dung\n", encoding="utf-8")
    (root / "node_modules" / "x.md").write_text("# bỏ qua\n", encoding="utf-8")
    (root / "bin.dat").write_bytes(b"abc\x00def")
    (root / "big.txt").write_text("a" * 200_001, encoding="utf-8")
    chunks = folder_chunks(root)
    assert [c.file for c in chunks] == ["docs/a.md"]


def test_fixture_question_about_the_limit_is_answered_by_the_limit_chunk():
    hits = retrieve(FIXTURE, "Một lệnh nhận tối đa bao nhiêu cặp giá trị?", k=3)
    assert hits and hits[0].chunk.file == "docs/gioi-han.md" and hits[0].chunk.start == 3


def test_fixture_question_with_no_matching_word_gets_no_hit():
    assert retrieve(FIXTURE, "Trời có mưa không?", k=3) == []


def test_build_index_on_fixture_covers_every_text_file():
    index = build_index(FIXTURE)
    files = {c.file for c in index.chunks}
    assert {"SKILL.md", "README.md", "CHANGELOG.md", "docs/cach-dung.md", "docs/loi.md"} <= files
    assert len(index) >= 20  # one chunk per section


@pytest.mark.parametrize("k", [0, -1])
def test_k_below_one_is_refused(k):
    with pytest.raises(ValueError):
        Index(chunk_lines("a.md", ["# a", "b"])).search("a", k=k)


def test_fixture_is_copied_not_edited(tmp_path):
    # Retrieval only reads. A copy of the fixture gives the same chunks as the original.
    copy = tmp_path / "copy"
    shutil.copytree(FIXTURE, copy)
    assert folder_chunks(copy) == folder_chunks(FIXTURE)


def test_version_numbers_stay_one_word_and_are_searchable():
    from core.retrieval.index import tokens

    assert tokens("Phiên bản 1.4.0 thêm gì?") == ["phien", "ban", "1.4.0", "them"]
    chunks = chunk_lines("c.md", ["## 1.4.0", "- Thêm nhiệt độ Kelvin.", "", "## 1.3.0", "- Thêm lệnh đổi."])
    top = Index(chunks).search("Phiên bản 1.4.0 thêm gì?", k=1)
    assert top and top[0].chunk.start == 1


def test_chunk_id_is_unique_and_the_title_is_the_nearest_heading_above_it():
    lines = ["# Phần một", "", "chữ", "", "## Con", "", "chữ hai", "", "# Phần hai", "", "chữ ba"]
    chunks = chunk_lines("doc.md", lines)
    assert [c.id for c in chunks] == ["doc.md:1-3", "doc.md:5-7", "doc.md:9-11"]
    assert len({c.id for c in chunks}) == len(chunks)
    assert [c.title for c in chunks] == ["Phần một", "Con", "Phần hai"]


def test_chunk_before_any_heading_has_no_title():
    chunks = chunk_lines("doc.md", ["chữ đầu", "", "# Sau"])
    assert [(c.title, c.date) for c in chunks] == [("", None), ("Sau", None)]


@pytest.mark.parametrize("line, expected", [
    ("date: 2024-05-03", "2024-05-03"),
    ("**Date:** 2021-07-09", "2021-07-09"),
    ("Cập nhật: 03/05/2023", "2023-05-03"),
    ("- Ngày cập nhật: 1/2/2022", "2022-02-01"),
    ("date: 2024-02-30", None),  # not a real day
    ("no date here 2020-01-01", None),  # the date is not labelled
    ("Ngày 2020-01-01 là ngày phát hành", None),  # a date in running text is not the file's date
])
def test_file_date_comes_only_from_a_labelled_line_and_is_a_real_day(line, expected):
    assert file_date([line]) == expected


def test_file_date_is_read_from_the_first_lines_only():
    lines = ["# Tiêu đề"] + [""] * 40 + ["date: 2024-05-03"]
    assert file_date(lines) is None


def test_chunks_of_one_file_share_its_date_and_the_fixture_has_none(tmp_path):
    chunks = chunk_lines("log.md", ["---", "date: 2024-05-03", "---", "# A", "x", "", "# B", "y"])
    assert {c.date for c in chunks} == {"2024-05-03"}
    fixture_chunks = folder_chunks(FIXTURE)
    assert fixture_chunks and all(c.date is None for c in fixture_chunks)
    assert all(c.id.startswith(c.file + ":") for c in fixture_chunks)
