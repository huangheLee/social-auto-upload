import asyncio
from hmac import compare_digest, digest
import ipaddress
import json
import os
from secrets import token_bytes
import sqlite3
import socket
import threading
import uuid
from pathlib import Path
from queue import Empty, Queue
from dotenv import dotenv_values
from flask import Flask, abort, g, request, jsonify, Response, make_response, redirect, render_template, send_from_directory, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
from werkzeug.utils import secure_filename
import conf
from conf import BASE_DIR
from db.createTable import initialize_legacy_database
from sau_accounts import group_folder_names
from sau_users import authenticate_user, delete_user, has_managed_users, load_session_user, save_user, user_directory
from sau_web import (
    PUBLISH_REPLAY_ENDPOINTS, PUBLISH_REPLAY_HEADER, account_name, legacy_path, migrate_flat_cookies,
    restore_task_queue, start_account_scheduler, web,
)
from utils.task_diagnostics import redact_task_output

app = Flask(__name__)
DEFAULT_PUBLIC_WEB_HOST = "publish.zijing.org.cn"
WEB_SESSION_COOKIE = "sau_workspace_session"
WEB_SESSION_SECONDS = 12 * 60 * 60
web_session_key = token_bytes(32)
web_sessions = URLSafeTimedSerializer(web_session_key, salt="sau-workspace")

app.register_blueprint(web)

# Current CLI platforms support large videos. Legacy endpoints keep their previous limit.
app.config["MAX_CONTENT_LENGTH"] = 21 * 1024 ** 3


def web_setting(key, default=""):
    return os.environ.get(key, app.config.get(key, getattr(conf, key, default)))


def web_credentials():
    return web_setting("SAU_WEB_USERNAME"), web_setting("SAU_WEB_PASSWORD")


def session_stamp(username, password):
    return digest(web_session_key, f"{username}\0{password}".encode(), "sha256").hex()


def workspace_session(username, password):
    try:
        stamp = web_sessions.loads(request.cookies.get(WEB_SESSION_COOKIE, ""), max_age=WEB_SESSION_SECONDS)
    except BadData:
        return None
    if isinstance(stamp, str) and username and password and compare_digest(stamp, session_stamp(username, password)):
        return {"username": username, "admin": True}
    if isinstance(stamp, dict):
        return load_session_user(BASE_DIR, stamp)
    return None


@app.before_request
def protect_local_requests():
    host = request.host.split(":")[0].lower()
    public_host = web_setting("SAU_WEB_PUBLIC_HOST", DEFAULT_PUBLIC_WEB_HOST).strip().lower()
    origin = request.headers.get("Origin")
    allowed_origins = {
        f"http://{request.host}",
        f"https://{request.host}",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        f"http://{public_host}",
        f"https://{public_host}",
    }
    peer = ipaddress.ip_address(request.remote_addr or "0.0.0.0")
    container_peer = os.getenv("SAU_WEB_CONTAINER") == "1" and peer.is_private
    if (not (peer.is_loopback or container_peer)
            or host not in {"localhost", "127.0.0.1", public_host}
            or request.headers.get("Sec-Fetch-Site") == "cross-site"
            or (origin and origin not in allowed_origins)):
        return jsonify(error="仅支持本机访问"), 403
    expected_user, expected_password = web_credentials()
    if host == public_host:
        if not expected_user or not expected_password:
            return jsonify(error="管理员尚未配置 Web 登录账号和密码"), 503
    login_required = bool(expected_user or expected_password) or has_managed_users(BASE_DIR)
    if expected_user or expected_password:
        if not expected_user or not expected_password:
            return jsonify(error="Web 登录账号和密码必须同时配置"), 503
    health_probe = request.endpoint == "web_health" and peer.is_loopback and host in {"localhost", "127.0.0.1"}
    # The publish handlers validate a one-time credential scoped to one stored job.
    publish_replay = request.endpoint in PUBLISH_REPLAY_ENDPOINTS and PUBLISH_REPLAY_HEADER in request.headers
    if login_required and not (health_probe or publish_replay):
        g.workspace_identity = workspace_session(expected_user, expected_password)
        if request.endpoint not in {"web_sign_in", "web_sign_out"} and not g.workspace_identity:
            if request.endpoint == "index":
                return redirect(url_for("web_sign_in")), 302, {"Cache-Control": "no-store"}
            return jsonify(error="请登录工作台"), 401, {"Cache-Control": "no-store"}
        if g.workspace_identity and not g.workspace_identity.get("admin"):
            g.workspace_user = g.workspace_identity
            if request.blueprint != "sau_web" and request.endpoint not in {
                "index", "custom_static", "static", "favicon", "vite_svg",
                "web_access", "web_sign_in", "web_sign_out",
            }:
                return jsonify(error="此功能需要管理员权限"), 403
    if request.blueprint != "sau_web":
        request.max_content_length = 160 * 1024 * 1024


