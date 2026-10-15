"""测试上传预览接口 POST /api/v1/files/preview（#6）：用 TestClient 模拟浏览器上传。"""

from fastapi.testclient import TestClient

from app.api import files
from app.main import app

client = TestClient(app)
URL = "/api/v1/files/preview"


def upload(name: str, data: bytes, **params):
    # files= 模拟网页表单里的文件上传（multipart/form-data），字段名必须叫 file
    return client.post(URL, files={"file": (name, data)}, params=params)


def test_csv_upload_returns_preview():
    r = upload("inventory.csv", b"Activity,Amount,Unit\nWater,3,m3\n")
    assert r.status_code == 200
    body = r.json()
    assert body["file_type"] == "csv"
    assert body["rows"][0] == {"row_number": 1, "cells": ["Activity", "Amount", "Unit"]}
    assert body["truncated_rows"] is False


def test_unsupported_file_gives_code_and_message():
    r = upload("notes.txt", b"hello")
    assert r.status_code == 422
    assert r.json()["code"] == "unsupported_file_type"
    assert "message" in r.json()


def test_unknown_sheet_is_reported():
    r = upload("inventory.csv", b"a,b\n", sheet="Sheet9")
    assert r.status_code == 422
    assert r.json()["code"] == "sheet_not_found"


def test_too_large_file_is_rejected(monkeypatch):
    monkeypatch.setattr(files, "MAX_UPLOAD_BYTES", 10)  # 测试里把上限临时改成 10 字节
    r = upload("big.csv", b"a,b,c,d,e,f\n1,2,3,4,5,6\n")
    assert r.status_code == 413
    assert r.json()["code"] == "file_too_large"


def test_missing_file_field_is_a_validation_error():
    r = client.post(URL)  # 没带文件
    assert r.status_code == 422  # FastAPI 自动检查：必填参数缺失
