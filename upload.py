import csv
import io
import json
import os
import re
import uuid
from datetime import datetime

from werkzeug.security import generate_password_hash

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for

from db import execute, insert_question, now_str, query_all, query_one
from security import (
    ALL_PERMISSIONS,
    PERMISSIONS,
    admin_permissions,
    is_super_admin,
    permission_required,
    validate_csrf,
)

bp = Blueprint("upload", __name__)

CATEGORIES = {"computer": "计算机", "pending": "待定题目"}
QTYPES = {"choice": "选择题", "short": "简答题", "math": "数学大题"}
OPTION_KEYS = ["option_a", "option_b", "option_c", "option_d", "option_e", "option_f"]
CANDIDATE_ALIASES = {
    "name": ("name", "姓名"),
    "age": ("age", "年龄"),
    "id_card": ("id_card", "身份证号", "身份证", "证件号"),
    "ticket_no": ("ticket_no", "准考证号", "准考证"),
}

# Word 试卷格式：一、单项选择题（共40题，每题1分） / 1．题干 / A．选项　　B．选项
DOCX_SECTION = re.compile(r"^[一二三四五六七八九十]+、\s*(.+)")
DOCX_NUMBER = re.compile(r"^(\d+)\s*[．.、]\s*(.*)$")
DOCX_OPTION_SPLIT = re.compile(r"[　\s]+(?=[A-H][．.])")
DOCX_ANSWER_RANGE = re.compile(r"^(\d+)\s*[～~\-－至]\s*(\d+)\s*[：:]\s*(.+)$")
DOCX_JUDGE_ANSWERS = {"√": "A", "✓": "A", "✔": "A", "对": "A", "正确": "A", "×": "B", "✗": "B", "✘": "B", "错": "B", "错误": "B"}
DOCX_ANSWER_HEADINGS = ("参考答案", "标准答案", "答案与评分", "答案及评分")
# 题干括号内直接写答案：1．题干（A） / 41．题干（ABC） / 61．说法。（×）
DOCX_INLINE_JUDGE = re.compile(r"[（(]\s*(√|✓|✔|对|正确|×|✗|✘|错|错误)\s*[）)]")
DOCX_INLINE_LETTERS = re.compile(r"[（(]\s*([A-Ha-h](?:\s*[、,，]?\s*[A-Ha-h])*)\s*[）)]")
DOCX_SHORT_ANSWER = re.compile(r"^(?:参考答案|标准答案|答案|评分要点|答题要点)[：:]\s*(.+)$")


def _pick(record, key):
    for alias in CANDIDATE_ALIASES[key]:
        if alias in record and record[alias] not in (None, ""):
            return str(record[alias]).strip()
    return ""


def _owner_id():
    admin = g.get("admin")
    return admin["id"] if admin else None


def _scope_condition(alias=""):
    """非超级管理员只能操作自己创建的批次与试卷；超级管理员（权限为 *）不受限。"""
    if is_super_admin():
        return None, []
    column = "{}owner_id".format(alias + "." if alias else "")
    return "{} = %s".format(column), [_owner_id()]


def _where(conditions):
    conditions = [condition for condition in conditions if condition]
    return (" WHERE " + " AND ".join(conditions)) if conditions else ""


def _owned_batch(batch_id):
    scope, params = _scope_condition()
    conditions = ["id = %s"] + ([scope] if scope else [])
    return query_one("SELECT * FROM candidate_batches" + _where(conditions), [batch_id] + params)


def _owned_batch_by_name(name):
    scope, params = _scope_condition()
    conditions = ["name = %s"] + ([scope] if scope else [])
    return query_one(
        "SELECT * FROM candidate_batches" + _where(conditions) + " ORDER BY id LIMIT 1",
        [name] + params,
    )


def _owned_paper(paper_id):
    scope, params = _scope_condition()
    conditions = ["id = %s"] + ([scope] if scope else [])
    return query_one("SELECT * FROM papers" + _where(conditions), [paper_id] + params)


def _owned_question(question_id):
    question = query_one("SELECT * FROM questions WHERE id = %s", (question_id,))
    if question is None:
        return None
    if is_super_admin():
        return question
    if not question["paper_id"]:
        return None
    return question if _owned_paper(question["paper_id"]) else None


def _owned_candidate(candidate_id):
    candidate = query_one("SELECT * FROM candidates WHERE id = %s", (candidate_id,))
    if candidate is None:
        return None
    if is_super_admin():
        return candidate
    if not candidate["batch_id"] or not _owned_batch(candidate["batch_id"]):
        return None
    return candidate


def _owned_ids(table, ids):
    """把提交上来的 id 过滤成当前账号有权操作的集合，防止越权改别人数据。"""
    if not ids:
        return []
    if is_super_admin():
        return list(ids)
    placeholders = ",".join(["%s"] * len(ids))
    rows = query_all(
        "SELECT id FROM {} WHERE owner_id = %s AND id IN ({})".format(table, placeholders),
        [_owner_id()] + list(ids),
    )
    return [row["id"] for row in rows]


def _next_ticket_no():
    row = query_one("SELECT COALESCE(MAX(id), 0) AS value FROM candidates")
    return "2026{:04d}".format(int(row["value"]) + 1)


_BATCH_NUMERALS = "一二三四五六七八九十"


def _next_batch_name():
    scope, params = _scope_condition()
    index = query_one("SELECT COUNT(*) AS c FROM candidate_batches" + _where([scope]), params)["c"] + 1
    while True:
        suffix = _BATCH_NUMERALS[index - 1] if index <= len(_BATCH_NUMERALS) else str(index)
        name = "批次" + suffix
        if query_one(
            "SELECT id FROM candidate_batches" + _where(["name = %s", scope]), [name] + params
        ) is None:
            return name
        index += 1


def _batch_name_taken(name, exclude_id=None):
    conditions = ["name = %s"]
    params = [name]
    if exclude_id is not None:
        conditions.append("id <> %s")
        params.append(exclude_id)
    scope, scope_params = _scope_condition()
    if scope:
        conditions.append(scope)
        params.extend(scope_params)
    return query_one("SELECT id FROM candidate_batches" + _where(conditions), params)


def _import_candidates(records, batch_id):
    imported, updated, failed = 0, 0, []

    for index, record in enumerate(records or [], start=1):
        name = _pick(record, "name")
        id_card = _pick(record, "id_card")
        age_text = _pick(record, "age") or "18"
        ticket_no = _pick(record, "ticket_no")
        age = int(age_text) if age_text.isdigit() else 18

        if not name:
            failed.append("第 {} 行：姓名缺失".format(index))
            continue
        if len(id_card) != 18:
            failed.append("第 {} 行：身份证号不是 18 位".format(index))
            continue

        existing = query_one("SELECT * FROM candidates WHERE id_card = %s", (id_card,))
        if existing is not None:
            if not is_super_admin() and not (
                existing["batch_id"] and _owned_batch(existing["batch_id"])
            ):
                failed.append("第 {} 行：身份证号已被其他账号的考生使用".format(index))
                continue
            execute(
                "UPDATE candidates SET name = %s, age = %s, batch_id = %s WHERE id = %s",
                (name, age, batch_id, existing["id"]),
            )
            updated += 1
            continue

        if not ticket_no:
            ticket_no = _next_ticket_no()
        if query_one("SELECT id FROM candidates WHERE ticket_no = %s", (ticket_no,)):
            failed.append("第 {} 行：准考证号 {} 已存在".format(index, ticket_no))
            continue

        execute(
            "INSERT INTO candidates (batch_id, name, age, id_card, ticket_no, created_at) VALUES (%s, %s, %s, %s, %s, %s)",
            (batch_id, name, age, id_card, ticket_no, now_str()),
        )
        imported += 1

    return imported, updated, failed


