import secrets
from functools import wraps

from flask import abort, current_app, g, redirect, request, session, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from db import query_one

ADMIN_COOKIE = "exam_admin_token"
ADMIN_MAX_AGE = 8 * 3600

# 管理端可分配的功能权限：键 -> (名称, 说明)
PERMISSIONS = {
    "candidates": ("考生信息", "批次、考生名单、成绩与答题记录"),
    "papers": ("试卷信息", "试卷设置、试题维护与 Word 导入"),
    "links": ("考生关联试卷", "批次绑定试卷，决定考生考哪套题"),
    "accounts": ("账号管理", "新增管理员并给账号分配权限"),
}
ALL_PERMISSIONS = "*"


def _admin_serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="exam-admin-session")


def sign_admin(admin_id):
    return _admin_serializer().dumps(admin_id)


def read_admin_token():
    """管理员会话独立存 cookie，考生登录/退出不会把管理端踢下线。"""
    token = request.cookies.get(ADMIN_COOKIE)
    if not token:
        return None
    try:
        return _admin_serializer().loads(token, max_age=ADMIN_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None


def csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf():
    token = request.form.get("_csrf_token") or request.headers.get("X-CSRF-Token")
    if not token or token != session.get("_csrf_token"):
        abort(400)


def load_identity():
    g.candidate = None
    g.admin = None

    candidate_id = session.get("candidate_id")
    if candidate_id:
        g.candidate = query_one("SELECT * FROM candidates WHERE id = %s", (candidate_id,))
        if g.candidate is None:
            session.pop("candidate_id", None)

    admin_id = session.get("admin_id") or read_admin_token()
    if admin_id:
        g.admin = query_one(
            "SELECT id, username, created_at, permissions FROM admins WHERE id = %s",
            (admin_id,),
        )
        if g.admin is None:
            session.pop("admin_id", None)


def admin_permissions(admin):
    """把账号的权限字段解析成权限集合，* 表示全部权限。"""
    if not admin:
        return set()
    raw = (admin.get("permissions") or "").strip()
    if raw == ALL_PERMISSIONS:
        return set(PERMISSIONS)
    return {item for item in raw.split(",") if item in PERMISSIONS}


def is_super_admin(admin=None):
    """权限为 * 的账号是超级管理员，能看到并管理所有账号的数据。"""
    target = admin if admin is not None else g.get("admin")
    if not target:
        return False
    return (target.get("permissions") or "").strip() == ALL_PERMISSIONS


def has_permission(name):
    return name in admin_permissions(g.get("admin"))


def permission_required(name):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not g.get("admin"):
                return redirect(url_for("auth.admin_login"))
            if not has_permission(name):
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


ADMIN_PAGES = (
    ("candidates", "upload.upload_page"),
    ("papers", "upload.paper_page"),
    ("links", "upload.batch_links"),
    ("accounts", "upload.accounts_page"),
)


def admin_home_url(admin=None):
    """返回该管理员有权访问的第一个管理页面，避免无权限时来回跳转。"""
    perms = admin_permissions(admin if admin is not None else g.get("admin"))
    for key, endpoint in ADMIN_PAGES:
        if key in perms:
            return url_for(endpoint)
    return None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("candidate_id"):
            if g.get("admin"):
                return redirect(admin_home_url() or url_for("auth.admin_login"))
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.get("admin"):
            return redirect(url_for("auth.admin_login"))
        return view(*args, **kwargs)

    return wrapped