@app.get("/web/access")
def web_access():
    identity = getattr(g, "workspace_identity", None)
    headers = {"Cache-Control": "no-store", "X-SAU-Session": "active" if identity else "disabled"}
    if identity:
        headers["X-SAU-Role"] = "admin" if identity.get("admin") else "member"
        if not identity.get("admin"):
            headers["X-SAU-Menus"] = json.dumps(identity["menus"])
            headers["X-SAU-Default-Group"] = json.dumps(identity["default_group_id"])
    return "", 204, headers


@app.route("/web/operations/restart", methods=["GET", "POST"], defaults={"command": b"restart\n"})
@app.post("/web/operations/stop-browsers", defaults={"command": b"stop-browsers\n"})
def container_operations(command):
    identity = getattr(g, "workspace_identity", None)
    if not identity or not identity.get("admin"):
        abort(403)
    if request.method == "POST" and request.headers.get("X-SAU-Web") != "1":
        abort(403)
    command = command if request.method == "POST" else b"status\n"
    socket_path = web_setting("SAU_RESTART_SOCKET", "/run/sau-ops/worker.sock")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as worker:
            worker.settimeout(3)
            worker.connect(socket_path)
            worker.sendall(command)
            with worker.makefile("rb") as response:
                result = json.loads(response.readline(512 * 1024))
    except (OSError, ValueError):
        return jsonify(error="无法连接宿主机运维服务"), 503, {"Cache-Control": "no-store"}
    if isinstance(result.get("log"), str):
        result["log"] = redact_task_output(result["log"])
    status = 503 if "error" in result else (202 if request.method == "POST" else 200)
    return jsonify(result), status, {"Cache-Control": "no-store"}


@app.route("/web/users", methods=["GET", "POST"])
@app.route("/web/users/<int:user_id>", methods=["PUT", "DELETE"])
def manage_users(user_id=None):
    identity = getattr(g, "workspace_identity", None)
    if not identity or not identity.get("admin"):
        abort(403)
    if request.method == "GET":
        return jsonify(user_directory(BASE_DIR)), 200, {"Cache-Control": "no-store"}
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    if request.method == "DELETE":
        if not delete_user(BASE_DIR, user_id):
            return jsonify(error="用户不存在"), 404
        return "", 204
    request.max_content_length = 16 * 1024
    try:
        user = save_user(BASE_DIR, request.get_json(silent=True), identity["username"], user_id)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except LookupError as exc:
        return jsonify(error=str(exc)), 404
    return jsonify(user), (201 if user_id is None else 200)


@app.get("/web/health")
def web_health():
    return "", 204


