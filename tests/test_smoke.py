# Project: ObjStoreExplorer 对象存储管理工具
# Copyright (C) 2026 智维ITMSKY
# SPDX-License-Identifier: MIT
# 开发者：智维ITMSKY  |  官网：http://www.itmsky.com
# 许可证：MIT License

"""v0.1.0 冒烟测试

覆盖: 版本一致性 / 健康检查 / 登录与未登录拦截 / 安全响应头 /
静态资源 / OpenAPI / Fernet 加密往返。不依赖真实 MinIO 服务。
"""
from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_version_consistency():
    """版本号唯一真源: 代码各处转发一致, compose 镜像标签不硬编码版本"""
    from objstoreexplorer import __version__ as pkg_version
    from objstoreexplorer.config.settings import APP_VERSION
    from objstoreexplorer.webapp import __version__ as web_version

    # 代码侧: 包级 / webapp 均为 settings.APP_VERSION 的转发
    assert APP_VERSION == web_version == pkg_version
    # compose 侧: 镜像标签参数化 (OSE_IMAGE_TAG 可覆盖), 不得再硬编码 vX.Y.Z
    compose = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "objstoreexplorer-web:${OSE_IMAGE_TAG:-latest}" in compose
    assert f"objstoreexplorer-web:v{APP_VERSION}" not in compose
    # webapp 包不得再回退为字面量声明 (防回归)
    web_init = (PROJECT_ROOT / "src" / "objstoreexplorer" / "webapp" / "__init__.py").read_text(encoding="utf-8")
    assert f'__version__ = "{APP_VERSION}"' not in web_init


def test_health_endpoint(anon):
    from objstoreexplorer.config.settings import APP_VERSION
    from objstoreexplorer.webapp import __version__ as web_version

    resp = anon.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["status"] == "ok"
    assert body["version"] == web_version == APP_VERSION
    assert body["core_version"] == APP_VERSION


def test_security_headers(anon):
    resp = anon.get("/api/health")
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert resp.headers.get("Referrer-Policy") == "same-origin"
    assert "frame-ancestors 'none'" in resp.headers.get("Content-Security-Policy", "")


def test_root_redirects_to_login(anon):
    resp = anon.get("/", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"


def test_login_page_renders(anon):
    resp = anon.get("/login")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "login" in resp.text.lower()


def test_login_wrong_password_stays_anonymous(anon):
    resp = anon.post(
        "/login",
        data={"username": "admin", "password": "definitely-wrong"},
        follow_redirects=False,
    )
    assert resp.status_code == 200
    assert anon.get("/", follow_redirects=False).status_code == 303


def test_admin_login_success(admin_client):
    resp = admin_client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]


def test_api_requires_auth(anon):
    resp = anon.get("/api/admin/users")
    assert resp.status_code == 401
    body = resp.json()
    assert body["success"] is False


def test_static_asset_served(anon):
    resp = anon.get("/static/css/app.css")
    assert resp.status_code == 200
    assert "text/css" in resp.headers["content-type"]


def test_openapi_version(anon):
    from objstoreexplorer.webapp import __version__ as web_version

    resp = anon.get("/openapi.json")
    assert resp.status_code == 200
    assert resp.json()["info"]["version"] == web_version


def test_encryptor_roundtrip(tmp_path):
    from objstoreexplorer.core.encryption import Encryptor

    enc = Encryptor(key_path=tmp_path / "test.key")
    ciphertext = enc.encrypt("minio-secret-key")
    assert ciphertext != "minio-secret-key"
    assert enc.decrypt(ciphertext) == "minio-secret-key"


# ==================== 检查更新 (只查询, 不自更新) ====================


def test_update_checker_parse_version():
    from objstoreexplorer.utils.update_checker import parse_version

    assert parse_version("v0.2.1") == parse_version("0.2.1") == (0, 2, 1)
    assert parse_version("1.0.0") > parse_version("0.99.99")
    try:
        parse_version("not-a-version")
        raise AssertionError("非法版本号应当抛 ValueError")
    except ValueError:
        pass


def test_update_checker_offline_graceful(monkeypatch):
    """网络失败必须返回 ok=False 的统一结果, 不抛异常、不误报有更新"""
    import objstoreexplorer.utils.update_checker as uc

    def _boom(*args, **kwargs):
        raise TimeoutError("network unreachable")

    monkeypatch.setattr(uc.urllib.request, "urlopen", _boom)
    res = uc.check_update(current="0.1.0")
    assert res["ok"] is False
    assert res["update_available"] is False
    assert res["error"]
    assert res["current"] == "0.1.0"


def test_update_checker_found_newer(monkeypatch):
    """tag v9.9.9 且当前 0.1.0: 应判出 update_available 并带下载页"""
    import json as _json

    import objstoreexplorer.utils.update_checker as uc

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return _json.dumps(
                {"tag_name": "v9.9.9", "html_url": "https://example.test/rel"}
            ).encode("utf-8")

    monkeypatch.setattr(uc.urllib.request, "urlopen", lambda *a, **k: _Resp())
    res = uc.check_update(current="0.1.0")
    assert res["ok"] is True
    assert res["update_available"] is True
    assert res["latest"] == "9.9.9"
    assert res["release_url"] == "https://example.test/rel"


