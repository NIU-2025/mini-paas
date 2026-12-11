#!/bin/sh
set -eu

chown developer:developer /workspace
if [ "${MINI_PAAS_SSH_ENABLED:-0}" != 1 ]; then
    exec runuser -u developer -- sleep infinity
fi

test -n "${SSH_PASSWORD:-}"
test -s /run/ssh-hostkeys/ssh_host_ed25519_key
install -d -m 755 /run/sshd
printf 'developer:%s\n' "$SSH_PASSWORD" | chpasswd
unset SSH_PASSWORD
/usr/sbin/sshd -t -f /etc/ssh/sshd_config
exec /usr/sbin/sshd -D -e -f /etc/ssh/sshd_config
