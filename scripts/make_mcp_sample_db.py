"""建一个只有虚构数据的小数据库（一份研究、已有结果），给 MCP 客户端的集成测试用（12/26：Java 客户端、CI）。

数据和后端测试 test_api_results.py 里手算核对过的那份一样（Electricity 是最大的热点）。不碰 data/app.db。

用法：uv run scripts/make_mcp_sample_db.py /tmp/mcp_sample.db
然后：DATABASE_URL=sqlite:////tmp/mcp_sample.db uv run --directory backend python -m app.mcp_server --http
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "tests"))

from test_api_results import build

from app.db import Base, make_engine


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    path = Path(sys.argv[1]).resolve()
    if path.name in {"app.db", "demo.db"}:
        sys.exit(
            "Give a new file name: this script must not write into app.db or demo.db."
        )
    path.unlink(missing_ok=True)
    engine = make_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    study = build(engine)
    print(f"Sample study {study} in {path}")


if __name__ == "__main__":
    main()