def test_update_check_endpoint(admin_client, monkeypatch):
    """登录后可调用; 未登录 (anon) 会被会话中间件拦截, 不测网络真调"""
    import objstoreexplorer.utils.update_checker as uc

    monkeypatch.setattr(
        uc, "check_update",
        lambda *a, **k: {"ok": True, "update_available": True,
                         "current": "0.1.0", "latest": "9.9.9",
                         "release_url": "https://example.test/rel",
                         "error": None})
    resp = admin_client.get("/api/update-check")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["update_available"] is True
    assert body["data"]["latest"] == "9.9.9"


def test_about_page_has_update_check(admin_client):
    """关于页渲染包含检查更新入口 (版本号由后端注入, 模板不硬编码)"""
    resp = admin_client.get("/about")
    assert resp.status_code == 200
    assert "btn-check-update" in resp.text
    assert "/api/update-check" in resp.text


# ==================== 传输任务暂停 / 恢复 / 限速 ====================


def test_transfer_reader_pause_resume_and_cancel():
    """暂停时 read 在分片边界阻塞; 恢复后继续; 暂停中取消立即抛 CancelledError"""
    import io
    import threading as th

    from objstoreexplorer.config.exceptions import CancelledError
    from objstoreexplorer.services.transfer_service import _CancellableReader, TransferTask

    task = TransferTask("upload", "b", "k", "p")
    task.pause()
    reader = _CancellableReader(io.BytesIO(b"x" * 32), task.is_cancelled, task.is_paused)
    got: list = []
    t = th.Thread(target=lambda: got.append(reader.read(16)), daemon=True)
    t.start()
    t.join(timeout=0.3)
    assert t.is_alive(), "暂停中 read 应当阻塞"
    task.resume()
    t.join(timeout=2)
    assert not t.is_alive() and got == [b"x" * 16]

    task.pause()
    task.cancel()
    try:
        reader.read(16)
        raise AssertionError("暂停中取消应当抛 CancelledError")
    except CancelledError:
        pass


def test_transfer_rate_limit_pacer():
    """限速 pacer 按累计字节平滑节流; 取消后立即放行"""
    import time as _t

    from objstoreexplorer.services.transfer_service import TransferService, TransferTask

    svc = TransferService(locator=None)
    try:
        svc.set_rate_limit(2000)  # 2000 B/s
        assert svc.get_rate_limit() == 2000
        svc.set_rate_limit(0)  # 非正值归位为不限速
        assert svc.get_rate_limit() is None
        svc.set_rate_limit(2000)

        task = TransferTask("upload", "b", "k", "p")
        pace = svc._make_pacer(task)
        t0 = _t.monotonic()
        pace(1000)
        pace(1000)  # 累计 2000B @ 2000B/s -> 应耗约 1s
        elapsed = _t.monotonic() - t0
        assert 0.8 <= elapsed <= 3.0, f"限速未生效或过慢: {elapsed:.2f}s"

        task.cancel()
        t1 = _t.monotonic()
        pace(1000)  # 取消后不再等待
        assert _t.monotonic() - t1 < 0.5
    finally:
        svc.cleanup()


def test_transfer_service_pause_resume_api():
    from objstoreexplorer.services.transfer_service import TransferService, TransferTask

    svc = TransferService(locator=None)
    try:
        task = TransferTask("upload", "b", "k", "p")
        tid = svc._register(task)
        assert svc.pause_task(tid) is True
        assert task.is_paused() and svc.get_task(tid) is task
        assert svc.resume_task(tid) is True
        assert not task.is_paused()
        assert svc.pause_task("nope") is False
        task.mark_done()
        assert svc.pause_task(tid) is False, "已完成任务不可暂停"
    finally:
        svc.cleanup()


def test_transfer_service_pause_all_resume_all():
    """pause_all 只暂停未完成任务; resume_all 清除全部暂停 (取消优先)"""
    from objstoreexplorer.services.transfer_service import TransferService, TransferTask

    svc = TransferService(locator=None)
    try:
        t1 = TransferTask("upload", "b", "k1", "p1")
        t2 = TransferTask("download", "b", "k2", "p2")
        done = TransferTask("upload", "b", "k3", "p3")
        done.mark_done()
        svc._register(t1)
        svc._register(t2)
        svc._register(done)

        svc.pause_all()
        assert t1.is_paused() and t2.is_paused() and not done.is_paused()

        t1.cancel()  # 取消优先于暂停
        svc.resume_all()
        assert not t1.is_paused() and not t2.is_paused()
        assert t1.is_cancelled() and not t2.is_cancelled()
    finally:
        svc.cleanup()


# ==================== 下载先校验再替换 ====================


class _FakeFM:
    """download_verified 的测试替身: 可配置落盘内容与 stat 结果"""

    def __init__(self, payload: bytes = b"hello", stat_size=None, fail=False):
        self.payload = payload
        self.stat_size = stat_size
        self.fail = fail
        self.saved_to: list = []

    def download_file(self, bucket, key, save_path, progress=None):
        self.saved_to.append(save_path)
        if self.fail:
            return False, "模拟下载失败"
        with open(save_path, "wb") as f:
            f.write(self.payload)
        return True, "ok"

    def stat_object(self, bucket, key):
        if self.stat_size is None:
            return False, "无 stat"
        return True, {"size": self.stat_size}


