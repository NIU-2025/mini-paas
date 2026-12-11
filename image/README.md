# SSH 镜像（开发中）

以下文件尚未完成镜像构建或 SSH 登录验证，也尚未与平台后端接通。暂勿登记到平台或用于生产。

在仓库根目录的 PowerShell 中，替换仓库地址后手动构建和推送：

```powershell
$registry = '127.0.0.1:5000/mini-paas'
docker buildx build --platform linux/amd64 --load -f image/python/Dockerfile -t "$registry/workloads/python-ssh:3.11.15" image
docker buildx build --platform linux/amd64 --load -f image/ubuntu/Dockerfile -t "$registry/workloads/ubuntu-ssh:24.04" image
docker push "$registry/workloads/python-ssh:3.11.15"
docker push "$registry/workloads/ubuntu-ssh:24.04"
```

记录推送返回的 digest 及以下命令输出的安装包清单；完成 SSH 登录、权限及网络隔离验收后，通过平台私有仓库导入功能登记镜像。切勿覆盖已发布标签。

```powershell
docker run --rm --entrypoint dpkg-query "$registry/workloads/python-ssh:3.11.15" -W
docker run --rm --entrypoint dpkg-query "$registry/workloads/ubuntu-ssh:24.04" -W
```

SSH 启用时入口从 Secret 引用的 `SSH_PASSWORD` 初始化密码，并从只读挂载的 `/run/ssh-hostkeys/ssh_host_ed25519_key` 读取主机私钥。未设置密码时不会启动 SSH。
