FROM python:3.11.15-slim-bookworm@sha256:d29f48a31a8b408ed19272ca1e7b10ebae13b240a27e862d3d4217c528e2e0c3

# 1. 更新源
RUN apt-get update

# 2. 安装必需的软件（把环境变量放前面）
RUN DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    openssh-server bash ca-certificates git curl util-linux

# 3. 清理缓存
RUN rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_*

# 4 & 5. 智能处理用户和组（不删除，直接修改或新建）
RUN if getent passwd 1000 >/dev/null; then \
        # 如果 UID 1000 存在，直接把它的名字改成 developer，并修改主目录
        usermod -l developer -d /home/developer -m "$(getent passwd 1000 | cut -d: -f1)"; \
    else \
        # 如果不存在，直接创建
        useradd -m -u 1000 -s /bin/bash developer; \
    fi && \
    if getent group 1000 >/dev/null; then \
        # 如果 GID 1000 存在，直接改名为 developer
        groupmod -n developer "$(getent group 1000 | cut -d: -f1)"; \
    else \
        groupadd -g 1000 developer; \
    fi && \
    mkdir -p /workspace /run/sshd

# 6. 复制文件并配置权限
COPY common/sshd_config /etc/ssh/sshd_config
COPY common/entrypoint.sh /usr/local/bin/mini-paas-entrypoint
RUN chmod 755 /usr/local/bin/mini-paas-entrypoint

WORKDIR /workspace
ENTRYPOINT ["/usr/local/bin/mini-paas-entrypoint"]