def test_download_verified_success_and_atomic_replace(tmp_path):
    """校验通过: .part 原子替换到位, 目录无残留"""
    from objstoreexplorer.core.file_manager import download_verified

    fm = _FakeFM(payload=b"hello", stat_size=5)
    dest = tmp_path / "a.txt"
    ok, msg = download_verified(fm, "bucket", "k", str(dest))
    assert ok and dest.read_bytes() == b"hello"
    assert not (tmp_path / "a.txt.part").exists()
    assert fm.saved_to[0].endswith("a.txt.part"), "必须先落 .part 暂存"


def test_download_verified_size_mismatch_keeps_old_file(tmp_path):
    """校验失败: 旧目标文件不被半成品覆盖, .part 清除"""
    from objstoreexplorer.core.file_manager import download_verified

    dest = tmp_path / "a.txt"
    dest.write_bytes(b"OLD")
    fm = _FakeFM(payload=b"half-writ", stat_size=100)
    ok, msg = download_verified(fm, "bucket", "k", str(dest))
    assert not ok
    assert "校验失败" in msg
    assert dest.read_bytes() == b"OLD", "旧内容必须原样保留"
    assert not (tmp_path / "a.txt.part").exists()


def test_download_verified_download_failure_cleans_part(tmp_path):
    """下载失败: 返回失败消息, 目标文件与目录不留 .part"""
    from objstoreexplorer.core.file_manager import download_verified

    fm = _FakeFM(fail=True)
    dest = tmp_path / "a.txt"
    ok, msg = download_verified(fm, "bucket", "k", str(dest))
    assert not ok and "模拟下载失败" in msg
    assert not dest.exists() and not (tmp_path / "a.txt.part").exists()


def test_download_verified_without_stat_still_replaces(tmp_path):
    """stat 不可用: 退化为暂存+原子替换, 不拒绝下载"""
    from objstoreexplorer.core.file_manager import download_verified

    fm = _FakeFM(payload=b"data", stat_size=None)
    dest = tmp_path / "a.txt"
    ok, msg = download_verified(fm, "bucket", "k", str(dest))
    assert ok and dest.read_bytes() == b"data"


# ==================== 上传同名冲突策略 (skip / rename / overwrite) ====================


class _ConflictFM:
    """run_upload 冲突策略测试替身: exists 可配置, upload_file 记录调用"""

    def __init__(self, existing=()):
        self.existing = set(existing)
        self.uploaded: list = []

    def exists(self, bucket, key):
        return key in self.existing

    def upload_file(self, path, bucket, key):
        self.uploaded.append(key)
        return True, "ok"


def _run_conflict_upload(conflict: str, existing=()):
    """跑一个 2 文件上传任务 (a.txt, b.txt), 返回 (fm, task)"""
    import time as _t
    from pathlib import Path

    from objstoreexplorer.webapp.tasks import WebTask, WebTaskManager

    class _Sess:
        pass

    sess = _Sess()
    sess.file_manager = _ConflictFM(existing)
    m = WebTaskManager()
    task = WebTask("upload", "冲突上传", total=2)
    m.run_upload(task, sess, "bucket", "",
                 [Path("a.txt"), Path("b.txt")], conflict=conflict)
    deadline = _t.monotonic() + 10
    while task.status == "running" and _t.monotonic() < deadline:
        _t.sleep(0.05)
    return sess.file_manager, task


def test_upload_conflict_skip_existing():
    fm, task = _run_conflict_upload("skip", existing={"a.txt"})
    assert task.status == "done"
    assert fm.uploaded == ["b.txt"], "已存在的文件不应上传"
    d = next(x for x in task.details if x["key"] == "a.txt")
    assert d["success"] is True and "跳过" in d["message"]


def test_upload_conflict_rename_existing():
    fm, task = _run_conflict_upload("rename", existing={"a.txt"})
    assert task.status == "done"
    assert fm.uploaded == ["a(1).txt", "b.txt"], "重命名应找首个空闲 name(n).ext"


def test_upload_conflict_overwrite_is_default():
    """默认/未知策略与历史行为一致: 直接覆盖, 不查存在性"""
    fm, task = _run_conflict_upload("overwrite", existing={"a.txt", "b.txt"})
    assert task.status == "done"
    assert fm.uploaded == ["a.txt", "b.txt"]


def test_upload_endpoint_rejects_bad_conflict(admin_client):
    """conflict 参数白名单校验: 非法值 400 且不产生任务"""
    resp = admin_client.post(
        "/api/objects/upload",
        data={"bucket": "some-bucket", "prefix": "", "conflict": "bogus"},
        files={"files": ("a.txt", b"x")},
    )
    assert resp.status_code == 400
    assert "conflict" in str(resp.json())


# ==================== 跨 worker 暂停 (pause 落库, 与 cancel 同架构) ====================


def _make_store(tmp_path):
    from objstoreexplorer.webapp.persist import WebStateStore

    return WebStateStore(db_path=tmp_path / "web.db")


def _task_row(task_id: str = "t-pause") -> dict:
    return {
        "id": task_id, "owner_sid": "s1", "kind": "upload", "label": "x",
        "status": "running", "total": 1, "current": 0, "current_name": "",
        "error": "", "details": "[]", "cancel_requested": 0,
        "result_path": "", "result_name": "", "created_at": 1.0,
        "finished_at": None,
    }


