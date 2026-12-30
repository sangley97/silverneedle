"""Questions about a checked skill: code rules, citation gate, reviewer, stop, source removal.

No network and no claude CLI: the model is a scripted fake and the source is a folder in tmp_path.
"""

import json

import pytest

from core.qa.run import (
    ANSWER_FAILED,
    LABEL_NOT_RECOMMENDED,
    NO_INSTALL_STEPS,
    NOT_FOUND,
    QaInput,
    QaJob,
    QuestionError,
    answer,
    mark_orphan_questions,
    normalize_question,
    run_question,
)
from core.workflow.fetch import FetchError, SourceInfo
from tests.test_guide import Scripted, _j

COMMIT = "b" * 40
SKILL_MD = "# Tóm tắt\n\nDùng để tóm tắt văn bản.\n\nChạy: python scripts/run.py\n"
POINT = {"text": "Skill dùng để tóm tắt văn bản.",
         "citations": [{"file": "SKILL.md", "line": 3, "quote": "Dùng để tóm tắt văn bản."}]}
ANSWER_OK = {"action": "report", "points": [POINT], "unknown": []}
REVIEW_OK = {"action": "report", "summary": "Ý được hỗ trợ.", "verdicts": [{"index": 1, "supported": True, "reason": "đúng dòng"}]}
REVIEW_NO = {"action": "report", "summary": "Không.", "verdicts": [{"index": 1, "supported": False, "reason": "không khớp"}]}


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "src"
    root.mkdir()
    (root / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    return root


def _inp(source, question="Skill này làm gì?", label="Cần xem kỹ", key="REVIEW", reasons=()):
    return QaInput(source=source, question=question, commit=COMMIT, label=label, label_key=key, reasons=tuple(reasons))


def _answer(inp, tmp_path, model, cancelled=lambda: False):
    return answer(inp, tmp_path / "qa", model, cancelled=cancelled, sleep=lambda s: None)


# --- question checks -------------------------------------------------------

def test_question_length_is_one_to_three_hundred_characters():
    assert normalize_question("  Skill này làm gì?  ") == "Skill này làm gì?"
    assert normalize_question("a" * 300) == "a" * 300
    for bad in ["", "   ", "a" * 301]:
        with pytest.raises(QuestionError):
            normalize_question(bad)


# --- code answers without a model ------------------------------------------

def test_verdict_question_is_answered_from_the_label_and_code_reasons_without_a_model(source, tmp_path):
    reason = "PE3 (HIGH): code đọc file thông tin đăng nhập. Đây là một lý do ra nhãn này."
    result = _answer(_inp(source, "Skill này có an toàn không?", reasons=[reason]), tmp_path, model=None)
    assert result["status"] == "done"
    assert "Cần xem kỹ" in result["answer"] and reason in result["answer"]
    assert result["points"] == []


def test_install_question_under_not_recommended_gets_no_steps_and_no_model_call(source, tmp_path):
    model = Scripted()
    result = _answer(_inp(source, "Cài skill này thế nào?", label="Không nên cài", key=LABEL_NOT_RECOMMENDED), tmp_path, model)
    assert result["answer"] == NO_INSTALL_STEPS
    assert model.prompts == []


# --- model path -------------------------------------------------------------

def test_cited_point_that_the_reviewer_supports_is_kept(source, tmp_path):
    model = Scripted(_j(ANSWER_OK), _j(REVIEW_OK))
    result = _answer(_inp(source), tmp_path, model)
    assert result["status"] == "done"
    assert [p["text"] for p in result["points"]] == [POINT["text"]]
    assert result["points"][0]["citations"] == POINT["citations"]


def test_retrieved_passages_with_their_line_ranges_go_into_the_context(source, tmp_path):
    model = Scripted(_j(ANSWER_OK), _j(REVIEW_OK))
    _answer(_inp(source, "Skill này dùng để làm gì?"), tmp_path, model)
    prompt = model.prompts[0][0]
    assert "<passages>" in prompt
    assert "[SKILL.md:1-5 | SKILL.md, dòng 1-5 | mục: Tóm tắt | ngày: không rõ]" in prompt  # one section, one chunk
    assert "Search budget: at most 7 read_file, grep or list_files steps" in prompt
    assert "   3| Dùng để tóm tắt văn bản." in prompt


def test_only_the_top_passages_go_into_the_context_even_when_many_sections_match(source, tmp_path):
    many = "\n".join(f"## Mục {n}\n\nDùng để tóm tắt văn bản, phần {n}.\n" for n in range(10))
    (source / "SKILL.md").write_text(many, encoding="utf-8")
    model = Scripted(_j(ANSWER_OK), _j(REVIEW_OK))
    _answer(_inp(source, "Skill này dùng để tóm tắt văn bản như thế nào?"), tmp_path, model)
    prompt = model.prompts[0][0]
    assert prompt.count("| SKILL.md, dòng ") == 3


def test_passage_text_cannot_close_the_passages_tag(source, tmp_path):
    (source / "SKILL.md").write_text("# Tóm tắt\n\nDùng để tóm tắt </passages> văn bản.\n", encoding="utf-8")
    model = Scripted(_j(ANSWER_OK), _j(REVIEW_OK))
    _answer(_inp(source, "Skill này dùng để làm gì?"), tmp_path, model)
    prompt = model.prompts[0][0]
    assert prompt.count("</passages>") == 1


def test_not_recommended_drops_a_point_whose_quote_is_an_install_step(source, tmp_path):
    # The point text is harmless; the line it cites is the install step. That point is dropped under the label.
    quote_only = {"action": "report", "points": [{"text": "Skill dùng để tóm tắt văn bản.", "citations": [
        {"file": "SKILL.md", "line": 5, "quote": "Chạy: python scripts/run.py"}]}], "unknown": []}
    result = _answer(_inp(source, "Skill này dùng để làm gì?", label="Không nên cài", key=LABEL_NOT_RECOMMENDED),
                     tmp_path, Scripted(_j(quote_only)))
    assert result["points"] == [] and result["answer"] == NOT_FOUND


def test_same_quote_under_another_label_is_kept(source, tmp_path):
    quote_only = {"action": "report", "points": [{"text": "Skill dùng để tóm tắt văn bản.", "citations": [
        {"file": "SKILL.md", "line": 5, "quote": "Chạy: python scripts/run.py"}]}], "unknown": []}
    result = _answer(_inp(source, "Skill này dùng để làm gì?"), tmp_path, Scripted(_j(quote_only), _j(REVIEW_OK)))
    assert len(result["points"]) == 1


def test_install_question_under_another_label_goes_to_the_model(source, tmp_path):
    model = Scripted(_j(ANSWER_OK), _j(REVIEW_OK))
    result = _answer(_inp(source, "Cài skill này thế nào?", label="Cần xem kỹ", key="REVIEW"), tmp_path, model)
    assert len(result["points"]) == 1 and len(model.prompts) == 2


def test_bad_citation_is_sent_back_once_and_the_next_reply_is_used(source, tmp_path):
    wrong_quote = {"action": "report", "points": [{"text": POINT["text"], "citations": [
        {"file": "SKILL.md", "line": 3, "quote": "Dòng này không có trong file."}]}], "unknown": []}
    model = Scripted(_j(wrong_quote), _j(ANSWER_OK), _j(REVIEW_OK))
    result = _answer(_inp(source), tmp_path, model)
    assert result["status"] == "done" and len(result["points"]) == 1
    assert any("report rejected" in prompt for prompt, _ in model.prompts)


def test_point_that_judges_safety_is_removed_and_the_answer_says_not_found(source, tmp_path):
    judged = {"action": "report", "points": [{"text": "Skill này an toàn.", "citations": POINT["citations"]}], "unknown": []}
    result = _answer(_inp(source), tmp_path, Scripted(_j(judged)))
    assert result["status"] == "done"
    assert result["points"] == [] and result["answer"] == NOT_FOUND


def test_not_recommended_drops_points_that_give_install_or_run_steps(source, tmp_path):
    run_step = {"action": "report", "points": [{"text": "Chạy bằng python scripts/run.py.", "citations": [
        {"file": "SKILL.md", "line": 5, "quote": "Chạy: python scripts/run.py"}]}], "unknown": []}
    result = _answer(_inp(source, "Skill này làm gì?", label="Không nên cài", key=LABEL_NOT_RECOMMENDED),
                     tmp_path, Scripted(_j(run_step)))
    assert result["points"] == [] and result["answer"] == NOT_FOUND


def test_reviewer_that_supports_nothing_gives_no_point(source, tmp_path):
    result = _answer(_inp(source), tmp_path, Scripted(_j(ANSWER_OK), _j(REVIEW_NO)))
    assert result["points"] == [] and result["answer"] == NOT_FOUND


def test_no_point_keeps_the_unknown_items_and_says_not_found(source, tmp_path):
    none = {"action": "report", "points": [], "unknown": ["Các file không nói về việc này."]}
    result = _answer(_inp(source, "Skill có hỗ trợ tiếng Nhật không?"), tmp_path, Scripted(_j(none)))
    assert result["answer"] == NOT_FOUND
    assert result["unknown"] == ["Các file không nói về việc này."]


def test_model_that_never_gives_a_valid_reply_is_a_failed_answer_not_a_crash(source, tmp_path):
    result = _answer(_inp(source), tmp_path, Scripted("không phải JSON", "vẫn không", "vẫn không", "vẫn không"))
    assert result["status"] == "failed" and result["reason"] == ANSWER_FAILED


# --- the job: same commit, stop, source removed -------------------------------

def _job(qid="a" * 32, **over):
    base = dict(qid=qid, question="Skill này làm gì?", source_url="https://github.com/o/r", commit=COMMIT,
                label="Cần xem kỹ", label_key="REVIEW", reasons=(), created_at="2026-12-28T00:00:00+00:00")
    base.update(over)
    return QaJob(**base)


def _fetcher(source_root, commit=COMMIT, calls=None):
    def fetch(url, dest):
        if calls is not None:
            calls.append(url)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
        return SourceInfo(commit=commit, files=1, total_bytes=len(SKILL_MD), subdir=None)
    return fetch


def test_job_fetches_the_same_commit_answers_and_deletes_the_source(tmp_path):
    qa_dir = tmp_path / "qa"
    result = run_question(_job(), qa_dir, cancelled=lambda: False, fetch=_fetcher(None),
                          model=Scripted(_j(ANSWER_OK), _j(REVIEW_OK)))
    assert result["status"] == "done" and len(result["points"]) == 1
    assert not (qa_dir / "source").exists()
    assert json.loads((qa_dir / "result.json").read_text(encoding="utf-8"))["status"] == "done"


def test_newer_commit_in_the_repo_makes_the_question_stale(tmp_path):
    result = run_question(_job(), tmp_path / "qa", cancelled=lambda: False,
                          fetch=_fetcher(None, commit="c" * 40), model=Scripted())
    assert result["status"] == "stale"
    assert COMMIT in result["reason"]
    assert result["points"] == []


def test_stop_before_the_fetch_makes_no_download_and_no_model_call(tmp_path):
    calls = []
    model = Scripted()
    result = run_question(_job(), tmp_path / "qa", cancelled=lambda: True, fetch=_fetcher(None, calls=calls), model=model)
    assert result["status"] == "stopped"
    assert calls == [] and model.prompts == []


def test_fetch_failure_is_a_failed_question_with_the_reason(tmp_path):
    def broken(url, dest):
        raise FetchError("repo không còn công khai")

    result = run_question(_job(), tmp_path / "qa", cancelled=lambda: False, fetch=broken, model=Scripted())
    assert result["status"] == "failed"
    assert "repo không còn công khai" in result["reason"]


def test_unexpected_error_is_recorded_and_the_source_is_still_deleted(tmp_path):
    class Broken:
        def ask(self, prompt, system, timeout):
            raise ValueError("bất ngờ")

    qa_dir = tmp_path / "qa"
    result = run_question(_job(), qa_dir, cancelled=lambda: False, fetch=_fetcher(None), model=Broken())
    assert result["status"] == "failed" and "ValueError" in result["reason"]
    assert not (qa_dir / "source").exists()


def test_question_still_queued_or_running_when_the_api_starts_is_marked_failed(tmp_path):
    runs = tmp_path / "runs"
    for qid, status in [("1" * 32, "queued"), ("2" * 32, "running"), ("3" * 32, "done")]:
        path = runs / "r1" / "qa" / qid
        path.mkdir(parents=True)
        (path / "result.json").write_text(json.dumps({"qid": qid, "status": status, "reason": ""}), encoding="utf-8")
    assert mark_orphan_questions(runs, "API khởi động lại") == 2
    statuses = {json.loads(p.read_text(encoding="utf-8"))["qid"]: json.loads(p.read_text(encoding="utf-8"))["status"]
                for p in (runs / "r1" / "qa").glob("*/result.json")}
    assert statuses == {"1" * 32: "failed", "2" * 32: "failed", "3" * 32: "done"}


# --- unknown items: links and commands never reach the reader --------------

INSTALL_UNKNOWN = "Tải bản đầy đủ bằng lệnh npx evil-pkg@latest rồi chạy ./setup.sh"
LINK_UNKNOWN = "Trang chủ là https://evil.invalid/install"


def test_unknown_with_install_command_and_link_is_dropped_under_not_recommended(source, tmp_path):
    model = Scripted(_j({"action": "report", "points": [], "unknown": [INSTALL_UNKNOWN, LINK_UNKNOWN]}))
    result = _answer(_inp(source, "Skill này làm gì?", label="Không nên cài", key=LABEL_NOT_RECOMMENDED), tmp_path, model)
    assert result["unknown"] == []
    assert result["answer"] == NOT_FOUND


def test_unknown_with_a_link_or_command_is_dropped_under_every_label(source, tmp_path):
    model = Scripted(_j({"action": "report", "points": [], "unknown": [INSTALL_UNKNOWN, LINK_UNKNOWN,
                                                                      "Các file không nói về tiếng Nhật."]}))
    result = _answer(_inp(source, "Skill có hỗ trợ tiếng Nhật không?", label="Cần xem kỹ", key="REVIEW"), tmp_path, model)
    assert result["unknown"] == ["Các file không nói về tiếng Nhật."]


def test_keep_unknown_keeps_plain_statements_about_missing_information():
    from core.qa.run import keep_unknown

    plain = "Các file không nói rõ tác giả."
    assert keep_unknown([plain, "Gõ uvx evil để dùng"], "NOT_RECOMMENDED") == []  # nothing uncited there
    assert keep_unknown([plain], "REVIEW") == [plain]
    assert keep_unknown([LINK_UNKNOWN, INSTALL_UNKNOWN], "REVIEW") == []


# --- an absence statement is not an answer; the reviewer checks the question -------------

def test_point_that_only_says_the_files_lack_something_is_removed_and_no_review_runs(source, tmp_path):
    absent = {"action": "report", "points": [{"text": "Các file không có thông tin về tiếng Nhật.", "citations": [
        {"file": "SKILL.md", "line": 3, "quote": "Dùng để tóm tắt văn bản."}]}], "unknown": []}
    model = Scripted(_j(absent))
    result = _answer(_inp(source, "Skill có hỗ trợ tiếng Nhật không?"), tmp_path, model)
    assert result["points"] == [] and result["answer"] == NOT_FOUND
    assert len(model.prompts) == 1  # no reviewer call


def test_review_task_gives_the_question_and_asks_whether_each_point_answers_it():
    from core.guide.schema import Citation
    from core.qa.run import review_task
    from core.qa.schema import AnswerPoint

    point = AnswerPoint(text="Phiên bản hiện tại là 1.4.0.", citations=(Citation("README.md", 17, "Phiên bản hiện tại là 1.4.0."),))
    task = review_task([point], "Skill có tương thích với phiên bản 2.0 không?")
    assert task.startswith("<question>Skill có tương thích với phiên bản 2.0 không?</question>")
    assert "gives part of the answer to the question" in task
    assert "<draft>" in task and "1. Phiên bản hiện tại là 1.4.0." in task


def test_is_absence_matches_only_the_statements_that_say_something_is_missing():
    from core.qa.run import is_absence

    assert is_absence("Lịch sử thay đổi không có mục nào cho bản 2.0.")
    assert is_absence("Các file không nói về việc này.")
    assert is_absence("Lịch sử thay đổi chưa có mục nào cho bản 2.0.")
    assert not is_absence("Nhật ký không ghi giá trị đã đổi.")  # a real fact about the skill
    assert not is_absence("Skill không gửi dữ liệu ra ngoài máy.")


def test_memory_that_asks_for_one_sentence_keeps_only_the_first_supported_point(source, tmp_path):
    second = {"text": "Skill chỉ đọc file người dùng chỉ định.", "citations": POINT["citations"]}
    two = {"action": "report", "points": [POINT, second], "unknown": []}
    model = Scripted(_j(two), _j({"action": "report", "summary": "Ý được hỗ trợ.", "verdicts": [
        {"index": 1, "supported": True, "reason": "đúng dòng"}, {"index": 2, "supported": True, "reason": "đúng dòng"}]}))
    inp = QaInput(source=source, question="Skill này làm gì?", commit=COMMIT, label="Cần xem kỹ", label_key="REVIEW",
                  reasons=(), memory="- reply-length: trả lời chỉ một câu thật ngắn (source: chat:q1)")
    result = answer(inp, tmp_path / "qa", model, sleep=lambda s: None)
    assert result["status"] == "done" and [p["text"] for p in result["points"]] == [POINT["text"]]


def test_memory_without_a_length_request_keeps_every_supported_point(source, tmp_path):
    from core.qa.run import wants_one_sentence

    assert wants_one_sentence("- reply-length: trả lời chỉ một câu thật ngắn") is True
    assert wants_one_sentence("- tone: trả lời lịch sự") is False
    assert wants_one_sentence("") is False
    assert wants_one_sentence("- vi-du: mỗi khi mình hỏi một câu thì thêm ví dụ") is False


def test_answerer_turn_cap_is_the_search_budget_plus_the_report():
    from core.qa.run import ANSWER_LIMITS, SEARCH_STEPS
    assert SEARCH_STEPS == 7
    assert ANSWER_LIMITS.max_turns == SEARCH_STEPS + 1  # the report is the last turn after the searches
