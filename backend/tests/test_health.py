"""测试 /api/v1/health 接口。"""

from fastapi.testclient import TestClient

from app.main import app

# TestClient 在内存里直接调用 app，不需要真的启动服务器
client = TestClient(app)


def test_health_returns_ok():
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