def test_persist_pause_flag_roundtrip(tmp_path):
    """pause_requested 落库往返: 请求暂停 -> True; 请求恢复 -> False"""
    from objstoreexplorer.webapp.persist import WebStateStore

    store = _make_store(tmp_path)
    store.upsert_task(_task_row())
    assert store.is_task_pause_requested("t-pause") is False
    store.request_task_pause("t-pause")
    assert store.is_task_pause_requested("t-pause") is True
    store.request_task_resume("t-pause")
    assert store.is_task_pause_requested("t-pause") is False


# ==================== 文件夹删除前缀边界 ====================


class _FolderDeleteClient:
    """记录 list 前缀与批量删除 key 的最小 S3 替身"""

    def __init__(self, keys):
        from types import SimpleNamespace

        self.keys = list(keys)
        self.deleted = []
        self.listed_prefix = None
        self.is_connected = True
        self._client = SimpleNamespace(remove_objects=self._remove_objects)

    def list_objects(self, bucket, prefix, recursive):
        self.listed_prefix = prefix
        return True, [
            {"name": key} for key in self.keys if key.startswith(prefix)
        ]

    def _remove_objects(self, bucket, objects):
        self.deleted.extend(obj.name for obj in objects)
        return []


def test_delete_folder_normalizes_prefix_and_preserves_siblings():
    """删除 a 文件夹只能命中 a/ 子树, 不能误删 abc.txt / a.txt / a2/"""
    from objstoreexplorer.core.file_manager import FileManager

    client = _FolderDeleteClient(["a/", "a/file.txt", "abc.txt", "a.txt", "a2/x"])
    ok, _ = FileManager(client).delete_folder("bucket", "a")
    assert ok is True
    assert client.listed_prefix == "a/"
    assert set(client.deleted) == {"a/", "a/file.txt"}


def test_delete_folder_rejects_empty_prefix():
    """空前缀代表桶根, 核心层必须拒绝而不是列举并删除全桶"""
    from objstoreexplorer.core.file_manager import FileManager

    client = _FolderDeleteClient(["a.txt"])
    ok, msg = FileManager(client).delete_folder("bucket", "")
    assert ok is False and "前缀不能为空" in msg
    assert client.listed_prefix is None and client.deleted == []


# ==================== 预签名 URL 对象 key 边界 ====================


class _PresignSigner:
    def __init__(self):
        self.calls = 0

    def get_presigned_url(self, method, bucket, key, expires):
        self.calls += 1
        return f"https://example.test/{bucket}/{key}"


def test_presigned_url_rejects_empty_and_folder_keys():
    """核心层拒绝空 key 与文件夹 key, 避免签出桶列表链接"""
    from objstoreexplorer.core.s3_client_v1 import S3ClientV1

    client = S3ClientV1("localhost:9000", "ak", "sk")
    signer = _PresignSigner()
    client._client = signer
    for key in ("", "   ", "folder/"):
        ok, message = client.get_presigned_url("bucket", key)
        assert ok is False and "空 key 或文件夹" in message
    assert signer.calls == 0

    ok, url = client.get_presigned_url("bucket", "folder/file.txt")
    assert ok is True and url.endswith("folder/file.txt")
    assert signer.calls == 1


# ==================== 在线图片预览像素上限 ====================


class _PreviewClient:
    is_connected = True

    def stat_object(self, bucket, key):
        return True, {"size": 4, "content_type": "image/png"}

    def read_object_bytes(self, bucket, key, max_bytes):
        return True, b"fake"


class _FakePreviewImage:
    def __init__(self, size):
        self.size = size

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_preview_rejects_excessive_pixels(monkeypatch):
    """超过 4000 万像素的图片在核心层被拒绝, 不进入浏览器解码"""
    from PIL import Image
    from objstoreexplorer.core.file_manager import FileManager

    monkeypatch.setattr(Image, "open", lambda _stream: _FakePreviewImage((10000, 5000)))
    ok, message = FileManager(_PreviewClient()).preview_object("bucket", "huge.png")
    assert ok is False and "4000 万" in message


def test_preview_allows_normal_image(monkeypatch):
    """正常尺寸图片保持原有预览行为"""
    from PIL import Image
    from objstoreexplorer.core.file_manager import FileManager

    monkeypatch.setattr(Image, "open", lambda _stream: _FakePreviewImage((1920, 1080)))
    ok, info = FileManager(_PreviewClient()).preview_object("bucket", "normal.png")
    assert ok is True and info["preview_bytes"] == b"fake"


# ==================== 下载声明大小约束 ====================


class _DownloadStat:
    size = 4


class _OversizedResponse:
    headers = {"content-length": "4"}

    def stream(self, chunk_size):
        yield b"12345"

    def close(self):
        pass

    def release_conn(self):
        pass


class _DownloadSizeClient:
    is_connected = True

    def __init__(self, mode):
        self.mode = mode

    def stat_object(self, bucket, key):
        return _DownloadStat()

    def fget_object(self, bucket, key, local_path, progress=None):
        if self.mode == "fget":
            with open(local_path, "wb") as handle:
                handle.write(b"12345")
            return
        raise RuntimeError("force streaming fallback")

    def get_object(self, bucket, key):
        return _OversizedResponse()


def test_download_rejects_oversized_stream(tmp_path):
    """流式回退路径在写入超量数据前失败, 旧目标保持不变"""
    from objstoreexplorer.core.s3_client_v1 import S3ClientV1

    client = S3ClientV1("localhost:9000", "ak", "sk")
    client._client = _DownloadSizeClient("stream")
    target = tmp_path / "object.bin"
    target.write_bytes(b"old")
    ok, message = client.download("bucket", "key", str(target))
    assert ok is False and "大小" in message
    assert target.read_bytes() == b"old"
    assert not Path(str(target) + ".ose-tmp").exists()