def _read_excel_candidates(upload):
    from openpyxl import load_workbook

    workbook = load_workbook(filename=io.BytesIO(upload.read()), read_only=True, data_only=True)
    sheet = workbook.active
    rows = sheet.iter_rows(values_only=True)
    headers = [str(cell).strip() if cell is not None else "" for cell in next(rows, [])]

    records = []
    for row in rows:
        if row is None or all(cell in (None, "") for cell in row):
            continue
        records.append({headers[index]: row[index] for index in range(min(len(headers), len(row)))})
    workbook.close()
    return records


def _docx_lines(upload):
    from docx import Document

    document = Document(io.BytesIO(upload.read()))
    lines = [paragraph.text.strip() for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                lines.extend(part.strip() for part in cell.text.splitlines())
    return [line for line in lines if line]


def _docx_section_meta(line):
    heading = DOCX_SECTION.match(line)
    if heading is None:
        return None
    text = heading.group(1)
    if "判断" in text:
        qtype = "judge"
    elif "选择" in text:
        qtype = "choice"
    else:
        qtype = "short"

    score_match = re.search(r"每题\s*(\d+)\s*分", text)
    score = int(score_match.group(1)) if score_match else 5
    return qtype, max(1, min(score, 100))


def _parse_docx_answers(lines):
    answers = {}
    for line in lines:
        ranged = DOCX_ANSWER_RANGE.match(line)
        if ranged is not None:
            start, end = int(ranged.group(1)), int(ranged.group(2))
            tokens = [token for token in re.split(r"[　\s]+", ranged.group(3).strip()) if token]
            for offset, token in enumerate(tokens):
                number = start + offset
                if number > end:
                    break
                answers[number] = token
            continue

        numbered = DOCX_NUMBER.match(line)
        if numbered is not None:
            answers[int(numbered.group(1))] = numbered.group(2).strip()
    return answers


def _split_inline_answer(text):
    """从题干括号里取出答案，并把括号还原成空括号，避免考生直接看到答案。"""
    judge = DOCX_INLINE_JUDGE.search(text)
    if judge is not None:
        return text[: judge.start()] + "（　　）" + text[judge.end():], judge.group(1)

    letters = DOCX_INLINE_LETTERS.search(text)
    if letters is not None:
        answer = re.sub(r"[^A-Ha-h]", "", letters.group(1)).upper()
        return text[: letters.start()] + "（　　）" + text[letters.end():], answer
    return text, ""


def _parse_docx_questions(lines):
    answer_index = None
    for index, line in enumerate(lines):
        # 只有不带冒号的独立标题（如「参考答案与评分要点」）才视为文末答案区；
        # 「参考答案：（1）…」是简答题的作答要点，不能切割正文。
        if line.startswith(DOCX_ANSWER_HEADINGS) and "：" not in line and ":" not in line:
            answer_index = index
            break

    body = lines[:answer_index] if answer_index is not None else list(lines)
    answers = _parse_docx_answers(lines[answer_index:] if answer_index is not None else [])

    records = []
    current = None
    qtype, score = "short", 5

    for line in body:
        meta = _docx_section_meta(line)
        if meta is not None:
            qtype, score = meta
            current = None
            continue

        numbered = DOCX_NUMBER.match(line)
        if numbered is not None:
            title, inline_answer = _split_inline_answer(numbered.group(2).strip())
            current = {
                "number": int(numbered.group(1)),
                "title": title,
                "options": [],
                "qtype": qtype,
                "score": score,
                "inline_answer": inline_answer,
            }
            records.append(current)
            continue

        if current is None:
            continue

        short_answer = DOCX_SHORT_ANSWER.match(line)
        if short_answer is not None and not current["options"]:
            current["inline_answer"] = short_answer.group(1).strip()
            continue

        if DOCX_OPTION_SPLIT.search(line):
            current["options"].extend(part.strip() for part in DOCX_OPTION_SPLIT.split(line) if part.strip())
        elif current["options"]:
            current["options"][-1] = current["options"][-1] + line
        else:
            extra, inline_answer = _split_inline_answer(line)
            if inline_answer and not current["inline_answer"]:
                current["inline_answer"] = inline_answer
            current["title"] = current["title"] + extra

    for record in records:
        record["answer"] = record.get("inline_answer") or answers.get(record["number"], "")
    return records


def _docx_records(upload, category):
    records = []
    for raw in _parse_docx_questions(_docx_lines(upload)):
        qtype = raw["qtype"]
        options = [re.sub(r"^([A-H])[．.]\s*", r"\1. ", option) for option in raw["options"]]
        answer = (raw["answer"] or "").strip()

        if qtype == "judge":
            qtype = "choice"
            options = ["A. 正确", "B. 错误"]
            answer = DOCX_JUDGE_ANSWERS.get(answer, answer)

        records.append(
            {
                "category": category,
                "qtype": qtype,
                "title": raw["title"],
                "options": options if qtype == "choice" else [],
                "answer": answer,
                "score": raw["score"],
            }
        )
    return records


def _save_image(file_storage, subdir):
    filename = file_storage.filename or ""
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in current_app.config["ALLOWED_IMAGE_EXTENSIONS"]:
        return None, "仅支持 PNG / JPG / JPEG / WEBP / GIF 图片"

    folder = os.path.join(current_app.config["UPLOAD_FOLDER"], subdir)
    os.makedirs(folder, exist_ok=True)
    stored_name = "{}.{}".format(uuid.uuid4().hex, extension)
    file_storage.save(os.path.join(folder, stored_name))
    return "uploads/{}/{}".format(subdir, stored_name), None


def _normalize_question(raw):
    category = (raw.get("category") or "").strip()
    qtype = (raw.get("qtype") or "").strip()
    title = (raw.get("title") or "").strip()

    if category not in CATEGORIES:
        return None, "题目类别必须是 computer 或 pending"
    if qtype not in QTYPES:
        return None, "题型必须是 choice / short / math"
    if not title:
        return None, "题干不能为空"

    options = [str(option).strip() for option in (raw.get("options") or []) if str(option).strip()]
    if qtype == "choice" and len(options) < 2:
        return None, "选择题至少需要 2 个选项"

    try:
        score = int(raw.get("score") or 5)
    except (TypeError, ValueError):
        score = 5

    return {
        "category": category,
        "qtype": qtype,
        "title": title,
        "options": options if qtype == "choice" else None,
        "answer": (raw.get("answer") or "").strip() or None,
        "score": max(1, min(score, 100)),
    }, None


def _read_records(upload, keyword):
    extension = upload.filename.rsplit(".", 1)[-1].lower()
    content = upload.read().decode("utf-8-sig")

    if extension == "json":
        data = json.loads(content)
        return data.get(keyword) if isinstance(data, dict) else data
    if extension == "csv":
        if keyword == "questions":
            return [
                {
                    "category": row.get("category"),
                    "qtype": row.get("qtype"),
                    "title": row.get("title"),
                    "options": [row.get(key) or "" for key in OPTION_KEYS],
                    "answer": row.get("answer"),
                    "score": row.get("score"),
                }
                for row in csv.DictReader(io.StringIO(content))
            ]
        return [dict(row) for row in csv.DictReader(io.StringIO(content))]
    raise ValueError("仅支持 .docx / .json / .csv 文件")


def _form_ids():
    return [int(value) for value in request.form.getlist("ids") if str(value).isdigit()]


def _delete_questions(question_ids):
    if not question_ids:
        return 0
    placeholders = ",".join(["%s"] * len(question_ids))
    execute("DELETE FROM answers WHERE question_id IN ({})".format(placeholders), question_ids)
    execute("DELETE FROM questions WHERE id IN ({})".format(placeholders), question_ids)
    return len(question_ids)


def _delete_candidates(candidate_ids):
    if not candidate_ids:
        return 0
    placeholders = ",".join(["%s"] * len(candidate_ids))
    execute("DELETE FROM answers WHERE candidate_id IN ({})".format(placeholders), candidate_ids)
    execute("DELETE FROM candidates WHERE id IN ({})".format(placeholders), candidate_ids)
    return len(candidate_ids)


def _choice_letter(response):
    """把作答或参考答案归一成选项字母串，多选题返回排序去重后的字母（如 ABC）。"""
    match = re.match(r"^\s*([A-Ha-h](?:\s*[、,，]?\s*[A-Ha-h])*)", (response or "").strip())
    if match is None:
        return ""
    return "".join(sorted(set(re.findall(r"[A-Ha-h]", match.group(1).upper()))))


def _batch_results(batch_id):
    """按批次统计考生成绩：选择题自动判分，主观题不计分。"""
    rows = query_all(
        """SELECT a.candidate_id, a.response, q.qtype, q.answer, q.score
           FROM answers a JOIN questions q ON q.id = a.question_id
           WHERE a.candidate_id IN (SELECT id FROM candidates WHERE batch_id = %s)""",
        (batch_id,),
    )

    results = {}
    for row in rows:
        if not (row["response"] or "").strip():
            continue
        entry = results.setdefault(row["candidate_id"], {"score": 0, "answered": 0})
        entry["answered"] += 1
        if row["qtype"] == "choice" and row["answer"]:
            if _choice_letter(row["response"]) == _choice_letter(row["answer"]):
                entry["score"] += row["score"]
    return results


@bp.get("/upload")
@permission_required("candidates")
def upload_page():
    keyword = (request.args.get("keyword") or "").strip()
    scope, params = _scope_condition("b")
    conditions = [scope] if scope else []
    if keyword:
        conditions.append("b.name LIKE %s")
        params.append("%" + keyword + "%")
    sql = """SELECT b.*,
                    (SELECT COUNT(*) FROM candidates c WHERE c.batch_id = b.id) AS candidate_count
             FROM candidate_batches b""" + _where(conditions) + " ORDER BY b.id"

    total_scope, total_params = _scope_condition()
    return render_template(
        "candidates.html",
        active="candidates",
        batches=query_all(sql, params),
        keyword=keyword,
        total=query_one(
            "SELECT COUNT(*) AS c FROM candidate_batches" + _where([total_scope]), total_params
        )["c"],
        admin=g.admin,
    )


@bp.post("/upload/batch")
@permission_required("candidates")
def create_batch():
    validate_csrf()
    name = (request.form.get("name") or "").strip() or _next_batch_name()
    if _batch_name_taken(name):
        flash("批次名称「{}」已存在，请换一个".format(name), "error")
        return redirect(url_for("upload.upload_page"))

    execute(
        "INSERT INTO candidate_batches (name, owner_id, created_at) VALUES (%s, %s, %s)",
        (name, _owner_id(), now_str()),
    )
    flash("批次「{}」已创建，点进去即可导入考生".format(name), "success")
    return redirect(url_for("upload.upload_page"))


@bp.get("/upload/links")
@permission_required("links")
def batch_links():
    keyword = (request.args.get("keyword") or "").strip()
    scope, params = _scope_condition("b")
    conditions = [scope] if scope else []
    if keyword:
        conditions.append("b.name LIKE %s")
        params.append("%" + keyword + "%")
    sql = """SELECT b.*, p.name AS paper_name,
                    (SELECT COUNT(*) FROM candidates c WHERE c.batch_id = b.id) AS candidate_count
             FROM candidate_batches b
             LEFT JOIN papers p ON p.id = b.paper_id""" + _where(conditions) + " ORDER BY b.id"

    total_scope, total_params = _scope_condition()
    paper_scope, paper_params = _scope_condition()
    batch_rows = query_all(sql, params)
    for item in batch_rows:
        item["start_value"] = (
            item["exam_start_at"].strftime("%Y-%m-%dT%H:%M") if item["exam_start_at"] else ""
        )
    return render_template(
        "batch_links.html",
        active="links",
        batches=batch_rows,
        papers=query_all("SELECT id, name FROM papers" + _where([paper_scope]) + " ORDER BY id", paper_params),
        keyword=keyword,
        total=query_one(
            "SELECT COUNT(*) AS c FROM candidate_batches" + _where([total_scope]), total_params
        )["c"],
        admin=g.admin,
    )


@bp.post("/upload/links")
@permission_required("links")
def save_links():
    validate_csrf()
    scope, params = _scope_condition()
    batches = query_all("SELECT id FROM candidate_batches" + _where([scope]) + " ORDER BY id", params)
    if not batches:
        flash("还没有批次，请先在考生信息里创建批次", "error")
        return redirect(url_for("upload.upload_page"))

    updated = 0
    invalid = []
    for batch in batches:
        raw = str(request.form.get("paper_{}".format(batch["id"])) or "").strip()
        paper = _owned_paper(raw) if raw.isdigit() else None

        start_text = str(request.form.get("start_{}".format(batch["id"])) or "").strip()
        start_at = None
        if start_text:
            try:
                start_at = datetime.strptime(start_text, "%Y-%m-%dT%H:%M")
            except ValueError:
                invalid.append(batch["name"])

        execute(
            "UPDATE candidate_batches SET paper_id = %s, exam_start_at = %s WHERE id = %s",
            (paper["id"] if paper else None, start_at, batch["id"]),
        )
        updated += 1

    if invalid:
        flash("批次「{}」的考试时间格式不正确，已忽略".format("、".join(invalid)), "error")

    flash("已保存 {} 个批次的关联试卷".format(updated), "success")
    return redirect(url_for("upload.batch_links"))


@bp.get("/upload/batch/<int:batch_id>")
@permission_required("candidates")
def batch_detail(batch_id):
    batch = _owned_batch(batch_id)
    if batch is None:
        flash("批次不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))

    keyword = (request.args.get("keyword") or "").strip()
    sql = "SELECT * FROM candidates WHERE batch_id = %s"
    params = [batch_id]
    if keyword:
        like = "%" + keyword + "%"
        sql += " AND (name LIKE %s OR id_card LIKE %s OR ticket_no LIKE %s)"
        params.extend([like, like, like])
    sql += " ORDER BY id"

    paper = _owned_paper(batch["paper_id"]) if batch["paper_id"] else None

    return render_template(
        "batch_detail.html",
        active="candidates",
        batch=batch,
        paper=paper,
        candidates=query_all(sql, params),
        results=_batch_results(batch_id),
        keyword=keyword,
        total=query_one("SELECT COUNT(*) AS c FROM candidates WHERE batch_id = %s", (batch_id,))["c"],
        admin=g.admin,
    )


@bp.post("/upload/batch/<int:batch_id>")
@permission_required("candidates")
def save_batch(batch_id):
    validate_csrf()
    batch = _owned_batch(batch_id)
    if batch is None:
        flash("批次不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))

    name = (request.form.get("name") or "").strip()
    if not name:
        flash("批次名称不能为空", "error")
        return redirect(url_for("upload.batch_detail", batch_id=batch_id))
    if _batch_name_taken(name, exclude_id=batch_id):
        flash("批次名称「{}」已存在".format(name), "error")
        return redirect(url_for("upload.batch_detail", batch_id=batch_id))

    execute("UPDATE candidate_batches SET name = %s WHERE id = %s", (name, batch_id))
    flash("批次名称已改为「{}」".format(name), "success")
    return redirect(url_for("upload.batch_detail", batch_id=batch_id))


@bp.post("/upload/batch/<int:batch_id>/delete")
@permission_required("candidates")
def delete_batch(batch_id):
    validate_csrf()
    batch = _owned_batch(batch_id)
    if batch is None:
        flash("批次不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))

    candidate_ids = [row["id"] for row in query_all("SELECT id FROM candidates WHERE batch_id = %s", (batch_id,))]
    _delete_candidates(candidate_ids)
    execute("DELETE FROM candidate_batches WHERE id = %s", (batch_id,))
    flash("批次「{}」及其 {} 名考生已删除".format(batch["name"], len(candidate_ids)), "success")
    return redirect(url_for("upload.upload_page"))


@bp.post("/upload/batches/delete")
@permission_required("candidates")
def delete_batches():
    validate_csrf()
    batch_ids = _owned_ids("candidate_batches", _form_ids())
    if not batch_ids:
        flash("请先勾选要删除的批次", "error")
        return redirect(url_for("upload.upload_page"))

    candidate_count = 0
    for batch_id in batch_ids:
        candidate_ids = [
            row["id"] for row in query_all("SELECT id FROM candidates WHERE batch_id = %s", (batch_id,))
        ]
        candidate_count += _delete_candidates(candidate_ids)

    placeholders = ",".join(["%s"] * len(batch_ids))
    execute("DELETE FROM candidate_batches WHERE id IN ({})".format(placeholders), batch_ids)
    flash("已删除 {} 个批次、{} 名考生".format(len(batch_ids), candidate_count), "success")
    return redirect(url_for("upload.upload_page"))


@bp.post("/upload/batch/<int:batch_id>/candidates/delete")
@permission_required("candidates")
def delete_candidates(batch_id):
    validate_csrf()
    batch = _owned_batch(batch_id)
    if batch is None:
        flash("批次不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))

    candidate_ids = [
        row["id"] for row in query_all(
            "SELECT id FROM candidates WHERE batch_id = %s", (batch_id,)
        )
    ]
    submitted = [value for value in _form_ids() if value in candidate_ids]
    if not submitted:
        flash("请先勾选要删除的考生", "error")
        return redirect(url_for("upload.batch_detail", batch_id=batch_id))

    deleted = _delete_candidates(submitted)
    flash("已删除 {} 名考生（含其答题记录）".format(deleted), "success")
    return redirect(url_for("upload.batch_detail", batch_id=batch_id))


def _candidate_scope(candidate):
    """返回考生所属批次、关联试卷与对应题目列表。"""
    batch = _owned_batch(candidate["batch_id"]) if candidate["batch_id"] else None
    paper = _owned_paper(batch["paper_id"]) if batch and batch["paper_id"] else None
    rows = []
    if paper is not None:
        rows = query_all("SELECT * FROM questions WHERE paper_id = %s ORDER BY sort_order, id", (paper["id"],))
        if not rows:
            paper = None
    if paper is None:
        if is_super_admin():
            rows = query_all("SELECT * FROM questions ORDER BY category, sort_order, id")
        else:
            rows = query_all(
                """SELECT q.* FROM questions q JOIN papers p ON p.id = q.paper_id
                   WHERE p.owner_id = %s ORDER BY q.category, q.sort_order, q.id""",
                (_owner_id(),),
            )
    return batch, paper, rows


@bp.get("/upload/candidate/<int:candidate_id>")
@permission_required("candidates")
def candidate_detail(candidate_id):
    candidate = _owned_candidate(candidate_id)
    if candidate is None:
        flash("考生不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))

    batch, paper, rows = _candidate_scope(candidate)
    answers = {
        item["question_id"]: (item["response"] or "")
        for item in query_all("SELECT question_id, response FROM answers WHERE candidate_id = %s", (candidate_id,))
    }
    total = len(rows)
    answered = len([value for value in answers.values() if value.strip()])
    last_answer = query_one(
        "SELECT MAX(updated_at) AS last_time FROM answers WHERE candidate_id = %s", (candidate_id,)
    )["last_time"]

    objective_score, objective_total = 0, 0
    for row in rows:
        if row["qtype"] != "choice" or not row["answer"]:
            continue
        objective_total += row["score"]
        if _choice_letter(answers.get(row["id"], "")) == _choice_letter(row["answer"]):
            objective_score += row["score"]

    return render_template(
        "candidate_detail.html",
        active="candidates",
        candidate=candidate,
        batch=batch,
        paper=paper,
        total=total,
        answered=answered,
        last_answer=last_answer,
        objective_score=objective_score,
        objective_total=objective_total,
        admin=g.admin,
    )


@bp.get("/upload/candidate/<int:candidate_id>/records")
@permission_required("candidates")
def candidate_records(candidate_id):
    candidate = _owned_candidate(candidate_id)
    if candidate is None:
        flash("考生不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))

    batch, paper, rows = _candidate_scope(candidate)
    answer_map = {
        item["question_id"]: item
        for item in query_all(
            "SELECT question_id, response, updated_at FROM answers WHERE candidate_id = %s", (candidate_id,)
        )
    }

    items = []
    score, total_score, answered = 0, 0, 0
    for index, row in enumerate(rows, start=1):
        answer = answer_map.get(row["id"])
        response = (answer["response"] or "").strip() if answer else ""
        is_choice = row["qtype"] == "choice" and bool(row["answer"])
        correct = None
        if is_choice:
            total_score += row["score"]
            correct = bool(response) and _choice_letter(response) == _choice_letter(row["answer"])
            if correct:
                score += row["score"]
        if response:
            answered += 1
        items.append(
            {
                "number": index,
                "type_label": QTYPES.get(row["qtype"], row["qtype"]),
                "title": row["title"],
                "response": response or "未作答",
                "answered": bool(response),
                "answer": row["answer"] or "—",
                "score": row["score"],
                "updated_at": answer["updated_at"] if answer else "",
                "correct": correct,
            }
        )

    return render_template(
        "candidate_records.html",
        active="candidates",
        candidate=candidate,
        batch=batch,
        paper=paper,
        items=items,
        total=len(items),
        answered=answered,
        score=score,
        total_score=total_score,
        admin=g.admin,
    )


@bp.post("/upload/candidate/<int:candidate_id>/delete")
@permission_required("candidates")
def delete_candidate(candidate_id):
    validate_csrf()
    candidate = _owned_candidate(candidate_id)
    if candidate is None:
        flash("考生不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))

    _delete_candidates([candidate_id])
    flash("考生 {} 已删除".format(candidate["name"]), "success")
    if candidate["batch_id"]:
        return redirect(url_for("upload.batch_detail", batch_id=candidate["batch_id"]))
    return redirect(url_for("upload.upload_page"))


@bp.post("/upload/candidate/<int:candidate_id>/reset")
@permission_required("candidates")
def reset_candidate(candidate_id):
    """把考生的考试状态恢复为未考试，清空作答记录以便重新考试。"""
    validate_csrf()
    candidate = _owned_candidate(candidate_id)
    if candidate is None:
        flash("考生不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))

    execute("DELETE FROM answers WHERE candidate_id = %s", (candidate_id,))
    execute("UPDATE candidates SET submitted_at = NULL WHERE id = %s", (candidate_id,))
    flash("已将 {} 重置为未考试，作答记录已清空，可重新登录考试".format(candidate["name"]), "success")
    if candidate["batch_id"]:
        return redirect(url_for("upload.batch_detail", batch_id=candidate["batch_id"]))
    return redirect(url_for("upload.upload_page"))


@bp.get("/upload/paper")
@permission_required("papers")
def paper_page():
    keyword = (request.args.get("keyword") or "").strip()
    scope, params = _scope_condition("p")
    conditions = [scope] if scope else []
    if keyword:
        conditions.append("p.name LIKE %s")
        params.append("%" + keyword + "%")
    sql = """SELECT p.*, (SELECT COUNT(*) FROM questions q WHERE q.paper_id = p.id) AS question_count
             FROM papers p""" + _where(conditions) + " ORDER BY p.id"

    total_scope, total_params = _scope_condition()
    return render_template(
        "paper_admin.html",
        active="paper",
        papers=query_all(sql, params),
        keyword=keyword,
        total=query_one("SELECT COUNT(*) AS c FROM papers" + _where([total_scope]), total_params)["c"],
        categories=CATEGORIES,
        admin=g.admin,
    )


@bp.get("/upload/paper/<int:paper_id>")
@permission_required("papers")
def paper_detail(paper_id):
    paper = _owned_paper(paper_id)
    if paper is None:
        flash("试卷不存在或已被删除", "error")
        return redirect(url_for("upload.paper_page"))

    keyword = (request.args.get("keyword") or "").strip()
    category = (request.args.get("category") or "").strip()

    sql = "SELECT * FROM questions WHERE paper_id = %s"
    params = [paper_id]
    if keyword:
        sql += " AND title LIKE %s"
        params.append("%" + keyword + "%")
    if category in CATEGORIES:
        sql += " AND category = %s"
        params.append(category)
    sql += " ORDER BY sort_order, id"

    return render_template(
        "paper_detail.html",
        active="paper",
        paper=paper,
        questions=query_all(sql, params),
        paper_total=query_one("SELECT COUNT(*) AS c FROM questions WHERE paper_id = %s", (paper_id,))["c"],
        keyword=keyword,
        category=category,
        categories=CATEGORIES,
        qtypes=QTYPES,
        admin=g.admin,
    )


@bp.get("/upload/question/<int:question_id>")
@permission_required("papers")
def question_detail(question_id):
    question = _owned_question(question_id)
    if question is None:
        flash("试题不存在或已被删除", "error")
        return redirect(url_for("upload.paper_page"))

    paper = _owned_paper(question["paper_id"]) if question["paper_id"] else None

    return render_template(
        "question_detail.html",
        active="paper",
        question=question,
        paper=paper,
        options=json.loads(question["options"]) if question["options"] else [],
        categories=CATEGORIES,
        qtypes=QTYPES,
        admin=g.admin,
    )


@bp.post("/upload/question/<int:question_id>/delete")
@permission_required("papers")
def delete_question(question_id):
    validate_csrf()
    question = _owned_question(question_id)
    if question is None:
        flash("试题不存在或已被删除", "error")
        return redirect(url_for("upload.paper_page"))

    _delete_questions([question_id])
    flash("试题已删除", "success")
    if question["paper_id"]:
        return redirect(url_for("upload.paper_detail", paper_id=question["paper_id"]))
    return redirect(url_for("upload.paper_page"))


@bp.post("/upload/paper/<int:paper_id>/questions/delete")
@permission_required("papers")
def delete_questions(paper_id):
    validate_csrf()
    paper = _owned_paper(paper_id)
    if paper is None:
        flash("试卷不存在或已被删除", "error")
        return redirect(url_for("upload.paper_page"))

    question_ids = [
        row["id"] for row in query_all(
            "SELECT id FROM questions WHERE paper_id = %s", (paper_id,)
        )
    ]
    submitted = [value for value in _form_ids() if value in question_ids]
    if not submitted:
        flash("请先勾选要删除的试题", "error")
        return redirect(url_for("upload.paper_detail", paper_id=paper_id))

    deleted = _delete_questions(submitted)
    flash("已删除 {} 道试题".format(deleted), "success")
    return redirect(url_for("upload.paper_detail", paper_id=paper_id))


@bp.post("/upload/paper")
@permission_required("papers")
def create_paper():
    validate_csrf()
    name = (request.form.get("name") or "").strip()
    subject = (request.form.get("subject") or "").strip()
    description = (request.form.get("description") or "").strip()
    duration_text = str(request.form.get("duration") or "90").strip()
    duration = int(duration_text) if duration_text.isdigit() else 90

    if not name:
        flash("请填写试卷名称", "error")
        return redirect(url_for("upload.paper_page"))

    execute(
        "INSERT INTO papers (name, subject, duration, description, owner_id, updated_at) VALUES (%s, %s, %s, %s, %s, %s)",
        (name, subject, duration, description, _owner_id(), now_str()),
    )
    flash("试卷「{}」已创建".format(name), "success")
    return redirect(url_for("upload.paper_page"))


@bp.post("/upload/paper/<int:paper_id>")
@permission_required("papers")
def save_paper(paper_id):
    validate_csrf()
    paper = _owned_paper(paper_id)
    if paper is None:
        flash("试卷不存在或已被删除", "error")
        return redirect(url_for("upload.paper_page"))

    name = (request.form.get("name") or "").strip()
    subject = (request.form.get("subject") or "").strip()
    description = (request.form.get("description") or "").strip()
    duration_text = str(request.form.get("duration") or "90").strip()
    duration = int(duration_text) if duration_text.isdigit() else 90

    if not name:
        flash("请填写试卷名称", "error")
        return redirect(url_for("upload.paper_detail", paper_id=paper_id))

    execute(
        "UPDATE papers SET name = %s, subject = %s, duration = %s, description = %s, updated_at = %s WHERE id = %s",
        (name, subject, duration, description, now_str(), paper_id),
    )
    flash("试卷信息已保存", "success")
    return redirect(url_for("upload.paper_detail", paper_id=paper_id))


@bp.post("/upload/paper/<int:paper_id>/delete")
@permission_required("papers")
def delete_paper(paper_id):
    validate_csrf()
    paper = _owned_paper(paper_id)
    if paper is None:
        flash("试卷不存在或已被删除", "error")
        return redirect(url_for("upload.paper_page"))

    question_ids = [row["id"] for row in query_all("SELECT id FROM questions WHERE paper_id = %s", (paper_id,))]
    _delete_questions(question_ids)
    execute("DELETE FROM papers WHERE id = %s", (paper_id,))
    flash("试卷「{}」及其 {} 道试题已删除".format(paper["name"], len(question_ids)), "success")
    return redirect(url_for("upload.paper_page"))


@bp.post("/upload/papers/delete")
@permission_required("papers")
def delete_papers():
    validate_csrf()
    paper_ids = _owned_ids("papers", _form_ids())
    if not paper_ids:
        flash("请先勾选要删除的试卷", "error")
        return redirect(url_for("upload.paper_page"))

    question_count = 0
    for paper_id in paper_ids:
        question_ids = [row["id"] for row in query_all("SELECT id FROM questions WHERE paper_id = %s", (paper_id,))]
        question_count += _delete_questions(question_ids)

    placeholders = ",".join(["%s"] * len(paper_ids))
    execute("DELETE FROM papers WHERE id IN ({})".format(placeholders), paper_ids)
    flash("已删除 {} 张试卷、{} 道试题".format(len(paper_ids), question_count), "success")
    return redirect(url_for("upload.paper_page"))


@bp.post("/upload/paper/<int:paper_id>/question")
@permission_required("papers")
def upload_question(paper_id):
    validate_csrf()
    paper = _owned_paper(paper_id)
    if paper is None:
        flash("试卷不存在或已被删除", "error")
        return redirect(url_for("upload.paper_page"))

    options = [request.form.get(key) or "" for key in OPTION_KEYS]
    payload, error = _normalize_question(
        {
            "category": request.form.get("category"),
            "qtype": request.form.get("qtype"),
            "title": request.form.get("title"),
            "options": options,
            "answer": request.form.get("answer"),
            "score": request.form.get("score"),
        }
    )
    if error:
        flash(error, "error")
    else:
        insert_question(**payload, paper_id=paper_id)
        flash("试题已添加到「{}」".format(paper["name"]), "success")
    return redirect(url_for("upload.paper_detail", paper_id=paper_id))


def _import_question_file(paper_id, upload, category):
    extension = upload.filename.rsplit(".", 1)[-1].lower()
    if extension == "docx":
        records = _docx_records(upload, category)
    else:
        records = _read_records(upload, "questions")

    if not records:
        return 0, 0, ["文件中没有解析到试题，请检查文件格式"]

    imported, skipped, failed = 0, 0, []
    for index, record in enumerate(records, start=1):
        payload, error = _normalize_question(record)
        if error:
            failed.append("第 {} 题：{}".format(index, error))
            continue
        if query_one(
            "SELECT id FROM questions WHERE paper_id = %s AND title = %s", (paper_id, payload["title"])
        ):
            skipped += 1
            continue
        insert_question(**payload, paper_id=paper_id)
        imported += 1
    return imported, skipped, failed


@bp.post("/upload/paper/<int:paper_id>/import")
@permission_required("papers")
def import_questions(paper_id):
    validate_csrf()
    paper = _owned_paper(paper_id)
    if paper is None:
        flash("试卷不存在或已被删除", "error")
        return redirect(url_for("upload.paper_page"))

    category = (request.form.get("import_category") or "pending").strip()
    if category not in CATEGORIES:
        category = "pending"

    question_file = request.files.get("question_file")
    if question_file is None or not question_file.filename:
        flash("请选择要导入的试题文件（Word / JSON / CSV）", "error")
        return redirect(url_for("upload.paper_detail", paper_id=paper_id))

    try:
        imported, skipped, failed = _import_question_file(paper_id, question_file, category)
    except Exception as error:
        flash("试题文件解析失败：{}".format(error), "error")
        return redirect(url_for("upload.paper_detail", paper_id=paper_id))

    if imported:
        flash("已向「{}」导入 {} 道试题".format(paper["name"], imported), "success")
    if skipped:
        flash("{} 道试题因题干重复已跳过".format(skipped), "error")
    if failed:
        flash("{} 道未导入（{}）".format(len(failed), "；".join(failed[:3])), "error")
    return redirect(url_for("upload.paper_detail", paper_id=paper_id))


@bp.post("/upload/import-questions")
@permission_required("papers")
def import_questions_any():
    """试卷列表页的批量导入入口：选择目标试卷后导入。"""
    validate_csrf()
    paper_id = str(request.form.get("paper_id") or "").strip()
    paper = _owned_paper(paper_id) if paper_id.isdigit() else None
    if paper is None:
        flash("请选择要导入到的试卷", "error")
        return redirect(url_for("upload.paper_page"))

    category = (request.form.get("import_category") or "pending").strip()
    if category not in CATEGORIES:
        category = "pending"

    question_file = request.files.get("question_file")
    if question_file is None or not question_file.filename:
        flash("请选择要导入的试题文件（Word / JSON / CSV）", "error")
        return redirect(url_for("upload.paper_page"))

    try:
        imported, skipped, failed = _import_question_file(paper["id"], question_file, category)
    except Exception as error:
        flash("试题文件解析失败：{}".format(error), "error")
        return redirect(url_for("upload.paper_page"))

    if imported:
        flash("已向「{}」导入 {} 道试题".format(paper["name"], imported), "success")
    if skipped:
        flash("{} 道试题因题干重复已跳过".format(skipped), "error")
    if failed:
        flash("{} 道未导入（{}）".format(len(failed), "；".join(failed[:3])), "error")
    return redirect(url_for("upload.paper_detail", paper_id=paper["id"]))


def _read_candidate_file(upload):
    extension = upload.filename.rsplit(".", 1)[-1].lower()
    if extension == "csv":
        return [dict(row) for row in csv.DictReader(io.StringIO(upload.read().decode("utf-8-sig")))]
    if extension in ("xlsx", "xlsm"):
        return _read_excel_candidates(upload)
    raise ValueError("仅支持 .xlsx 或 .csv 文件")


@bp.post("/upload/import-candidates")
@permission_required("candidates")
def import_candidates_any():
    """批次列表页的 Excel 入口：选已有批次，或填名称直接新建批次。"""
    validate_csrf()
    new_name = (request.form.get("batch_name") or "").strip()
    batch_id = str(request.form.get("batch_id") or "").strip()
    batch = _owned_batch(batch_id) if batch_id.isdigit() else None

    if new_name:
        if _batch_name_taken(new_name):
            flash("批次名称「{}」已存在".format(new_name), "error")
            return redirect(url_for("upload.upload_page"))
        execute(
            "INSERT INTO candidate_batches (name, owner_id, created_at) VALUES (%s, %s, %s)",
            (new_name, _owner_id(), now_str()),
        )
        batch = _owned_batch_by_name(new_name)
    elif batch is None:
        name = _next_batch_name()
        execute(
            "INSERT INTO candidate_batches (name, owner_id, created_at) VALUES (%s, %s, %s)",
            (name, _owner_id(), now_str()),
        )
        batch = _owned_batch_by_name(name)

    upload = request.files.get("candidate_file")
    if upload is None or not upload.filename:
        flash("请选择要导入的 Excel 或 CSV 文件", "error")
        return redirect(url_for("upload.upload_page"))

    try:
        records = _read_candidate_file(upload)
    except Exception as error:
        flash("文件解析失败：{}".format(error), "error")
        return redirect(url_for("upload.upload_page"))

    if not records:
        flash("文件中没有可导入的数据行", "error")
        return redirect(url_for("upload.upload_page"))

    imported, updated, failed = _import_candidates(records, batch["id"])
    if imported or updated:
        flash("「{}」导入考生 {} 名，更新 {} 名".format(batch["name"], imported, updated), "success")
    if failed:
        flash("{} 行未导入（{}）".format(len(failed), "；".join(failed[:3])), "error")
    return redirect(url_for("upload.batch_detail", batch_id=batch["id"]))


@bp.post("/upload/batch/<int:batch_id>/import-candidates")
@permission_required("candidates")
def import_candidates(batch_id):
    validate_csrf()
    batch = _owned_batch(batch_id)
    if batch is None:
        flash("批次不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))

    upload = request.files.get("candidate_file")
    if upload is None or not upload.filename:
        flash("请选择要导入的 Excel 或 CSV 文件", "error")
        return redirect(url_for("upload.batch_detail", batch_id=batch_id))

    try:
        records = _read_candidate_file(upload)
    except Exception as error:
        flash("文件解析失败：{}".format(error), "error")
        return redirect(url_for("upload.batch_detail", batch_id=batch_id))

    if not records:
        flash("文件中没有可导入的数据行", "error")
        return redirect(url_for("upload.batch_detail", batch_id=batch_id))

    imported, updated, failed = _import_candidates(records, batch_id)
    if imported or updated:
        flash(
            "「{}」导入考生 {} 名，更新 {} 名".format(batch["name"], imported, updated), "success"
        )
    if failed:
        flash("{} 行未导入（{}）".format(len(failed), "；".join(failed[:3])), "error")
    return redirect(url_for("upload.batch_detail", batch_id=batch_id))


@bp.post("/upload/candidate")
@permission_required("candidates")
def save_candidate():
    validate_csrf()
    name = (request.form.get("name") or "").strip()
    id_card = (request.form.get("id_card") or "").strip()
    ticket_no = (request.form.get("ticket_no") or "").strip()
    age_text = str(request.form.get("age") or "18").strip()
    age = int(age_text) if age_text.isdigit() else 18

    batch_id = str(request.form.get("batch_id") or "").strip()
    batch = _owned_batch(batch_id) if batch_id.isdigit() else None
    if batch is None:
        flash("请从批次详情页添加考生", "error")
        return redirect(url_for("upload.upload_page"))
    back = redirect(url_for("upload.batch_detail", batch_id=batch["id"]))

    if not name or not id_card or not ticket_no:
        flash("姓名、身份证号、准考证号都必须填写", "error")
        return back
    if len(id_card) != 18:
        flash("身份证号应为 18 位", "error")
        return back

    avatar_path = None
    avatar_file = request.files.get("avatar")
    if avatar_file is not None and avatar_file.filename:
        avatar_path, error = _save_image(avatar_file, "avatars")
        if error:
            flash(error, "error")
            return back

    existing = query_one("SELECT * FROM candidates WHERE id_card = %s", (id_card,))
    ticket_owner = query_one("SELECT id FROM candidates WHERE ticket_no = %s", (ticket_no,))

    if existing is None:
        execute(
            """INSERT INTO candidates (batch_id, name, age, id_card, ticket_no, avatar, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (batch["id"], name, age, id_card, ticket_no, avatar_path, now_str()),
        )
        flash("考生 {} 已加入「{}」，可直接用身份证号登录".format(name, batch["name"]), "success")
        return back

    if ticket_owner is not None and ticket_owner["id"] != existing["id"]:
        flash("该准考证号已被其他考生占用", "error")
        return back
    if not is_super_admin() and not (
        existing["batch_id"] and _owned_batch(existing["batch_id"])
    ):
        flash("该身份证号已被其他账号的考生使用", "error")
        return back

    execute(
        """UPDATE candidates
           SET batch_id = %s, name = %s, age = %s, ticket_no = %s, avatar = COALESCE(%s, avatar)
           WHERE id = %s""",
        (batch["id"], name, age, ticket_no, avatar_path, existing["id"]),
    )
    flash("{} 的信息已更新".format(name), "success")
    return back


def _selected_permissions():
    return [key for key in PERMISSIONS if request.form.get("perm_{}".format(key))]


def _accounts_with_permission(permission):
    rows = query_all("SELECT id, permissions FROM admins")
    return [
        row for row in rows
        if row["permissions"] == "*" or permission in (row["permissions"] or "").split(",")
    ]


def _account_values():
    return {
        "username": (request.form.get("username") or "").strip(),
        "full_name": (request.form.get("full_name") or "").strip(),
        "id_card": (request.form.get("id_card") or "").strip().upper(),
        "gender": (request.form.get("gender") or "").strip(),
    }


def _account_error(values, password, selected, creating):
    """账号表单校验，返回第一条错误信息。"""
    if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", values["username"]):
        return "账号需为 3-20 位字母、数字或下划线"
    if creating and len(password) < 6:
        return "初始密码至少 6 位"
    if password and len(password) < 6:
        return "新密码至少 6 位"
    if creating and not values["full_name"]:
        return "请填写姓名"
    if creating and not values["id_card"]:
        return "请填写身份证号"
    if values["id_card"] and not re.fullmatch(r"\d{17}[\dX]", values["id_card"]):
        return "身份证号应为 18 位，最后一位可以是 X"
    if creating and values["gender"] not in ("男", "女"):
        return "请选择性别"
    if not selected:
        return "请至少为该账号勾选一项权限"
    return None


def _render_account_form(mode, account, granted, error):
    return render_template(
        "accounts_form.html",
        admin=g.admin,
        active="accounts",
        mode=mode,
        account=account,
        granted=granted,
        permission_options=PERMISSIONS,
        error=error,
    )


@bp.get("/upload/accounts")
@permission_required("accounts")
def accounts_page():
    keyword = (request.args.get("keyword") or "").strip()
    sql = "SELECT id, username, full_name, id_card, gender, permissions, created_at FROM admins"
    params = []
    if keyword:
        sql += " WHERE username LIKE %s"
        params.append("%" + keyword + "%")
    sql += " ORDER BY id"

    rows = []
    for account in query_all(sql, params or None):
        perms = admin_permissions(account)
        rows.append({
            "id": account["id"],
            "username": account["username"],
            "full_name": account["full_name"],
            "id_card": account["id_card"],
            "gender": account["gender"],
            "created_at": account["created_at"],
            "perm_labels": [PERMISSIONS[key][0] for key in PERMISSIONS if key in perms],
            "all": account["permissions"] == "*",
            "is_self": account["id"] == g.admin["id"],
            "locked": account["permissions"] == ALL_PERMISSIONS and not is_super_admin(),
        })

    return render_template(
        "accounts.html",
        admin=g.admin,
        active="accounts",
        rows=rows,
        keyword=keyword,
    )


@bp.get("/upload/accounts/new")
@permission_required("accounts")
def account_new_page():
    return _render_account_form(
        "create",
        {"username": "", "full_name": "", "id_card": "", "gender": ""},
        ["candidates"],
        None,
    )


@bp.get("/upload/accounts/<int:admin_id>/edit")
@permission_required("accounts")
def account_edit_page(admin_id):
    account = query_one("SELECT * FROM admins WHERE id = %s", (admin_id,))
    if account is None:
        flash("账号不存在", "error")
        return redirect(url_for("upload.accounts_page"))
    if account["permissions"] == ALL_PERMISSIONS and not is_super_admin():
        flash("超级管理员账号只能由 admin 本人修改", "error")
        return redirect(url_for("upload.accounts_page"))

    granted = [key for key in PERMISSIONS if key in admin_permissions(account)]
    return _render_account_form("edit", account, granted, None)


@bp.post("/upload/accounts")
@permission_required("accounts")
def create_account():
    validate_csrf()
    values = _account_values()
    password = request.form.get("password") or ""
    selected = _selected_permissions()

    error = _account_error(values, password, selected, creating=True)
    if error is None and query_one("SELECT id FROM admins WHERE username = %s", (values["username"],)):
        error = "账号「{}」已存在".format(values["username"])
    if error is None and query_one("SELECT id FROM admins WHERE id_card = %s", (values["id_card"],)):
        error = "身份证号已被其他管理员账号使用"
    if error:
        return _render_account_form("create", values, selected, error), 400

    execute(
        """INSERT INTO admins (username, password_hash, permissions, full_name, id_card, gender, created_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (
            values["username"],
            generate_password_hash(password),
            ",".join(selected),
            values["full_name"],
            values["id_card"],
            values["gender"],
            now_str(),
        ),
    )
    flash("账号「{}」已创建，权限：{}".format(
        values["username"], "、".join(PERMISSIONS[key][0] for key in selected)), "success")
    return redirect(url_for("upload.accounts_page"))


@bp.post("/upload/accounts/<int:admin_id>/update")
@permission_required("accounts")
def update_account(admin_id):
    validate_csrf()
    account = query_one("SELECT * FROM admins WHERE id = %s", (admin_id,))
    if account is None:
        flash("账号不存在", "error")
        return redirect(url_for("upload.accounts_page"))
    if account["permissions"] == ALL_PERMISSIONS and not is_super_admin():
        flash("超级管理员账号只能由 admin 本人修改", "error")
        return redirect(url_for("upload.accounts_page"))

    values = _account_values()
    values["id"] = admin_id
    password = request.form.get("password") or ""
    selected = _selected_permissions()

    error = _account_error(values, password, selected, creating=False)
    if error is None and admin_id == g.admin["id"] and "accounts" not in selected:
        error = "不能移除当前登录账号的「账号管理」权限"
    if error is None and query_one(
        "SELECT id FROM admins WHERE username = %s AND id <> %s", (values["username"], admin_id)
    ):
        error = "账号「{}」已被占用".format(values["username"])
    if error is None and values["id_card"] and query_one(
        "SELECT id FROM admins WHERE id_card = %s AND id <> %s", (values["id_card"], admin_id)
    ):
        error = "身份证号已被其他管理员账号使用"
    if error:
        return _render_account_form("edit", values, selected, error), 400

    execute(
        """UPDATE admins SET username = %s, permissions = %s, full_name = %s, id_card = %s, gender = %s
           WHERE id = %s""",
        (values["username"], ",".join(selected), values["full_name"],
         values["id_card"] or None, values["gender"], admin_id),
    )
    if password:
        execute(
            "UPDATE admins SET password_hash = %s WHERE id = %s",
            (generate_password_hash(password), admin_id),
        )

    if admin_id == g.admin["id"]:
        flash("账号信息已更新" + ("，密码已修改，下次登录请使用新密码" if password else ""), "success")
    else:
        flash("账号「{}」已更新".format(values["username"]), "success")
    return redirect(url_for("upload.accounts_page"))


@bp.post("/upload/accounts/<int:admin_id>/delete")
@permission_required("accounts")
def delete_account(admin_id):
    validate_csrf()
    account = query_one("SELECT * FROM admins WHERE id = %s", (admin_id,))
    if account is None:
        flash("账号不存在", "error")
        return redirect(url_for("upload.accounts_page"))
    if admin_id == g.admin["id"]:
        flash("不能删除当前登录的账号", "error")
        return redirect(url_for("upload.accounts_page"))
    if account["permissions"] == ALL_PERMISSIONS and not is_super_admin():
        flash("超级管理员账号只能由 admin 本人删除", "error")
        return redirect(url_for("upload.accounts_page"))

    privileged = [row for row in _accounts_with_permission("accounts") if row["id"] != admin_id]
    if not privileged:
        flash("至少要保留一个拥有「账号管理」权限的管理员", "error")
        return redirect(url_for("upload.accounts_page"))

    execute("DELETE FROM admins WHERE id = %s", (admin_id,))
    flash("账号「{}」已删除".format(account["username"]), "success")
    return redirect(url_for("upload.accounts_page"))


def _id_card_from_name(filename):
    """从「姓名-身份证号.jpg」这类文件名里取出身份证号。"""
    stem = (filename or "").rsplit(".", 1)[0]
    match = re.search(r"(\d{17}[\dXx])", stem)
    return match.group(1).upper() if match else ""


@bp.post("/upload/batch/<int:batch_id>/avatars")
@permission_required("candidates")
def upload_batch_avatars(batch_id):
    """批量上传头像：文件名用「姓名-身份证号.jpg」，按身份证匹配本批次考生。"""
    validate_csrf()
    batch = _owned_batch(batch_id)
    if batch is None:
        flash("批次不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))
    back = redirect(url_for("upload.batch_detail", batch_id=batch_id))

    files = [item for item in request.files.getlist("avatar_files") if item and item.filename]
    if not files:
        flash("请选择要上传的头像文件（可多选）", "error")
        return back

    updated, unmatched, failed = 0, [], []
    for upload in files:
        id_card = _id_card_from_name(upload.filename)
        if not id_card:
            failed.append(upload.filename)
            continue

        candidate = query_one(
            "SELECT id FROM candidates WHERE id_card = %s AND batch_id = %s", (id_card, batch_id)
        )
        if candidate is None:
            unmatched.append(upload.filename)
            continue

        path, error = _save_image(upload, "avatars")
        if error:
            failed.append(upload.filename)
            continue

        execute("UPDATE candidates SET avatar = %s WHERE id = %s", (path, candidate["id"]))
        updated += 1

    if updated:
        flash("已更新 {} 名考生的头像".format(updated), "success")
    if unmatched:
        flash("{} 个头像在本批次找不到对应身份证：{}".format(
            len(unmatched), "、".join(unmatched[:3]) + ("…" if len(unmatched) > 3 else "")), "error")
    if failed:
        flash("{} 个文件命名不规范或格式不支持：{}".format(
            len(failed), "、".join(failed[:3]) + ("…" if len(failed) > 3 else "")), "error")
    return back


@bp.post("/upload/candidate/<int:candidate_id>/avatar")
@permission_required("candidates")
def update_candidate_avatar(candidate_id):
    """考生详情页点击头像即可更换头像。"""
    validate_csrf()
    candidate = _owned_candidate(candidate_id)
    if candidate is None:
        flash("考生不存在或已被删除", "error")
        return redirect(url_for("upload.upload_page"))

    upload = request.files.get("avatar")
    if upload is None or not upload.filename:
        flash("请选择一张头像图片", "error")
        return redirect(url_for("upload.candidate_detail", candidate_id=candidate_id))

    path, error = _save_image(upload, "avatars")
    if error:
        flash(error, "error")
    else:
        execute("UPDATE candidates SET avatar = %s WHERE id = %s", (path, candidate_id))
        flash("{} 的头像已更新".format(candidate["name"]), "success")
    return redirect(url_for("upload.candidate_detail", candidate_id=candidate_id))
