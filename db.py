import json
from datetime import datetime, timedelta, timezone

import pymysql
from flask import current_app, g
from pymysql.cursors import DictCursor
from werkzeug.security import generate_password_hash

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS candidate_batches (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT,
        name VARCHAR(60) NOT NULL,
        paper_id INT UNSIGNED DEFAULT NULL,
        owner_id INT UNSIGNED DEFAULT NULL,
        exam_start_at DATETIME DEFAULT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        KEY idx_batch_paper (paper_id),
        KEY idx_batch_owner (owner_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS candidates (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT,
        batch_id INT UNSIGNED DEFAULT NULL,
        name VARCHAR(40) NOT NULL,
        age TINYINT UNSIGNED NOT NULL DEFAULT 18,
        id_card CHAR(18) NOT NULL,
        ticket_no VARCHAR(32) NOT NULL,
        avatar VARCHAR(255) DEFAULT NULL,
        id_card_image VARCHAR(255) DEFAULT NULL,
        submitted_at DATETIME DEFAULT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uk_id_card (id_card),
        UNIQUE KEY uk_ticket_no (ticket_no),
        KEY idx_batch (batch_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS questions (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT,
        paper_id INT UNSIGNED DEFAULT NULL,
        category VARCHAR(20) NOT NULL,
        qtype VARCHAR(20) NOT NULL,
        title TEXT NOT NULL,
        options TEXT DEFAULT NULL,
        answer TEXT DEFAULT NULL,
        score SMALLINT UNSIGNED NOT NULL DEFAULT 5,
        sort_order INT NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        KEY idx_category (category, sort_order),
        KEY idx_paper (paper_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS answers (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT,
        candidate_id INT UNSIGNED NOT NULL,
        question_id INT UNSIGNED NOT NULL,
        response TEXT DEFAULT NULL,
        updated_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uk_candidate_question (candidate_id, question_id),
        KEY idx_candidate (candidate_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS admins (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT,
        username VARCHAR(40) NOT NULL,
        password_hash VARCHAR(255) NOT NULL,
        permissions VARCHAR(200) NOT NULL DEFAULT '*',
        full_name VARCHAR(40) NOT NULL DEFAULT '',
        id_card CHAR(18) DEFAULT NULL,
        gender VARCHAR(2) NOT NULL DEFAULT '',
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uk_admin_username (username),
        UNIQUE KEY uk_admin_id_card (id_card)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS papers (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT,
        name VARCHAR(80) NOT NULL,
        subject VARCHAR(40) NOT NULL DEFAULT '',
        duration SMALLINT UNSIGNED NOT NULL DEFAULT 90,
        description VARCHAR(255) NOT NULL DEFAULT '',
        owner_id INT UNSIGNED DEFAULT NULL,
        updated_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        KEY idx_paper_owner (owner_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
]

DEMO_QUESTIONS = [
    ("computer", "choice", "在 TCP/IP 协议族中，负责提供面向连接、可靠传输服务的协议是？",
     ["A. UDP", "B. TCP", "C. IP", "D. ICMP"], "B", 5),
    ("computer", "choice", "Linux 中查看某个 systemd 服务运行状态的命令是？",
     ["A. systemctl status nginx", "B. service --list nginx", "C. journalctl start nginx", "D. ps -ef nginx"], "A", 5),
    ("computer", "choice", "以太网的默认 MTU 大小通常是？",
     ["A. 512 字节", "B. 1024 字节", "C. 1500 字节", "D. 9000 字节"], "C", 5),
    ("computer", "short", "简述 VLAN 的作用，并列举两种常见的 VLAN 划分方式。", None, "隔离广播域、提升安全性与管理灵活性；按端口、MAC 地址、协议、子网划分。", 8),
    ("computer", "short", "双网卡 bond 中 mode=1（主备）与 mode=4（802.3ad）有什么区别？", None,
     "mode=1 主备冗余，同一时刻只有一块网卡工作；mode=4 需要交换机支持 LACP，可聚合带宽并具备冗余。", 8),
    ("pending", "choice", "下列哪一项不属于进程调度算法？",
     ["A. 先来先服务", "B. 短作业优先", "C. 时间片轮转", "D. 冒泡排序"], "D", 5),
    ("pending", "short", "服务启动失败时，你会查看哪些日志？说明大致排查顺序。", None,
     "先看 systemctl status 与 journalctl -u <服务>，再查应用日志与 /var/log/messages，结合端口占用、权限、配置语法定位。", 8),
    ("pending", "math", "已知函数 f(x) = x³ - 3x² + 2，求其极值点与极值。", None, "f'(x)=3x²-6x，驻点 x=0、x=2；x=0 取极大值 2，x=2 取极小值 -2。", 12),
    ("pending", "math", "计算定积分 ∫₀¹ (3x² + 2x) dx，并写出计算过程。", None, "原函数 x³ + x²，代入上下限得 1 + 1 = 2。", 10),
]


def beijing_now():
    """统一使用北京时间（UTC+8），不受服务器时区影响。"""
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)


def now_str():
    return beijing_now().strftime("%Y-%m-%d %H:%M:%S")


def migrate_schema(connection):
    """旧库补字段：试题归属试卷、考生归属批次。"""
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
               WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'questions' AND COLUMN_NAME = 'paper_id'""",
            (current_app.config["MYSQL_DATABASE"],),
        )
        if cursor.fetchone() is None:
            cursor.execute("ALTER TABLE questions ADD COLUMN paper_id INT UNSIGNED DEFAULT NULL")

        cursor.execute(
            """SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
               WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'candidates' AND COLUMN_NAME = 'batch_id'""",
            (current_app.config["MYSQL_DATABASE"],),
        )
        if cursor.fetchone() is None:
            cursor.execute("ALTER TABLE candidates ADD COLUMN batch_id INT UNSIGNED DEFAULT NULL")

        cursor.execute(
            """SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
               WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'candidate_batches' AND COLUMN_NAME = 'paper_id'""",
            (current_app.config["MYSQL_DATABASE"],),
        )
        if cursor.fetchone() is None:
            cursor.execute("ALTER TABLE candidate_batches ADD COLUMN paper_id INT UNSIGNED DEFAULT NULL")

        cursor.execute(
            """SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
               WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'candidates' AND COLUMN_NAME = 'submitted_at'""",
            (current_app.config["MYSQL_DATABASE"],),
        )
        if cursor.fetchone() is None:
            cursor.execute("ALTER TABLE candidates ADD COLUMN submitted_at DATETIME DEFAULT NULL")

        cursor.execute(
            """SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
               WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'admins' AND COLUMN_NAME = 'permissions'""",
            (current_app.config["MYSQL_DATABASE"],),
        )
        if cursor.fetchone() is None:
            cursor.execute("ALTER TABLE admins ADD COLUMN permissions VARCHAR(200) NOT NULL DEFAULT '*' AFTER password_hash")

        # 管理员档案字段：姓名、身份证、性别
        for column, ddl in (
            ("full_name", "ALTER TABLE admins ADD COLUMN full_name VARCHAR(40) NOT NULL DEFAULT '' AFTER permissions"),
            ("id_card", "ALTER TABLE admins ADD COLUMN id_card CHAR(18) DEFAULT NULL AFTER full_name"),
            ("gender", "ALTER TABLE admins ADD COLUMN gender VARCHAR(2) NOT NULL DEFAULT '' AFTER id_card"),
        ):
            cursor.execute(
                """SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
                   WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'admins' AND COLUMN_NAME = %s""",
                (current_app.config["MYSQL_DATABASE"], column),
            )
            if cursor.fetchone() is None:
                cursor.execute(ddl)

        cursor.execute(
            """SELECT INDEX_NAME AS name FROM information_schema.STATISTICS
               WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'admins' AND INDEX_NAME = 'uk_admin_id_card'""",
            (current_app.config["MYSQL_DATABASE"],),
        )
        if cursor.fetchone() is None:
            cursor.execute("ALTER TABLE admins ADD UNIQUE KEY uk_admin_id_card (id_card)")

        cursor.execute(
            """SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
               WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'candidate_batches' AND COLUMN_NAME = 'owner_id'""",
            (current_app.config["MYSQL_DATABASE"],),
        )
        if cursor.fetchone() is None:
            cursor.execute("ALTER TABLE candidate_batches ADD COLUMN owner_id INT UNSIGNED DEFAULT NULL AFTER paper_id")

        cursor.execute(
            """SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
               WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'papers' AND COLUMN_NAME = 'owner_id'""",
            (current_app.config["MYSQL_DATABASE"],),
        )
        if cursor.fetchone() is None:
            cursor.execute("ALTER TABLE papers ADD COLUMN owner_id INT UNSIGNED DEFAULT NULL AFTER description")

        cursor.execute(
            """SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
               WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'candidate_batches' AND COLUMN_NAME = 'exam_start_at'""",
            (current_app.config["MYSQL_DATABASE"],),
        )
        if cursor.fetchone() is None:
            cursor.execute("ALTER TABLE candidate_batches ADD COLUMN exam_start_at DATETIME DEFAULT NULL AFTER owner_id")

    first_paper = query_one("SELECT id FROM papers ORDER BY id LIMIT 1")
    if first_paper is not None:
        execute(
            "UPDATE questions SET paper_id = %s WHERE paper_id IS NULL",
            (first_paper["id"],),
        )

    orphan = query_one("SELECT id FROM candidates WHERE batch_id IS NULL LIMIT 1")
    if orphan is not None:
        batch = query_one("SELECT id FROM candidate_batches ORDER BY id LIMIT 1")
        if batch is None:
            execute(
                "INSERT INTO candidate_batches (name, created_at) VALUES (%s, %s)",
                ("批次一", now_str()),
            )
            batch = query_one("SELECT id FROM candidate_batches ORDER BY id LIMIT 1")
        execute(
            "UPDATE candidates SET batch_id = %s WHERE batch_id IS NULL",
            (batch["id"],),
        )



def _connection(database):
    config = current_app.config
    return pymysql.connect(
        host=config["MYSQL_HOST"],
        port=config["MYSQL_PORT"],
        user=config["MYSQL_USER"],
        password=config["MYSQL_PASSWORD"],
        database=database,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=True,
    )


def get_db():
    if "db" not in g:
        g.db = _connection(current_app.config["MYSQL_DATABASE"])
    return g.db


def close_db(exception=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def query_all(sql, params=None):
    with get_db().cursor() as cursor:
        cursor.execute(sql, params or ())
        return cursor.fetchall()


def query_one(sql, params=None):
    with get_db().cursor() as cursor:
        cursor.execute(sql, params or ())
        return cursor.fetchone()


def execute(sql, params=None):
    with get_db().cursor() as cursor:
        cursor.execute(sql, params or ())
        return cursor.lastrowid


def init_db():
    config = current_app.config
    server = pymysql.connect(
        host=config["MYSQL_HOST"],
        port=config["MYSQL_PORT"],
        user=config["MYSQL_USER"],
        password=config["MYSQL_PASSWORD"],
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=True,
    )
    try:
        with server.cursor() as cursor:
            cursor.execute(
                "CREATE DATABASE IF NOT EXISTS `{}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci".format(
                    config["MYSQL_DATABASE"]
                )
            )
    finally:
        server.close()

    connection = get_db()
    with connection.cursor() as cursor:
        for statement in SCHEMA:
            cursor.execute(statement)

    migrate_schema(connection)
    seed_demo_data()


def seed_demo_data():
    if not current_app.config["SEED_DEMO_DATA"]:
        return

    candidate = query_one("SELECT id FROM candidates LIMIT 1")
    if candidate is None:
        batch = query_one("SELECT id FROM candidate_batches ORDER BY id LIMIT 1")
        if batch is None:
            execute(
                "INSERT INTO candidate_batches (name, created_at) VALUES (%s, %s)",
                ("批次一", now_str()),
            )
            batch = query_one("SELECT id FROM candidate_batches ORDER BY id LIMIT 1")
        execute(
            "INSERT INTO candidates (batch_id, name, age, id_card, ticket_no, created_at) VALUES (%s, %s, %s, %s, %s, %s)",
            (batch["id"], "张三", 21, "110101200403150011", "202612001", now_str()),
        )

    admin = query_one("SELECT id FROM admins LIMIT 1")
    if admin is None:
        # 演示管理员初始密码通过环境变量 ADMIN_INIT_PASSWORD 注入；
        # 未设置时使用占位值，部署后请在后台立即修改密码
        import os
        init_password = os.environ.get("ADMIN_INIT_PASSWORD", "change-on-first-login")
        execute(
            "INSERT INTO admins (username, password_hash, created_at) VALUES (%s, %s, %s)",
            ("admin", generate_password_hash(init_password), now_str()),
        )

    paper = query_one("SELECT id FROM papers ORDER BY id LIMIT 1")
    if paper is None:
        execute(
            "INSERT INTO papers (name, subject, duration, description, updated_at) VALUES (%s, %s, %s, %s, %s)",
            ("计算机基础与网络", "计算机", 90, "本场考试包含选择题、简答题与数学大题，请按题目要求作答。", now_str()),
        )
        paper = query_one("SELECT id FROM papers ORDER BY id LIMIT 1")

    question = query_one("SELECT id FROM questions LIMIT 1")
    if question is not None:
        return

    for index, (category, qtype, title, options, answer, score) in enumerate(DEMO_QUESTIONS):
        insert_question(
            category=category,
            qtype=qtype,
            title=title,
            options=options,
            answer=answer,
            score=score,
            sort_order=index,
            paper_id=paper["id"] if paper else None,
        )


def insert_question(category, qtype, title, options, answer, score, sort_order=None, paper_id=None):
    if sort_order is None:
        row = query_one("SELECT COALESCE(MAX(sort_order), -1) + 1 AS next_order FROM questions")
        sort_order = row["next_order"]
    options_json = json.dumps(options, ensure_ascii=False) if options else None
    return execute(
        """INSERT INTO questions (paper_id, category, qtype, title, options, answer, score, sort_order, created_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (paper_id, category, qtype, title, options_json, answer, score, sort_order, now_str()),
    )


def init_app(app):
    app.teardown_appcontext(close_db)
    with app.app_context():
        try:
            init_db()
        except pymysql.err.OperationalError as error:
            print("[数据库连接失败] {}: {}".format(error.args[0], error.args[1] if len(error.args) > 1 else ""))
            print("请确认 MYSQL_PASSWORD / MYSQL_USER / MYSQL_HOST 配置正确，且 MySQL 服务已启动。")
            raise
