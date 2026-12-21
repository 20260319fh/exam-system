# exam-system 在线考试系统

基于 **Flask + MySQL** 的轻量在线考试系统，包含考生答题、管理员后台、题库与批次管理、考生信息与答卷管理等模块。

## 技术栈

- 后端：Python 3 / Flask 3
- 数据库：MySQL（通过 PyMySQL 连接，启动时自动建表并写入演示数据）
- 前端：Jinja2 模板 + 原生 CSS / JavaScript
- 文档/表格处理：openpyxl、python-docx

## 目录结构

```
exam-system/
├── app.py                  # 应用入口，注册蓝图与错误处理
├── auth.py                 # 考生 / 管理员登录认证
├── exam.py                 # 考试答题相关逻辑
├── upload.py               # 题库、批次、考生、账号等后台管理
├── captcha.py              # 验证码生成
├── security.py             # CSRF、登录态与权限校验
├── config.py               # 配置项（环境变量优先）
├── db.py                   # 数据库连接、建表与演示数据初始化
├── requirements.txt        # Python 依赖
├── start.bat               # Windows 启动脚本（运行时输入数据库密码）
├── 启动考试系统.bat         # Windows 启动脚本（同上）
├── static/
│   ├── css/style.css
│   ├── js/exam.js
│   └── uploads/avatars/    # 上传头像存放目录
└── templates/              # 页面模板（登录、后台、考生、答卷等）
```

## 环境要求

- Python 3.11+
- MySQL 5.7 / 8.0（本地已启动，并可连接）

## 快速开始

1. 安装依赖：

   ```bash
   pip install -r requirements.txt
   ```

2. 配置数据库连接（推荐通过环境变量，避免在代码中写入真实密码）：

   | 环境变量 | 说明 | 默认值 |
   | --- | --- | --- |
   | `MYSQL_HOST` | 数据库地址 | `127.0.0.1` |
   | `MYSQL_PORT` | 端口 | `3306` |
   | `MYSQL_USER` | 用户名 | `root` |
   | `MYSQL_PASSWORD` | 数据库密码 | 占位符，需自行设置 |
   | `MYSQL_DATABASE` | 数据库名 | `exam_system` |
   | `SECRET_KEY` | 会话 / 签名密钥 | 占位符，生产环境请改为随机串 |
   | `ADMIN_INIT_PASSWORD` | 首次启动时演示管理员初始密码 | 占位符，首次登录后请修改 |

3. 启动应用：

   ```bash
   python app.py
   ```

   启动后访问：<http://127.0.0.1:5002>

   > 数据库表结构与演示数据会在首次启动时自动初始化。

## 主要功能

- 考生登录与在线答题、答卷提交
- 管理员登录与权限控制
- 题库 / 试卷管理
- 考试批次与考生信息管理
- 答卷记录查看
- 图片上传（头像等，单文件不超过 8MB）
- CSRF 防护与登录态校验

## 安全说明

- 仓库中不包含真实数据库密码与密钥，相关敏感项均通过环境变量注入；
- 演示管理员初始密码请在首次登录后立即修改；
- 本项目为本地演示用途，部署到公网前请更换 `SECRET_KEY`、关闭调试模式并完善访问控制。

## 许可证

仅作学习与演示用途，未附带开源许可证。