@app.route("/sign-in", methods=["GET", "POST"])
def web_sign_in():
    username, password = web_credentials()
    if getattr(g, "workspace_identity", None) or (not username and not has_managed_users(BASE_DIR)):
        return redirect("/"), 303, {"Cache-Control": "no-store"}
    error = None
    if request.method == "POST":
        request.max_content_length = 8 * 1024
        username_ok = compare_digest(request.form.get("username", "").encode(), username.encode())
        password_ok = compare_digest(request.form.get("password", "").encode(), password.encode())
        if username and password and username_ok and password_ok:
            credentials = session_stamp(username, password)
        else:
            credentials = authenticate_user(BASE_DIR, request.form.get("username", ""), request.form.get("password", ""))
        if credentials:
            response = redirect("/", 303)
            response.set_cookie(
                WEB_SESSION_COOKIE, web_sessions.dumps(credentials),
                max_age=WEB_SESSION_SECONDS, httponly=True, samesite="Lax",
                secure=request.is_secure or request.headers.get("X-Forwarded-Proto") == "https",
            )
            response.headers["Cache-Control"] = "no-store"
            return response
        error = "账号或密码错误，请重试。"
    response = make_response(render_template("sign_in.html", error=error), 401 if error else 200)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@app.post("/sign-out")
def web_sign_out():
    response = redirect(url_for("web_sign_in"), 303)
    response.delete_cookie(WEB_SESSION_COOKIE, httponly=True, samesite="Lax",
                           secure=request.is_secure or request.headers.get("X-Forwarded-Proto") == "https")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(413)
def upload_too_large(_error):
    return jsonify(error="上传文件超过大小限制"), 413

# 获取当前目录（假设 index.html 和 assets 在这里）
current_dir = os.path.dirname(os.path.abspath(__file__))

# 处理所有静态资源请求（未来打包用）
@app.route('/assets/<filename>')
def custom_static(filename):
    return send_from_directory(frontend_directory() / "assets", filename)


def frontend_directory():
    dist = Path(current_dir) / "sau_frontend" / "dist"
    return dist if (dist / "index.html").is_file() else Path(current_dir)

# 处理 favicon.ico 静态资源（未来打包用）
@app.route('/favicon.ico')
def favicon():
    return vite_svg()

@app.route('/vite.svg')
def vite_svg():
    directory = frontend_directory()
    return send_from_directory(directory if (directory / "vite.svg").is_file() else directory / "assets", "vite.svg")

# （未来打包用）
@app.route('/')
def index():  # put application's code here
    directory = frontend_directory()
    if not (directory / "index.html").is_file():
        return "请先在 sau_frontend 运行 npm install 和 npm run build", 503
    return send_from_directory(directory, "index.html")

def grouped_material_name(filename):
    raw_group = request.form.get("group_id")
    group_id = int(raw_group) if raw_group is not None else 0
    group, = group_folder_names(BASE_DIR, [group_id])
    return (Path(group) / filename).as_posix()


@app.route('/upload', methods=['POST'])
def upload_file():
    if 'file' not in request.files:
        return jsonify({
            "code": 400,
            "data": None,
            "msg": "No file part in the request"
        }), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({
            "code": 400,
            "data": None,
            "msg": "No selected file"
        }), 400
    try:
        # 保存文件到指定位置
        uuid_v1 = uuid.uuid1()
        print(f"UUID v1: {uuid_v1}")
        safe_name = secure_filename(file.filename)
        if not safe_name:
            return jsonify({"code": 400, "data": None, "msg": "Invalid filename"}), 400
        relative_name = grouped_material_name(f"{uuid_v1}_{safe_name}")
        filepath = Path(BASE_DIR / "videoFile" / relative_name)
        filepath.parent.mkdir(parents=True, exist_ok=True)
        file.save(filepath)
        return jsonify({"code":200,"msg": "File uploaded successfully", "data": relative_name}), 200
    except ValueError as e:
        return jsonify(code=400, msg=str(e), data=None), 400
    except Exception as e:
        return jsonify({"code":500,"msg": str(e),"data":None}), 500

@app.route('/getFile', methods=['GET'])
def get_file():
    # 获取 filename 参数
    filename = request.args.get('filename')

    if not filename:
        return jsonify({"code": 400, "msg": "filename is required", "data": None}), 400

    # 防止路径穿越攻击
    if '..' in filename.split('/') or filename.startswith('/'):
        return jsonify({"code": 400, "msg": "Invalid filename", "data": None}), 400

    if legacy_path("videoFile", filename, BASE_DIR) is None:
        return jsonify(code=404, msg="File not found", data=None), 404
    return send_from_directory(Path(BASE_DIR) / "videoFile", filename)


