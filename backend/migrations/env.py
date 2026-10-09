"""Alembic 迁移环境：告诉 Alembic 连哪个数据库、拿哪些表定义来对比生成迁移。"""

from logging.config import fileConfig

from alembic import context

from app import models  # noqa: F401  导入后所有表才会登记到 Base.metadata
from app.db import DATABASE_URL, Base, make_engine

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# 表定义的“标准答案”：autogenerate 拿它和数据库现状对比，算出要改什么
target_metadata = Base.metadata

# 数据库地址：测试可以通过 config 传入临时地址，平时用 DATABASE_URL
url = config.get_main_option("sqlalchemy.url") or DATABASE_URL


def run_migrations_offline() -> None:
    """离线模式：不连数据库，只把 SQL 打印出来（alembic upgrade --sql）。"""
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式：连上数据库，真正执行迁移。"""
    engine = make_engine(url)
    with engine.connect() as connection:
        if connection.dialect.name == "sqlite":
            # SQLite 改列时 batch 会“建新表 → 复制 → 删旧表 → 换名”，期间其他表的外键
            # 会暂时指向不存在的表；迁移期间先关掉外键检查（Alembic 文档推荐的做法）
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()  # 结束上面这句自动开启的事务，迁移再开自己的事务
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # SQLite 不支持直接修改列，batch 模式会“建新表 → 复制数据 → 换名”
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