def test_download_rejects_fget_size_mismatch(tmp_path):
    """fget 路径在原子替换前核对声明大小, 不接受超量文件"""
    from objstoreexplorer.core.s3_client_v1 import S3ClientV1

    client = S3ClientV1("localhost:9000", "ak", "sk")
    client._client = _DownloadSizeClient("fget")
    target = tmp_path / "object.bin"
    target.write_bytes(b"old")
    ok, message = client.download("bucket", "key", str(target))
    assert ok is False and "大小" in message
    assert target.read_bytes() == b"old"
    assert not Path(str(target) + ".ose-tmp").exists()


def test_taskview_pause_resume_via_db(tmp_path):
    """跨 worker 视图 (TaskView) 的暂停/恢复: 经 DB 标志生效并透出 paused"""
    from objstoreexplorer.webapp.tasks import WebTaskManager

    store = _make_store(tmp_path)
    store.upsert_task(_task_row("t-view"))

    worker_b = WebTaskManager(temp_root=tmp_path / "t2", persist=store)
    view = worker_b.get("t-view")
    from objstoreexplorer.webapp.tasks import WebTask as _WT
    assert view is not None and not isinstance(view, _WT), "另一 worker 应拿到只读视图"
    assert view.to_dict()["paused"] is False
    assert worker_b.pause_task("t-view") is True, "跨 worker 视图暂停应经 DB 生效"
    assert store.is_task_pause_requested("t-view") is True
    refetched = worker_b.get("t-view")
    assert refetched.to_dict()["paused"] is True
    assert worker_b.resume_task("t-view") is True
    assert store.is_task_pause_requested("t-view") is False


def test_webtask_honors_db_pause_request(tmp_path):
    """执行线程尊重 DB 暂停请求: 轮询到后暂停, 恢复请求后继续完成"""
    import time as _t
    from pathlib import Path

    from objstoreexplorer.webapp.tasks import WebTask, WebTaskManager

    class _FM:
        def __init__(self):
            self.calls = 0

        def upload_file(self, path, bucket, key):
            self.calls += 1
            return True, "ok"

    class _Sess:
        pass

    sess = _Sess()
    sess.file_manager = _FM()
    fm = sess.file_manager
    store = _make_store(tmp_path)
    m = WebTaskManager(temp_root=tmp_path / "t3", persist=store)
    task = WebTask("upload", "跨 worker 暂停", total=2, owner="s1")
    m.register(task)

    gate = {"first": True}
    orig_up = fm.upload_file  # 先捕获原方法, 再替换实例属性 (防递归)

    def up(path, bucket, key):
        r = orig_up(path, bucket, key)
        if gate.pop("first", False):
            store.request_task_pause(task.id)  # 模拟另一 worker 发起暂停
        return r

    sess.file_manager.upload_file = up

    m.run_upload(task, sess, "bucket", "", [Path("a"), Path("b")])
    deadline = _t.monotonic() + 8
    while not task.paused and _t.monotonic() < deadline:
        _t.sleep(0.1)
    assert task.paused, "轮询周期 (2s) 内应感知跨 worker 暂停请求"
    assert fm.calls == 1
    store.request_task_resume(task.id)
    deadline = _t.monotonic() + 10
    while task.status == "running" and _t.monotonic() < deadline:
        _t.sleep(0.1)
    assert task.status == "done" and fm.calls == 2


def test_webtask_pause_resume_in_run_upload():
    """Web 上传任务: 文件边界暂停 -> 恢复 -> 全部完成"""
    import threading as th
    import time as _t
    from pathlib import Path

    from objstoreexplorer.webapp.tasks import WebTask, WebTaskManager

    class _FM:
        def __init__(self):
            self.calls = 0

        def upload_file(self, path, bucket, key):
            self.calls += 1
            return True, "ok"

    class _Sess:
        pass

    sess = _Sess()
    sess.file_manager = _FM()
    fm = sess.file_manager
    m = WebTaskManager()
    task = WebTask("upload", "批量上传", total=3)

    paused_evt = th.Event()
    gate = {"first": True}
    orig_up = fm.upload_file

    def up(path, bucket, key):
        r = orig_up(path, bucket, key)
        if gate.pop("first", False):
            task.pause()
            paused_evt.set()  # 通知主线程: 暂停已生效
            _t.sleep(0.05)    # 让 worker 走回循环顶进入暂停等待
        return r

    fm.upload_file = up

    m.run_upload(task, sess, "bucket", "", [Path("a"), Path("b"), Path("c")])
    assert paused_evt.wait(timeout=5), "第一个文件后应进入暂停"
    _t.sleep(0.2)
    assert task.paused and not task.is_finished
    assert fm.calls == 1, "暂停期间不应继续上传下一个文件"
    task.resume()
    deadline = _t.monotonic() + 10
    while task.status == "running" and _t.monotonic() < deadline:
        _t.sleep(0.05)
    assert task.status != "running", "恢复后任务应在超时前完成"
    assert task.status == "done" and fm.calls == 3


