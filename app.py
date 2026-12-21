from flask import Flask, render_template

from auth import bp as auth_bp
from config import Config
from db import init_app as init_db_app
from exam import bp as exam_bp
from security import csrf_token, has_permission, load_identity
from upload import bp as upload_bp


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    init_db_app(app)

    app.register_blueprint(auth_bp)
    app.register_blueprint(exam_bp)
    app.register_blueprint(upload_bp)

    app.jinja_env.globals.update(csrf_token=csrf_token, has_permission=has_permission)
    app.before_request(load_identity)

    @app.errorhandler(400)
    def bad_request(error):
        return render_template("error.html", code=400, message="请求已失效，请返回页面重新提交"), 400

    @app.errorhandler(403)
    def forbidden(error):
        return render_template("error.html", code=403, message="当前账号没有访问该页面的权限，请联系超级管理员分配"), 403

    @app.errorhandler(404)
    def not_found(error):
        return render_template("error.html", code=404, message="页面或题目不存在"), 404

    @app.errorhandler(413)
    def too_large(error):
        return render_template("error.html", code=413, message="上传文件过大，单个文件不能超过 8MB"), 413

    @app.errorhandler(500)
    def server_error(error):
        return render_template("error.html", code=500, message="服务器内部错误，请查看控制台日志"), 500

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5002, debug=True)
