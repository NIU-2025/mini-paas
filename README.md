# Mini-PaaS 阶段一

本阶段提供 Vue、FastAPI 和 MySQL 的基础健康检查及 Kubernetes 部署，不包含业务表。

## Windows 本地开发

本地可使用 Python 3.11；容器目标版本为 Python 3.12。安装 Node.js 22 和 MySQL 8.0.34。以 MySQL 管理员执行以下 SQL，并替换密码：

```sql
CREATE DATABASE IF NOT EXISTS mini_paas CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER IF NOT EXISTS 'mini_paas_app'@'127.0.0.1' IDENTIFIED BY '123456';
GRANT ALL PRIVILEGES ON mini_paas.* TO 'mini_paas_app'@'127.0.0.1';
```

在 `backend` 中创建并激活虚拟环境，安装依赖，将 `.env.example` 复制为 `.env` 并填写密码：

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

后端启动时会执行一次 `SELECT 1` 并在控制台记录结果。`/health/live` 仅检查进程；`/health/ready` 会实际访问数据库。MySQL 8 的 `caching_sha2_password` 认证需要 `requirements.txt` 中的 `cryptography`。若看到错误码 1045，检查 `.env` 密码和数据库账号；`CREATE USER IF NOT EXISTS` 不会修改已有账号的密码。不要在日志或截图中公开密码。

另开终端执行 `cd frontend; npm ci; npm run dev`。Vite 将 `/api` 转发至本地后端。Alembic 使用相同配置，当前没有业务迁移。

## 镜像与部署

将以下占位符换成实际私人仓库地址。检查节点架构并按需使用 buildx 构建对应架构。不要提交真实凭据。

```powershell
docker login <REGISTRY_HOST>
docker build -t <REGISTRY_HOST>/<PROJECT>/mini-paas-frontend:v0.1.0 .\frontend
docker build -t <REGISTRY_HOST>/<PROJECT>/mini-paas-backend:v0.1.0 .\backend
docker push <REGISTRY_HOST>/<PROJECT>/mini-paas-frontend:v0.1.0
docker push <REGISTRY_HOST>/<PROJECT>/mini-paas-backend:v0.1.0
```

若节点无法拉取 Docker Hub，需将 mysql:8.0.34 转存私人仓库并修改 StatefulSet 镜像。Worker 的 containerd 需要能访问并信任仓库。

安装 v0.0.37 Local Path Provisioner，检查其 StorageClass 不为默认值和节点存储路径，再按顺序部署：

```powershell
kubectl get nodes -o wide
kubectl apply -f https://raw.githubusercontent.com/rancher/local-path-provisioner/v0.0.37/deploy/local-path-storage.yaml
kubectl get pods -n local-path-storage
kubectl get storageclass
kubectl apply -f deploy/kubernetes/namespace.yaml
kubectl apply -f deploy/kubernetes/configmap.yaml
```

复制 `secret.example.yaml` 为 `secret.yaml`，填写两个一致的应用密码及 root 密码，再执行 `kubectl apply -f deploy/kubernetes/secret.yaml`。通过 `kubectl create secret docker-registry registry-credentials -n niu-service --docker-server=<REGISTRY_HOST> --docker-username=<USERNAME> --docker-password=<PASSWORD>` 创建仓库凭据。将两个 Deployment 的镜像占位符替换为真实镜像，然后：

```powershell
kubectl apply -f deploy/kubernetes/mysql/
kubectl rollout status statefulset/mysql -n niu-service
kubectl apply -f deploy/kubernetes/backend/service.yaml
kubectl apply -f deploy/kubernetes/backend/deployment.yaml
kubectl rollout status deployment/backend -n niu-service
kubectl apply -f deploy/kubernetes/frontend/
kubectl rollout status deployment/frontend -n niu-service
kubectl get pods,svc,pvc -n niu-service
```

访问 `http://<NodeIP>:30080` 和 `/api/health/ready`。检查 PVC 为 Bound。持久化验收时可按实施文档创建临时测试表、重建 mysql Pod、核对数据并删除该测试表；不要删除 PVC。local-path 为节点本地存储，不提供跨节点复制。已有 MySQL 数据目录不会因修改 Secret 自动重置密码。

排障时查看 `kubectl describe pod <名称> -n niu-service`、`kubectl logs deployment/backend -n niu-service`、`kubectl logs mysql-0 -n niu-service` 和 `kubectl describe pvc <名称> -n niu-service`。重点检查镜像拉取凭据、containerd 仓库信任、服务端点、密码一致性及节点磁盘。
