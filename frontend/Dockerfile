# 前端镜像，分两个阶段（multi-stage build）：
#   第 1 阶段用 Node 把 React 代码打包成静态文件（dist/）
#   第 2 阶段只把打包结果放进 nginx —— 最终镜像里没有 Node 和 node_modules，体积小
FROM node:24-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.28-alpine
# 基础镜像发布后，Alpine 又出了安全修复（Trivy 10/21 报出 nginx、musl、pcre2、zlib 等有修复版的高危漏洞）
# → 构建时把系统包升级到最新修复版；--no-cache：不留下包索引，镜像不变大
RUN apk upgrade --no-cache
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
