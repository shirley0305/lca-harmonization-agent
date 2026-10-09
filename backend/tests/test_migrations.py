"""测试迁移：从空数据库执行全部迁移后，表结构要和 models.py 完全一致。"""

from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect

from app.db import Base, make_engine

ROOT_DIR = Path(__file__).resolve().parents[2]


def _alembic_config(url: str) -> Config:
    config = Config(str(ROOT_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def test_upgrade_creates_tables_matching_models(tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}"  # tmp_path：pytest 给的临时文件夹
    command.upgrade(_alembic_config(url), "head")

    engine = make_engine(url)
    with engine.connect() as connection:
        tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
        assert len(tables) == 14
        # 对比“迁移建出来的表”和“models.py 里定义的表”：没有任何差异
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
        assert diff == []
    engine.dispose()


def test_downgrade_removes_all_tables(tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    config = _alembic_config(url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")

    engine = make_engine(url)
    with engine.connect() as connection:
        tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
        assert tables == set()
    engine.dispose()