def test_task_pause_resume_endpoints(admin_client, monkeypatch):
    """暂停/恢复路由: 归属校验同 cancel; manager 不支持时如实返回失败"""
    from objstoreexplorer.webapp.state import get_state

    class _T:
        id = "t1"
        owner = "someone"
        kind = "upload"
        status = "running"

    class _M:
        def __init__(self):
            self.t = _T()
            self.ops: list = []

        def get(self, tid):
            return self.t

        def pause_task(self, tid):
            self.ops.append(("pause", tid))
            return True

        def resume_task(self, tid):
            self.ops.append(("resume", tid))
            return True

    m = _M()
    real = get_state().tasks
    get_state().tasks = m
    try:
        resp = admin_client.post("/api/tasks/t1/pause")
        assert resp.status_code == 200 and resp.json()["success"] is True
        resp = admin_client.post("/api/tasks/t1/resume")
        assert resp.status_code == 200 and resp.json()["success"] is True
        assert m.ops == [("pause", "t1"), ("resume", "t1")]

        class _NoLive(_M):
            def pause_task(self, tid):
                return False

        get_state().tasks = _NoLive()
        resp = admin_client.post("/api/tasks/t1/pause")
        body = resp.json()
        assert resp.status_code == 200 and body["success"] is False
        assert "不支持暂停" in body["message"]
    finally:
        get_state().tasks = real


# ==================== 文件夹导航前缀边界 ====================


def test_parent_prefix_preserves_empty_path_segments():
    """前导/连续斜杠前缀向上导航必须逐级回退, 不跳级"""
    from objstoreexplorer.core.file_manager import FileManager

    pp = FileManager.parent_prefix
    assert pp("") == ""
    assert pp("a/") == ""
    assert pp("a/b/") == "a/"
    assert pp("/") == ""
    assert pp("/sub/") == "/"
    assert pp("/file.txt/") == "/"
    assert pp("a//") == "a/"
    assert pp("a//b/") == "a//"


def test_crumb_trail_keeps_real_prefix_for_empty_segments():
    """面包屑跳过空段显示, 但每段携带的真实 prefix 不能丢空段"""
    from objstoreexplorer.core.file_manager import FileManager

    trail = FileManager.crumb_trail
    assert trail("") == []
    assert trail("/") == []
    assert trail("a/b/") == [("a", "a/"), ("b", "a/b/")]
    assert trail("/file.txt/") == [("file.txt", "/file.txt/")]
    assert trail("a//b/") == [("a", "a/"), ("b", "a//b/")]


# ==================== 同步下载目标复核 ====================


class _SyncTransferStub:
    def __init__(self):
        self.calls = []

    def download_objects(self, bucket, items, progress=None):
        self.calls.append(list(items))
        return [{"key": k, "local_path": p, "success": True, "message": ""} for k, p in items]


def _sync_service_with_transfer():
    from types import SimpleNamespace
    from objstoreexplorer.services.sync_service import SyncService

    transfer = _SyncTransferStub()
    return SyncService(SimpleNamespace(transfer=transfer)), transfer


def test_sync_download_guard_skips_target_appeared_after_plan(tmp_path):
    """计划生成后本地出现同名文件: 跳过下载, 不覆盖新文件"""
    from objstoreexplorer.services.sync_service import SyncPlan

    svc, transfer = _sync_service_with_transfer()
    target = tmp_path / "new.txt"
    target.write_text("edited after plan", encoding="utf-8")
    plan = SyncPlan(to_download=[("new.txt", str(target))],
                    download_guard={str(target): None})
    result = svc.execute_plan(plan, "bucket")
    assert transfer.calls == []
    assert result.download_failed == 1
    assert "已变化" in result.errors[0]


def test_sync_download_guard_skips_changed_local_target(tmp_path):
    """计划生成后本地目标被修改: 跳过下载, 不覆盖编辑"""
    from objstoreexplorer.services.sync_service import SyncPlan

    svc, transfer = _sync_service_with_transfer()
    target = tmp_path / "doc.txt"
    target.write_text("changed", encoding="utf-8")
    st = target.stat()
    plan = SyncPlan(to_download=[("doc.txt", str(target))],
                    download_guard={str(target): (st.st_size, st.st_mtime - 5)})
    result = svc.execute_plan(plan, "bucket")
    assert transfer.calls == []
    assert result.download_failed == 1
    assert "已变化" in result.errors[0]


def test_sync_download_guard_allows_unchanged_and_absent_targets(tmp_path):
    """目标未变化或仍不存在时正常下载"""
    from objstoreexplorer.services.sync_service import SyncPlan

    svc, transfer = _sync_service_with_transfer()
    absent = tmp_path / "absent.txt"
    same = tmp_path / "same.txt"
    same.write_text("stable", encoding="utf-8")
    st = same.stat()
    plan = SyncPlan(
        to_download=[("absent.txt", str(absent)), ("same.txt", str(same))],
        download_guard={str(absent): None, str(same): (st.st_size, st.st_mtime)},
    )
    result = svc.execute_plan(plan, "bucket")
    assert len(transfer.calls) == 1
    assert transfer.calls[0] == [("absent.txt", str(absent)), ("same.txt", str(same))]
    assert result.download_ok == 2 and result.download_failed == 0


