"""导入因子库到数据库（Issue #3）。代码在 backend/app/factor_import.py，这里只是方便从项目根目录运行。

用法：
  uv run scripts/import_factors.py                    # 完整版：ecoinvent + SEFR + 文献（本机）
  uv run scripts/import_factors.py --sources public   # 公开版：只有 SEFR + 文献（对外演示 / 部署）
  uv run scripts/import_factors.py --data-dir <文件夹>  # 默认 data/private
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.factor_import import main  # noqa: E402

main()
