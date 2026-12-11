FROM ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391

# 1. 先更新源
RUN apt-get update

# 2. 再安装软件（把环境变量放在最前面）
RUN DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    openssh-server passwd bash ca-certificates git curl util-linux

# 3. 清理与创建用户（加入 || true 防止报错阻断）
RUN rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_* && \
    (getent passwd 1000 >/dev/null && userdel "$(getent passwd 1000 | cut -d: -f1)" || true) && \
    (getent group 1000 >/dev/null && groupdel "$(getent group 1000 | cut -d: -f1)" || true) && \
    groupadd -g 1000 developer && \
    useradd -m -u 1000 -g 1000 -s /bin/bash developer && \
    mkdir -p /workspace /run/sshd

COPY common/sshd_config /etc/ssh/sshd_config
COPY common/entrypoint.sh /usr/local/bin/mini-paas-entrypoint
RUN chmod 755 /usr/local/bin/mini-paas-entrypoint
WORKDIR /workspace
EXPOSE 22
ENTRYPOINT ["/usr/local/bin/mini-paas-entrypoint"]
