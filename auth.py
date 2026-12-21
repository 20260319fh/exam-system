from flask import Blueprint, Response, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

import captcha
from db import query_one
from security import ADMIN_COOKIE, ADMIN_MAX_AGE, sign_admin, validate_csrf

bp = Blueprint("auth", __name__)


@bp.get("/")
def index():
    if session.get("candidate_id"):
        return redirect(url_for("exam.exam"))
    if g.get("admin"):
        return redirect(url_for("upload.upload_page"))
    return redirect(url_for("auth.login"))


@bp.get("/captcha.svg")
def captcha_image():
    code = captcha.random_code()
    session["captcha_code"] = code
    svg = captcha.render_svg(code)
    response = Response(svg, mimetype="image/svg+xml")
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        validate_csrf()
        id_card = (request.form.get("id_card") or "").strip()
        code = (request.form.get("captcha") or "").strip().upper()
        expected = session.pop("captcha_code", "") or ""
        error = None

        if not code or code != expected:
            error = "验证码错误，请重新输入"
        elif not id_card:
            error = "请输入身份证号"
        else:
            candidate = query_one("SELECT * FROM candidates WHERE id_card = %s", (id_card,))
            if candidate is None:
                error = "该身份证号未登记，请联系考试管理员"
            else:
                # 只写入考生身份，不清空 session，避免把另一个标签里的管理员登录踢下线
                session["candidate_id"] = candidate["id"]
                session.pop("captcha_code", None)
                session.permanent = True
                return redirect(url_for("exam.exam"))

        return _render_login(error=error, id_card=id_card)

    return _render_login()


def _render_login(error=None, id_card=""):
    """渲染登录页时同步生成验证码，图片与 session 中的校验码始终一致。"""
    code = captcha.random_code()
    session["captcha_code"] = code
    return render_template(
        "login.html",
        error=error,
        id_card=id_card,
        captcha_svg=captcha.render_svg(code),
    )


@bp.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    error = None
    username = ""

    if request.method == "POST":
        validate_csrf()
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""

        admin = query_one("SELECT * FROM admins WHERE username = %s", (username,)) if username else None
        if admin is None or not check_password_hash(admin["password_hash"], password):
            error = "账号或密码错误"
        else:
            # 保留考生会话，避免管理员在另一标签登录时把正在考试的考生踢下线
            session["admin_id"] = admin["id"]
            session.permanent = True
            response = redirect(url_for("upload.upload_page"))
            # 管理端会话额外存独立 cookie，考生登录/退出不会影响管理端刷新
            response.set_cookie(
                ADMIN_COOKIE,
                sign_admin(admin["id"]),
                max_age=ADMIN_MAX_AGE,
                httponly=True,
                samesite="Lax",
            )
            return response

    return render_template("admin_login.html", error=error, username=username)


@bp.post("/logout")
def logout():
    validate_csrf()
    session.clear()
    response = redirect(url_for("auth.login"))
    response.delete_cookie(ADMIN_COOKIE)
    return response
