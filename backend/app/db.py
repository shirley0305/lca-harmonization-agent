"""数据库连接：引擎（engine）、会话（session）、所有表的基类（Base）。"""

import os
from pathlib import Path

from sqlalchemy import MetaData, create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

# 项目根目录（backend/app/db.py 往上三层）
ROOT_DIR = Path(__file__).resolve().parents[2]

# 数据库地址：默认是项目里的一个 SQLite 文件 data/app.db（不进 Git）
# 部署时通过环境变量 DATABASE_URL 换成 PostgreSQL，代码不用改
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{ROOT_DIR / 'data' / 'app.db'}")

# 约束命名规则：让每个外键、唯一约束都有固定的名字，以后用迁移修改表时才找得到它们
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """所有表（模型类）的基类。"""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def make_engine(url: str = DATABASE_URL):
    """创建数据库引擎。SQLite 默认不检查外键，这里打开检查。"""
    engine = create_engine(url)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection, _record):
            dbapi_connection.execute("PRAGMA foreign_keys=ON")

    return engine


engine = make_engine()

# 会话工厂：每次要读写数据库时，用 SessionLocal() 开一个会话（类似一次“对话”）
SessionLocal = sessionmaker(bind=engine)