@app.route('/uploadSave', methods=['POST'])
def upload_save():
    if 'file' not in request.files:
        return jsonify({
            "code": 400,
            "data": None,
            "msg": "No file part in the request"
        }), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({
            "code": 400,
            "data": None,
            "msg": "No selected file"
        }), 400

    # 获取表单中的自定义文件名（可选）
    custom_filename = request.form.get('filename', None)
    if custom_filename:
        filename = secure_filename(custom_filename + "." + file.filename.split('.')[-1])
    else:
        filename = secure_filename(file.filename)
    if not filename:
        return jsonify({"code": 400, "data": None, "msg": "Invalid filename"}), 400

    try:
        # 生成 UUID v1
        uuid_v1 = uuid.uuid1()
        print(f"UUID v1: {uuid_v1}")

        # 构造文件名和路径
        final_filename = grouped_material_name(f"{uuid_v1}_{filename}")
        filepath = Path(BASE_DIR / "videoFile" / final_filename)

        # 保存文件
        filepath.parent.mkdir(parents=True, exist_ok=True)
        file.save(filepath)

        with sqlite3.connect(Path(BASE_DIR / "db" / "database.db")) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                                INSERT INTO file_records (filename, filesize, file_path)
            VALUES (?, ?, ?)
                                ''', (filename, round(float(os.path.getsize(filepath)) / (1024 * 1024),2), final_filename))
            conn.commit()
            print("✅ 上传文件已记录")

        return jsonify({
            "code": 200,
            "msg": "File uploaded and saved successfully",
            "data": {
                "filename": filename,
                "filepath": final_filename
            }
        }), 200

    except ValueError as e:
        return jsonify(code=400, msg=str(e), data=None), 400
    except Exception as e:
        print(f"Upload failed: {e}")
        return jsonify({
            "code": 500,
            "msg": f"upload failed: {e}",
            "data": None
        }), 500

@app.route('/getFiles', methods=['GET'])
def get_all_files():
    try:
        # 使用 with 自动管理数据库连接
        with sqlite3.connect(Path(BASE_DIR / "db" / "database.db")) as conn:
            conn.row_factory = sqlite3.Row  # 允许通过列名访问结果
            cursor = conn.cursor()

            # 查询所有记录
            cursor.execute("SELECT * FROM file_records")
            rows = cursor.fetchall()

            # 将结果转为字典列表，并提取UUID
            data = []
            for row in rows:
                row_dict = dict(row)
                # 从 file_path 中提取 UUID (文件名的第一部分，下划线前)
                if row_dict.get('file_path'):
                    file_path_parts = Path(row_dict['file_path']).name.split('_', 1)  # 只分割第一个下划线
                    if len(file_path_parts) > 0:
                        row_dict['uuid'] = file_path_parts[0]  # UUID 部分
                    else:
                        row_dict['uuid'] = ''
                else:
                    row_dict['uuid'] = ''
                data.append(row_dict)

            return jsonify({
                "code": 200,
                "msg": "success",
                "data": data
            }), 200
    except Exception as e:
        return jsonify({
            "code": 500,
            "msg": str("get file failed!"),
            "data": None
        }), 500


@app.route("/getAccounts", methods=['GET'])
def getAccounts():
    """快速获取所有账号信息，不进行cookie验证"""
    try:
        with sqlite3.connect(Path(BASE_DIR / "db" / "database.db")) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute('''
            SELECT * FROM user_info''')
            rows = cursor.fetchall()
            rows_list = [list(row) for row in rows]

            print("\n📋 当前数据表内容（快速获取）：")
            for row in rows:
                print(row)

            return jsonify(
                {
                    "code": 200,
                    "msg": None,
                    "data": rows_list
                }), 200
    except Exception as e:
        print(f"获取账号列表时出错: {str(e)}")
        return jsonify({
            "code": 500,
            "msg": f"获取账号列表失败: {str(e)}",
            "data": None
        }), 500


@app.route("/getValidAccounts",methods=['GET'])
async def getValidAccounts():
    from myUtils.auth import check_cookie

    with sqlite3.connect(Path(BASE_DIR / "db" / "database.db")) as conn:
        cursor = conn.cursor()
        cursor.execute('''
        SELECT * FROM user_info''')
        rows = cursor.fetchall()
        rows_list = [list(row) for row in rows]
        print("\n📋 当前数据表内容：")
        for row in rows:
            print(row)
        for row in rows_list:
            flag = await check_cookie(row[1],row[2])
            if not flag:
                row[4] = 0
                cursor.execute('''
                UPDATE user_info 
                SET status = ? 
                WHERE id = ?
                ''', (0,row[0]))
                conn.commit()
                print("✅ 用户状态已更新")
        for row in rows:
            print(row)
        return jsonify(
                        {
                            "code": 200,
                            "msg": None,
                            "data": rows_list
                        }),200

@app.route('/deleteFile', methods=['GET'])
def delete_file():
    file_id = request.args.get('id')

    if not file_id or not file_id.isdigit():
        return jsonify({
            "code": 400,
            "msg": "Invalid or missing file ID",
            "data": None
        }), 400

    try:
        # 获取数据库连接
        with sqlite3.connect(Path(BASE_DIR / "db" / "database.db")) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            # 查询要删除的记录
            cursor.execute("SELECT * FROM file_records WHERE id = ?", (file_id,))
            record = cursor.fetchone()

            if not record:
                return jsonify({
                    "code": 404,
                    "msg": "File not found",
                    "data": None
                }), 404

            record = dict(record)

            # 获取文件路径并删除实际文件
            file_path = legacy_path("videoFile", record['file_path'], BASE_DIR)
            if file_path:
                try:
                    file_path.unlink()  # 删除文件
                    print(f"✅ 实际文件已删除: {file_path}")
                except Exception as e:
                    print(f"⚠️ 删除实际文件失败: {e}")
                    # 即使删除文件失败，也要继续删除数据库记录，避免数据不一致
            else:
                print(f"⚠️ 实际文件不存在: {file_path}")

            # 删除数据库记录
            cursor.execute("DELETE FROM file_records WHERE id = ?", (file_id,))
            conn.commit()

        return jsonify({
            "code": 200,
            "msg": "File deleted successfully",
            "data": {
                "id": record['id'],
                "filename": record['filename']
            }
        }), 200

    except Exception as e:
        return jsonify({
            "code": 500,
            "msg": str("delete failed!"),
            "data": None
        }), 500

@app.route('/deleteAccount', methods=['GET'])
def delete_account():
    account_id = request.args.get('id')

    if not account_id or not account_id.isdigit():
        return jsonify({
            "code": 400,
            "msg": "Invalid or missing account ID",
            "data": None
        }), 400

    account_id = int(account_id)

    try:
        # 获取数据库连接
        with sqlite3.connect(Path(BASE_DIR / "db" / "database.db")) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            # 查询要删除的记录
            cursor.execute("SELECT * FROM user_info WHERE id = ?", (account_id,))
            record = cursor.fetchone()

            if not record:
                return jsonify({
                    "code": 404,
                    "msg": "account not found",
                    "data": None
                }), 404

            record = dict(record)

            # 删除关联的cookie文件
            if record.get('filePath'):
                cookie_file_path = Path(BASE_DIR / "cookiesFile" / record['filePath'])
                if cookie_file_path.exists():
                    try:
                        cookie_file_path.unlink()
                        print(f"✅ Cookie文件已删除: {cookie_file_path}")
                    except Exception as e:
                        print(f"⚠️ 删除Cookie文件失败: {e}")

            # 删除数据库记录
            cursor.execute("DELETE FROM user_info WHERE id = ?", (account_id,))
            conn.commit()

        return jsonify({
            "code": 200,
            "msg": "account deleted successfully",
            "data": None
        }), 200

    except Exception as e:
        return jsonify({
            "code": 500,
            "msg": f"delete failed: {str(e)}",
            "data": None
        }), 500


# SSE 登录接口
@app.route('/login')
def login():
    platform_type = request.args.get("type")
    alias = request.args.get("id")
    if platform_type not in {"1", "2", "3", "4"} or not account_name(alias):
        return jsonify(error="平台或账号别名无效"), 400

    status_queue = Queue()
    thread = threading.Thread(target=run_async_function, args=(platform_type, alias, status_queue), daemon=True)
    thread.start()
    response = Response(sse_stream(status_queue), mimetype="text/event-stream")
    response.headers['Cache-Control'] = 'no-cache'
    response.headers['X-Accel-Buffering'] = 'no'  # 关键：禁用 Nginx 缓冲
    response.headers['Content-Type'] = 'text/event-stream'
    response.headers['Connection'] = 'keep-alive'
    return response

@app.route('/postVideo', methods=['POST'])
def postVideo():
    from myUtils.postVideo import post_video_tencent, post_video_DouYin, post_video_ks, post_video_xhs

    # 获取JSON数据
    data = request.get_json()

    if not data:
        return jsonify({"code": 400, "msg": "请求数据不能为空", "data": None}), 400

    # 从JSON数据中提取fileList和accountList
    file_list = data.get('fileList', [])
    account_list = data.get('accountList', [])
    type = data.get('type')
    title = data.get('title')
    tags = data.get('tags')
    category = data.get('category')
    enableTimer = data.get('enableTimer')
    if category == 0:
        category = None
    productLink = data.get('productLink', '')
    productTitle = data.get('productTitle', '')
    thumbnail_path = data.get('thumbnail', '')
    is_draft = data.get('isDraft', False)  # 新增参数：是否保存为草稿

    videos_per_day = data.get('videosPerDay')
    daily_times = data.get('dailyTimes')
    start_days = data.get('startDays')

    # 参数校验
    if not file_list:
        return jsonify({"code": 400, "msg": "文件列表不能为空", "data": None}), 400
    if not account_list:
        return jsonify({"code": 400, "msg": "账号列表不能为空", "data": None}), 400
    if not type:
        return jsonify({"code": 400, "msg": "平台类型不能为空", "data": None}), 400
    if not title:
        return jsonify({"code": 400, "msg": "标题不能为空", "data": None}), 400

    # 打印获取到的数据（仅作为示例）
    print("File List:", file_list)
    print("Account List:", account_list)

    try:
        match type:
            case 1:
                post_video_xhs(title, file_list, tags, account_list, category, enableTimer, videos_per_day, daily_times,
                                   start_days)
            case 2:
                post_video_tencent(title, file_list, tags, account_list, category, enableTimer, videos_per_day, daily_times,
                                   start_days, is_draft)
            case 3:
                post_video_DouYin(title, file_list, tags, account_list, category, enableTimer, videos_per_day, daily_times,
                          start_days, thumbnail_path, productLink, productTitle)
            case 4:
                post_video_ks(title, file_list, tags, account_list, category, enableTimer, videos_per_day, daily_times,
                          start_days)
            case _:
                return jsonify({"code": 400, "msg": f"不支持的平台类型: {type}", "data": None}), 400

        # 返回响应给客户端
        return jsonify(
            {
                "code": 200,
                "msg": "发布任务已提交",
                "data": None
            }), 200
    except Exception as e:
        print(f"发布视频时出错: {str(e)}")
        return jsonify({
            "code": 500,
            "msg": f"发布失败: {str(e)}",
            "data": None
        }), 500


@app.route('/updateUserinfo', methods=['POST'])
def updateUserinfo():
    # 获取JSON数据
    data = request.get_json()

    # 从JSON数据中提取 type 和 userName
    user_id = data.get('id')
    type = data.get('type')
    userName = data.get('userName')
    try:
        # 获取数据库连接
        with sqlite3.connect(Path(BASE_DIR / "db" / "database.db")) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            # 更新数据库记录
            cursor.execute('''
                           UPDATE user_info
                           SET type     = ?,
                               userName = ?
                           WHERE id = ?;
                           ''', (type, userName, user_id))
            conn.commit()

        return jsonify({
            "code": 200,
            "msg": "account update successfully",
            "data": None
        }), 200

    except Exception as e:
        return jsonify({
            "code": 500,
            "msg": str("update failed!"),
            "data": None
        }), 500

@app.route('/postVideoBatch', methods=['POST'])
def postVideoBatch():
    from myUtils.postVideo import post_video_tencent, post_video_DouYin, post_video_ks, post_video_xhs

    data_list = request.get_json()

    if not isinstance(data_list, list):
        return jsonify({"code": 400, "msg": "Expected a JSON array", "data": None}), 400
    for data in data_list:
        # 从JSON数据中提取fileList和accountList
        file_list = data.get('fileList', [])
        account_list = data.get('accountList', [])
        type = data.get('type')
        title = data.get('title')
        tags = data.get('tags')
        category = data.get('category')
        enableTimer = data.get('enableTimer')
        if category == 0:
            category = None
        productLink = data.get('productLink', '')
        productTitle = data.get('productTitle', '')
        is_draft = data.get('isDraft', False)

        videos_per_day = data.get('videosPerDay')
        daily_times = data.get('dailyTimes')
        start_days = data.get('startDays')
        # 打印获取到的数据（仅作为示例）
        print("File List:", file_list)
        print("Account List:", account_list)
        match type:
            case 1:
                post_video_xhs(title, file_list, tags, account_list, category, enableTimer, videos_per_day, daily_times,
                               start_days)
            case 2:
                post_video_tencent(title, file_list, tags, account_list, category, enableTimer, videos_per_day, daily_times,
                                   start_days, is_draft)
            case 3:
                post_video_DouYin(title, file_list, tags, account_list, category, enableTimer, videos_per_day, daily_times,
                          start_days, productLink, productTitle)
            case 4:
                post_video_ks(title, file_list, tags, account_list, category, enableTimer, videos_per_day, daily_times,
                          start_days)
    # 返回响应给客户端
    return jsonify(
        {
            "code": 200,
            "msg": None,
            "data": None
        }), 200

# Cookie文件上传API
@app.route('/uploadCookie', methods=['POST'])
def upload_cookie():
    try:
        if 'file' not in request.files:
            return jsonify({
                "code": 400,
                "msg": "没有找到Cookie文件",
                "data": None
            }), 400

        file = request.files['file']
        if file.filename == '':
            return jsonify({
                "code": 400,
                "msg": "Cookie文件名不能为空",
                "data": None
            }), 400

        if not file.filename.endswith('.json'):
            return jsonify({
                "code": 400,
                "msg": "Cookie文件必须是JSON格式",
                "data": None
            }), 400

        # 获取账号信息
        account_id = request.form.get('id')
        platform = request.form.get('platform')

        if not account_id or not platform:
            return jsonify({
                "code": 400,
                "msg": "缺少账号ID或平台信息",
                "data": None
            }), 400

        # 从数据库获取账号的文件路径
        with sqlite3.connect(Path(BASE_DIR / "db" / "database.db")) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute('SELECT filePath FROM user_info WHERE id = ?', (account_id,))
            result = cursor.fetchone()

        if not result:
            return jsonify({
                "code": 500,
                "msg": "账号不存在",
                "data": None
            }), 404

        # 保存上传的Cookie文件到对应路径
        cookie_file_path = Path(BASE_DIR / "cookiesFile" / result['filePath'])
        cookie_file_path.parent.mkdir(parents=True, exist_ok=True)

        file.save(str(cookie_file_path))

        # 更新数据库中的账号信息（可选，比如更新更新时间）
        # 这里可以根据需要添加额外的处理逻辑

        return jsonify({
            "code": 200,
            "msg": "Cookie文件上传成功",
            "data": None
        }), 200

    except Exception as e:
        print(f"上传Cookie文件时出错: {str(e)}")
        return jsonify({
            "code": 500,
            "msg": f"上传Cookie文件失败: {str(e)}",
            "data": None
        }), 500


# Cookie文件下载API
@app.route('/downloadCookie', methods=['GET'])
def download_cookie():
    try:
        file_path = request.args.get('filePath')
        if not file_path:
            return jsonify({
                "code": 500,
                "msg": "缺少文件路径参数",
                "data": None
            }), 400

        # 验证文件路径的安全性，防止路径遍历攻击
        cookie_file_path = Path(BASE_DIR / "cookiesFile" / file_path).resolve()
        base_path = Path(BASE_DIR / "cookiesFile").resolve()

        if not cookie_file_path.is_relative_to(base_path):
            return jsonify({
                "code": 500,
                "msg": "非法文件路径",
                "data": None
            }), 400

        if not cookie_file_path.exists():
            return jsonify({
                "code": 500,
                "msg": "Cookie文件不存在",
                "data": None
            }), 404

        # 返回文件
        return send_from_directory(
            directory=str(cookie_file_path.parent),
            path=cookie_file_path.name,
            as_attachment=True
        )

    except Exception as e:
        print(f"下载Cookie文件时出错: {str(e)}")
        return jsonify({
            "code": 500,
            "msg": f"下载Cookie文件失败: {str(e)}",
            "data": None
        }), 500


def legacy_login_handler(platform_type):
    from uploader.douyin_uploader.main import douyin_cookie_gen
    from uploader.ks_uploader.main import get_ks_cookie
    from uploader.tencent_uploader.main import tencent_cookie_gen
    from uploader.xiaohongshu_uploader.main import xiaohongshu_cookie_gen

    return {
        "1": xiaohongshu_cookie_gen,
        "2": tencent_cookie_gen,
        "3": douyin_cookie_gen,
        "4": get_ks_cookie,
    }[platform_type]


def run_async_function(platform_type, alias, status_queue):
    directory = Path(BASE_DIR) / "cookiesFile"
    account_file = directory / "未分组" / f"{uuid.uuid4()}.json"

    def forward_qrcode(payload):
        if payload.get("image_data_url"):
            status_queue.put(payload["image_data_url"])

    try:
        account_file.parent.mkdir(parents=True, exist_ok=True)
        handler = legacy_login_handler(platform_type)
        result = asyncio.run(handler(str(account_file), qrcode_callback=forward_qrcode, headless=True))
        if not result["success"] or not account_file.is_file():
            raise RuntimeError(result.get("message") or "登录会话未保存")

        with sqlite3.connect(Path(BASE_DIR) / "db" / "database.db") as connection:
            connection.execute(
                "INSERT INTO user_info (type, filePath, userName, status) VALUES (?, ?, ?, ?)",
                (int(platform_type), account_file.relative_to(directory).as_posix(), alias, 1),
            )
    except Exception as exc:
        app.logger.warning("旧版登录失败（平台 %s）：%s", platform_type, exc)
        status_queue.put("500")
        account_file.unlink(missing_ok=True)
    else:
        status_queue.put("200")


def sse_stream(status_queue):
    while True:
        try:
            msg = status_queue.get(timeout=10)
        except Empty:
            yield ": keep-alive\n\n"
            continue
        yield f"data: {msg}\n\n"
        if msg in {"200", "500"}:
            return


def create_web_service():
    settings = dotenv_values(Path(BASE_DIR) / ".env", interpolate=False)
    for key in ("SAU_WEB_USERNAME", "SAU_WEB_PASSWORD", "SAU_WEB_PUBLIC_HOST"):
        if settings.get(key) is not None:
            app.config[key] = settings[key]
    initialize_legacy_database(Path(BASE_DIR) / "db" / "database.db")
    migrate_flat_cookies(app)
    restore_task_queue()
    start_account_scheduler(app)
    return app


if __name__ == '__main__':
    create_web_service()
    host = "0.0.0.0" if os.getenv("SAU_WEB_CONTAINER") == "1" else "127.0.0.1"
    app.run(host=host, port=5409)
