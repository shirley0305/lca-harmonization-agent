# 12/25 数据库镜像：官方 postgres:17-alpine + pgvector 扩展（方法知识库的向量存进数据库，见 backend/app/agent/vector_store.py）
#
# 为什么自己编译，不直接用 pgvector/pgvector 镜像：那个镜像是 Debian 底，现有数据卷是 Alpine（musl）建的，
# 两种系统的文字排序规则不同，换底层后已有的文字索引可能对不上。同一个 Alpine 底只多一个扩展，旧数据卷直接能用。
FROM postgres:17-alpine

ARG PGVECTOR_VERSION=0.8.1

# 只在构建时装编译工具，编译完删掉（镜像几乎不变大）
# with_llvm=no：不生成 JIT 用的位码（不需要和数据库同版本的 clang）；OPTFLAGS=""：不针对构建机的 CPU 优化，换台服务器也能跑
RUN apk add --no-cache --virtual .build-deps git build-base \
    && git clone --branch "v${PGVECTOR_VERSION}" --depth 1 https://github.com/pgvector/pgvector.git /tmp/pgvector \
    && make -C /tmp/pgvector with_llvm=no OPTFLAGS="" \
    && make -C /tmp/pgvector with_llvm=no install \
    && rm -rf /tmp/pgvector \
    && apk del .build-deps