def test_sync_resolve_conflicts_records_download_guard():
    """冲突选择「用远端」时登记本地快照, 供执行前复核"""
    from objstoreexplorer.services.sync_service import (
        LocalEntry, RemoteEntry, RESOLVE_USE_REMOTE,
        SyncConflict, SyncPlan, SyncResult, SyncService,
    )

    local = LocalEntry(path=r"D:\data\a.txt", rel="a.txt", size=3, mtime=123.0)
    remote = RemoteEntry(key="a.txt", rel="a.txt", size=4, last_modified=None)
    plan = SyncPlan(conflicts=[SyncConflict(rel="a.txt", local=local, remote=remote)])
    result = SyncResult()
    SyncService(None)._resolve_conflicts(plan, lambda _c: RESOLVE_USE_REMOTE, result)
    assert plan.to_download == [("a.txt", local.path)]
    assert plan.download_guard[local.path] == (3, 123.0)


def _truncated_copy_conflict(tmp_path, local_bytes, remote_bytes,
                             remote_newer=True, etag=None):
    """构造一个两端内容不同、本地文件已落盘的冲突项"""
    import hashlib
    from datetime import datetime, timezone
    from objstoreexplorer.services.sync_service import (
        LocalEntry, RemoteEntry, SyncConflict,
    )

    path = tmp_path / "data.bin"
    path.write_bytes(local_bytes)
    st = path.stat()
    local = LocalEntry(path=str(path), rel="data.bin", size=st.st_size, mtime=st.st_mtime)
    remote_ts = st.st_mtime + (60 if remote_newer else -60)
    remote = RemoteEntry(
        key="prefix/data.bin",
        rel="data.bin",
        size=len(remote_bytes),
        last_modified=datetime.fromtimestamp(remote_ts, tz=timezone.utc),
        etag=etag if etag is not None else hashlib.md5(remote_bytes).hexdigest(),
    )
    return SyncConflict(rel="data.bin", local=local, remote=remote), path


def test_sync_keeps_local_file_when_remote_is_truncated_copy(tmp_path):
    """远端只是本地文件的开头一段(上传中断残留): 选「用远端」也不覆盖本地"""
    from objstoreexplorer.services.sync_service import (
        RESOLVE_USE_REMOTE, SyncPlan, SyncResult, SyncService,
    )

    full = b"complete local content"
    conflict, path = _truncated_copy_conflict(tmp_path, full, full[:10])
    plan = SyncPlan(conflicts=[conflict])
    result = SyncResult()
    SyncService(None)._resolve_conflicts(plan, lambda _c: RESOLVE_USE_REMOTE, result)
    assert plan.to_download == []
    assert plan.download_guard == {}
    assert result.download_failed == 1
    assert "截断副本" in result.errors[0]
    assert path.read_bytes() == full


def test_sync_downloads_when_remote_is_not_local_prefix(tmp_path):
    """远端更小但内容不是本地文件的开头: 按用户选择正常下载"""
    from objstoreexplorer.services.sync_service import (
        RESOLVE_USE_REMOTE, SyncPlan, SyncResult, SyncService,
    )

    full = b"complete local content"
    conflict, _path = _truncated_copy_conflict(tmp_path, full, b"0123456789")
    plan = SyncPlan(conflicts=[conflict])
    result = SyncResult()
    SyncService(None)._resolve_conflicts(plan, lambda _c: RESOLVE_USE_REMOTE, result)
    assert plan.to_download == [(conflict.remote.key, conflict.local.path)]
    assert result.errors == [] and result.download_failed == 0


def test_sync_downloads_when_remote_prefix_is_older(tmp_path):
    """远端是本地文件的开头但更旧: 属于回退到旧版本, 不拦截"""
    from objstoreexplorer.services.sync_service import (
        RESOLVE_USE_REMOTE, SyncPlan, SyncResult, SyncService,
    )

    full = b"complete local content"
    conflict, _path = _truncated_copy_conflict(tmp_path, full, full[:10], remote_newer=False)
    plan = SyncPlan(conflicts=[conflict])
    result = SyncResult()
    SyncService(None)._resolve_conflicts(plan, lambda _c: RESOLVE_USE_REMOTE, result)
    assert plan.to_download == [(conflict.remote.key, conflict.local.path)]
    assert result.errors == [] and result.download_failed == 0


def test_sync_downloads_when_remote_etag_is_unusable(tmp_path):
    """分片 ETag 无法判定内容: 保持原行为, 不误拦截"""
    import hashlib
    from objstoreexplorer.services.sync_service import (
        RESOLVE_USE_REMOTE, SyncPlan, SyncResult, SyncService,
    )

    full = b"complete local content"
    multipart_etag = hashlib.md5(full[:10]).hexdigest() + "-2"
    conflict, _path = _truncated_copy_conflict(tmp_path, full, full[:10], etag=multipart_etag)
    plan = SyncPlan(conflicts=[conflict])
    result = SyncResult()
    SyncService(None)._resolve_conflicts(plan, lambda _c: RESOLVE_USE_REMOTE, result)
    assert plan.to_download == [(conflict.remote.key, conflict.local.path)]
    assert result.errors == [] and result.download_failed == 0


def test_file_md5_prefix_edge_cases(tmp_path):
    """前缀 MD5: 正常长度返回摘要, 长度非法/超长/文件缺失返回空串"""
    import hashlib
    from objstoreexplorer.services.sync_service import file_md5_prefix

    path = tmp_path / "x.bin"
    path.write_bytes(b"abcdef")
    assert file_md5_prefix(str(path), 3) == hashlib.md5(b"abc").hexdigest()
    assert file_md5_prefix(str(path), 6) == hashlib.md5(b"abcdef").hexdigest()
    assert file_md5_prefix(str(path), 0) == ""
    assert file_md5_prefix(str(path), 10) == ""
    assert file_md5_prefix(str(tmp_path / "missing.bin"), 3) == ""


