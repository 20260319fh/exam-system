import json
import re

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for

from db import beijing_now, execute, now_str, query_all, query_one
from security import login_required, validate_csrf

bp = Blueprint("exam", __name__)

CATEGORY_LABELS = {"computer": "计算机", "pending": "待定题目"}
TYPE_LABELS = {"choice": "选择题", "short": "简答题", "math": "数学大题"}


def _candidate_batch(candidate):
    if not candidate["batch_id"]:
        return None
    return query_one("SELECT * FROM candidate_batches WHERE id = %s", (candidate["batch_id"],))


def _not_started(batch):
    """考试开始时间未到则返回 True；未设置开始时间视为不限制。"""
    start_at = batch.get("exam_start_at") if batch else None
    return bool(start_at) and beijing_now() < start_at


def _load_paper_rows(candidate):
    """按考生所属批次找到关联试卷的题目，未关联时返回全部题目。"""
    batch = None
    if candidate["batch_id"]:
        batch = query_one("SELECT * FROM candidate_batches WHERE id = %s", (candidate["batch_id"],))

    paper = query_one("SELECT * FROM papers WHERE id = %s", (batch["paper_id"],)) if batch and batch["paper_id"] else None
    rows = []
    if paper is not None:
        rows = query_all("SELECT * FROM questions WHERE paper_id = %s ORDER BY sort_order, id", (paper["id"],))
        if not rows:
            paper = None
    if paper is None:
        rows = query_all("SELECT * FROM questions ORDER BY category, sort_order, id")
    return batch, paper, rows


def _choice_letter(response):
    """把作答或参考答案归一成选项字母串，多选题返回排序去重后的字母（如 ABC）。"""
    match = re.match(r"^\s*([A-Ha-h](?:\s*[、,，]?\s*[A-Ha-h])*)", (response or "").strip())
    if match is None:
        return ""
    return "".join(sorted(set(re.findall(r"[A-Ha-h]", match.group(1).upper()))))


def _objective_score(candidate_id, rows):
    """选择题（含多选）、判断题自动判分。"""
    answers = {
        str(item["question_id"]): (item["response"] or "")
        for item in query_all("SELECT question_id, response FROM answers WHERE candidate_id = %s", (candidate_id,))
    }
    score, total = 0, 0
    for row in rows:
        if row["qtype"] != "choice" or not row["answer"]:
            continue
        total += row["score"]
        if _choice_letter(answers.get(str(row["id"]), "")) == _choice_letter(row["answer"]):
            score += row["score"]
    return score, total


@bp.get("/exam")
@login_required
def exam():
    batch, paper, rows = _load_paper_rows(g.candidate)

    if _not_started(batch):
        return render_template(
            "exam_wait.html",
            candidate=g.candidate,
            batch=batch,
            paper=paper,
            start_at=batch["exam_start_at"].strftime("%Y-%m-%d %H:%M"),
            remaining=int((batch["exam_start_at"] - beijing_now()).total_seconds()),
        )

    questions = []
    for index, row in enumerate(rows, start=1):
        options = json.loads(row["options"]) if row["options"] else []
        questions.append(
            {
                "id": row["id"],
                "number": index,
                "category": row["category"],
                "qtype": row["qtype"],
                "typeLabel": TYPE_LABELS.get(row["qtype"], row["qtype"]),
                "title": row["title"],
                "options": options,
                "score": row["score"],
                "multi": row["qtype"] == "choice" and len(_choice_letter(row["answer"])) > 1,
            }
        )

    answer_rows = query_all(
        "SELECT question_id, response FROM answers WHERE candidate_id = %s", (g.candidate["id"],)
    )
    answers = {str(item["question_id"]): (item["response"] or "") for item in answer_rows}
    answered_count = len([value for value in answers.values() if value.strip()])
    submitted = g.candidate.get("submitted_at") is not None

    return render_template(
        "exam.html",
        questions=questions,
        answers=answers,
        answered_count=answered_count,
        paper=paper,
        batch=batch,
        candidate=g.candidate,
        submitted=submitted,
    )


@bp.post("/exam/submit")
@login_required
def submit_exam():
    validate_csrf()
    if g.candidate.get("submitted_at") is not None:
        flash("你已经交卷了，无需重复提交", "error")
        return redirect(url_for("exam.exam"))
    if _not_started(_candidate_batch(g.candidate)):
        flash("考试尚未开始，不能交卷", "error")
        return redirect(url_for("exam.exam"))

    _, _, rows = _load_paper_rows(g.candidate)
    score, total = _objective_score(g.candidate["id"], rows)

    execute("UPDATE candidates SET submitted_at = %s WHERE id = %s", (now_str(), g.candidate["id"]))
    flash("交卷成功，客观题得分 {} / {} 分".format(score, total), "success")
    return redirect(url_for("exam.exam"))


@bp.post("/api/answer")
@login_required
def save_answer():
    validate_csrf()
    if g.candidate.get("submitted_at") is not None:
        return jsonify(ok=False, message="已交卷，不能再修改答案"), 403
    if _not_started(_candidate_batch(g.candidate)):
        return jsonify(ok=False, message="考试尚未开始，暂不能作答"), 403

    payload = request.get_json(silent=True) or {}
    question_id = payload.get("question_id")
    response = (payload.get("response") or "").strip()

    question = query_one("SELECT id FROM questions WHERE id = %s", (question_id,))
    if question is None:
        return jsonify(ok=False, message="题目不存在"), 404

    if response:
        execute(
            """INSERT INTO answers (candidate_id, question_id, response, updated_at)
               VALUES (%s, %s, %s, %s)
               ON DUPLICATE KEY UPDATE response = VALUES(response), updated_at = VALUES(updated_at)""",
            (g.candidate["id"], question["id"], response, now_str()),
        )
    else:
        execute(
            "DELETE FROM answers WHERE candidate_id = %s AND question_id = %s",
            (g.candidate["id"], question["id"]),
        )

    total = query_one("SELECT COUNT(*) AS total FROM questions")["total"]
    answered = query_one(
        """SELECT COUNT(*) AS count FROM answers
           WHERE candidate_id = %s AND CHAR_LENGTH(TRIM(COALESCE(response, ''))) > 0""",
        (g.candidate["id"],),
    )["count"]

    return jsonify(ok=True, answered=answered, total=total)
