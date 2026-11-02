"""测试迁移：从空数据库执行全部迁移后，表结构要和 models.py 完全一致。"""

from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, text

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
        assert len(tables) == 20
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


def test_factor_migration_keeps_existing_data(tmp_path):
    """表里已有因子时，升级要把旧的 GWP 搬到 factor_impact，降级再搬回来（不能报错、不能丢数据）。"""
    url = f"sqlite:///{tmp_path / 'test.db'}"
    config = _alembic_config(url)
    command.upgrade(
        config, "5f552abb30c6"
    )  # 只升到第一个迁移：旧结构，有 gwp100_value 列

    engine = make_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO factor_source (name, version, public_ok) VALUES ('SEFR', '1', 1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO emission_factor (factor_source_id, name, unit, gwp100_value) "
                "VALUES (1, 'Grid electricity', 'kWh', 0.41)"
            )
        )

    command.upgrade(config, "head")
    with engine.connect() as connection:
        code, value = connection.execute(
            text(
                "SELECT ef.code, fi.value FROM emission_factor ef "
                "JOIN factor_impact fi ON fi.factor_id = ef.id "
                "JOIN impact_category ic ON ic.id = fi.impact_category_id "
                "WHERE ic.code = 'gwp100'"
            )
        ).one()
    assert code == "F1"  # 旧因子拿到由 id 生成的临时编号
    assert value == 0.41  # 旧的 GWP 值搬进了 factor_impact

    command.downgrade(config, "5f552abb30c6")
    with engine.connect() as connection:
        restored = connection.execute(
            text("SELECT gwp100_value FROM emission_factor")
        ).scalar_one()
    assert restored == 0.41  # 降级后 GWP 值搬回原来的列
    engine.dispose()


def test_user_sign_in_migration_allows_the_admin_role(tmp_path):
    """10/31 加登录：角色多了 admin；降级时 admin 改回 researcher（旧的检查约束不认识 admin）。"""
    url = f"sqlite:///{tmp_path / 'test.db'}"
    config = _alembic_config(url)
    command.upgrade(config, "head")
    engine = make_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO app_user (name, email, role) VALUES ('A', 'a@x.com', 'admin')"
            )
        )
    command.downgrade(config, "b2d4f6a8c0e1")
    with engine.connect() as connection:
        assert (
            connection.execute(text("SELECT role FROM app_user")).scalar()
            == "researcher"
        )
    engine.dispose()


def test_old_activities_get_their_standard_units(tmp_path):
    """11/2：10/16 加单位标准化之前导入的活动 std_unit 是空的 → 迁移按原单位补上；认不出的仍留空。"""
    url = f"sqlite:///{tmp_path / 'test.db'}"
    config = _alembic_config(url)
    command.upgrade(config, "d4f6b8c0e2a3")
    engine = make_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO project (id, name, created_at) VALUES (1, 'P', CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text("INSERT INTO datapoint (id, project_id, name) VALUES (1, 1, 'D')")
        )
        for name, quantity, unit in [
            ("Electricity", 2.0, "kWh"),
            ("Bus", 750.0, "pax-km"),
            ("Mystery", 1.0, "bananas"),
        ]:
            connection.execute(
                text(
                    "INSERT INTO activity (datapoint_id, raw_name, name_scrubbed, quantity, unit) "
                    "VALUES (1, :n, :n, :q, :u)"
                ),
                {"n": name, "q": quantity, "u": unit},
            )
    command.upgrade(config, "head")
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT raw_name, std_quantity, std_unit FROM activity ORDER BY id")
        ).all()
    assert rows == [
        ("Electricity", 2.0, "kWh"),
        ("Bus", 750.0, "person*km"),
        ("Mystery", None, None),
    ]
    engine.dispose()