def _object_state_fm(states):
    """只实现 object_state 的 file_manager 替身; states: {key: (state, reason)}"""
    from types import SimpleNamespace

    def object_state(bucket, key):
        return states.get(key, (False, ""))

    return SimpleNamespace(object_state=object_state)


def _conflict_manager_and_task():
    from types import SimpleNamespace
    from objstoreexplorer.webapp.tasks import WebTaskManager

    manager = WebTaskManager.__new__(WebTaskManager)
    return manager, SimpleNamespace(details=[], id="t1")


def test_object_state_distinguishes_not_found_from_probe_error():
    """三态存在性: 存在 / 确认不存在 / 探测失败可区分"""
    from objstoreexplorer.core.file_manager import FileManager

    class _Client:
        def __init__(self, result=None, error=None):
            self._result = result
            self._error = error

        def stat_object(self, bucket, key):
            if self._error is not None:
                raise self._error
            return self._result

    fm = FileManager.__new__(FileManager)
    fm._client = _Client(result=(True, {"size": 1}))
    assert fm.object_state("b", "k") == (True, "")
    fm._client = _Client(result=(False, "对象不存在"))
    assert fm.object_state("b", "k") == (False, "")
    fm._client = _Client(result=(False, "服务拒绝连接"))
    assert fm.object_state("b", "k") == (None, "服务拒绝连接")
    fm._client = _Client(error=TimeoutError("timed out"))
    state, reason = fm.object_state("b", "k")
    assert state is None and "timed out" in reason


def test_upload_conflict_skip_stops_when_probe_fails():
    """skip 策略探测失败: 记失败并放弃上传, 不覆盖可能已存在的对象"""
    manager, task = _conflict_manager_and_task()
    fm = _object_state_fm({"a.txt": (None, "服务拒绝连接")})
    assert manager._apply_conflict(fm, "bucket", "a.txt", "skip", task, "a.txt") is None
    assert task.details[0]["success"] is False
    assert "存在性检查失败" in task.details[0]["message"]


def test_upload_conflict_skip_still_skips_existing_object():
    """skip 策略对象确实存在: 保持原行为 (跳过并记成功)"""
    manager, task = _conflict_manager_and_task()
    fm = _object_state_fm({"a.txt": (True, "")})
    assert manager._apply_conflict(fm, "bucket", "a.txt", "skip", task, "a.txt") is None
    assert task.details[0]["success"] is True
    assert "已存在" in task.details[0]["message"]


def test_upload_conflict_rename_uses_first_free_name():
    """rename 策略: 依次探测候选名, 取首个空闲名"""
    manager, task = _conflict_manager_and_task()
    fm = _object_state_fm({"a.txt": (True, ""), "a(1).txt": (True, ""), "a(2).txt": (False, "")})
    assert manager._apply_conflict(fm, "bucket", "a.txt", "rename", task, "a.txt") == "a(2).txt"
    assert task.details == []


def test_upload_conflict_rename_stops_when_probe_fails():
    """rename 策略候选名探测失败: 记失败并放弃上传, 不退回覆盖语义"""
    manager, task = _conflict_manager_and_task()
    fm = _object_state_fm({"a.txt": (True, ""), "a(1).txt": (None, "网络超时")})
    assert manager._apply_conflict(fm, "bucket", "a.txt", "rename", task, "a.txt") is None
    assert task.details[0]["success"] is False
    assert "存在性检查失败" in task.details[0]["message"]


def _clipboard_service_with_state(state):
    from types import SimpleNamespace
    from objstoreexplorer.services.clipboard_service import ClipboardService

    calls = []

    class _FM:
        def object_state(self, bucket, key):
            return state

        def copy_object(self, *args, **kwargs):
            calls.append(args)
            return True, "ok"

    service = ClipboardService(locator=SimpleNamespace(file_manager=_FM()))
    service.copy([{"bucket": "src", "key": "a.txt", "name": "a.txt", "is_dir": False}])
    return service, calls


def test_paste_stops_when_target_probe_fails():
    """粘贴前探测失败: 该条目停下并说明原因, 不静默覆盖目标"""
    service, calls = _clipboard_service_with_state((None, "服务拒绝连接"))
    results = service.paste("dst", "sub/")
    assert calls == []
    assert len(results) == 1
    assert results[0]["success"] is False and results[0]["conflict"] is False
    assert "存在性检查失败" in results[0]["message"]


def test_find_conflicts_reports_probe_failure_as_conflict():
    """预检把探测失败的目标当作需确认的冲突返回"""
    service, _calls = _clipboard_service_with_state((None, "服务拒绝连接"))
    assert service.find_conflicts("dst", "sub/") == ["sub/a.txt"]
    service_free, _calls2 = _clipboard_service_with_state((False, ""))
    assert service_free.find_conflicts("dst", "sub/") == []


def test_paste_still_blocks_on_existing_target():
    """目标确认存在: 保持冲突保护 (conflict=True, 不执行复制)"""
    service, calls = _clipboard_service_with_state((True, ""))
    results = service.paste("dst", "sub/")
    assert calls == []
    assert results[0]["conflict"] is True
