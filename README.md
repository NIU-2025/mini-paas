# Mini-PaaS

**基于 Kubernetes 的轻量级容器实例管理平台**

Mini-PaaS 是一个基于 Kubernetes 构建的轻量级 PaaS 平台，采用 Vue 3 + FastAPI + MySQL 技术栈，为多用户提供容器实例创建、资源配额管理、工作空间管理、远程终端和集群资源监控等能力。

平台通过 Kubernetes API 实现容器工作负载的自动化管理，为每位用户分配独立的 Kubernetes Namespace，实现用户之间的资源隔离与配额控制。

## 一、项目功能

### 1. 用户管理

- 用户注册、邮箱验证码验证及登录。
- 邮箱验证码找回密码。
- JWT 身份认证与权限控制。
- 用户个人信息及密码管理。
- 管理员管理用户状态和角色。
- 为用户自动创建独立 Kubernetes Namespace。

### 2. 容器镜像管理

- 管理平台可供用户使用的容器镜像。
- 配置镜像地址、显示名称和镜像拉取策略。
- 配置容器启动命令及启动参数。
- 支持从私有 Docker Registry 导入镜像。
- 控制镜像启用状态及 SSH 支持能力。

### 3. 容器实例管理

- 根据镜像创建容器实例。
- 自定义实例 CPU、内存和存储规格。
- 自动创建 Kubernetes Deployment 和 PVC。
- 支持实例启动、停止、重启和重新创建。
- 支持实例删除及关联 Kubernetes 资源清理。
- 查看实例运行状态、Pod 状态和容器日志。
- 实例工作空间通过持久化存储保存数据。

### 4. 资源配额管理

- 为每位用户配置独立的 CPU、内存和存储配额。
- 统计用户资源配额、已预留资源和剩余配额。
- 创建实例前进行资源额度校验。
- 防止用户超额申请资源。
- 将用户资源配额同步至 Kubernetes ResourceQuota。
- 使用 LimitRange 限制单个容器及 PVC 的资源规格。
- 支持管理员调整用户资源配额。

### 5. 远程终端与 SSH

- 基于 xterm.js 实现浏览器 Web Terminal。
- 通过 WebSocket 与后端建立终端连接。
- 后端通过 Kubernetes Pod Exec 接口连接容器。
- 支持为指定镜像开启 SSH 能力。
- 自动创建 SSH Service、Secret 和 NetworkPolicy。
- 通过 Kubernetes NodePort 实现外部 SSH 连接。
- 根据实例所在节点返回 SSH 连接地址及端口。

### 6. 资源监控

**用户工作空间监控**

- 查看工作空间 Pod 数量及运行状态。
- 查看 CPU、内存资源 Requests。
- 查看 CPU、内存实际 Usage。
- 查看 Pod 运行状态、节点分布和重启次数。

**管理员集群监控**

- 查看集群节点总数及 Ready 状态。
- 查看节点 CPU、内存 Capacity 和 Allocatable。
- 查看集群资源 Requests 和实际 Usage。
- 查看节点 Pod 分布及运行情况。
- 查看各用户 Namespace 的资源使用情况。
- 查看前端、后端和数据库健康状态。

监控数据通过 Kubernetes Metrics API 获取，依赖 Metrics Server。

---

## 二、系统架构

```mermaid
flowchart TB
    User["用户 / 管理员浏览器"]
    Frontend["Vue 3 + Nginx 前端"]
    Backend["FastAPI 后端"]
    MySQL[("MySQL 数据库")]
    Registry["Docker Registry"]
    K8s["Kubernetes API Server"]

    User --> Frontend
    Frontend -->|"REST API / WebSocket"| Backend
    Backend --> MySQL
    Backend --> Registry
    Backend --> K8s

    subgraph Cluster["Kubernetes 集群"]
        K8s --> UserNS["用户独立 Namespace"]
        UserNS --> Deploy["Deployment / Pod"]
        UserNS --> PVC["PVC / 持久化工作空间"]
        UserNS --> Quota["ResourceQuota / LimitRange"]
        UserNS --> Policy["NetworkPolicy / RBAC"]

        K8s --> Metrics["Metrics Server"]
    end

    Backend -->|"Metrics API"| Metrics
```

### 核心组件说明

| 组件 | 主要职责 |
|---|---|
| Vue 3 + Nginx | 前端页面展示、API 代理和 WebSocket 转发 |
| FastAPI | 用户认证、业务接口、资源管理和 Kubernetes 操作 |
| MySQL | 保存用户、角色、镜像、实例及资源配额等业务数据 |
| Kubernetes | 管理容器实例、工作空间、网络策略及持久化存储 |
| Docker Registry | 提供平台及用户工作负载镜像 |
| Metrics Server | 提供 Kubernetes 节点和 Pod 的资源使用指标 |

### 用户资源隔离

平台为每位用户创建独立 Namespace，以用户名作为 Namespace 名称。

每个用户工作空间包含：

- ResourceQuota：限制工作空间资源总量。
- LimitRange：限制单个容器及 PVC 的资源规格。
- NetworkPolicy：限制工作空间入站网络流量。
- RoleBinding：授权后端服务访问用户工作空间内的指定资源。

用户创建实例时，平台会在对应 Namespace 中创建 Deployment 和 PVC，并通过资源预留机制管理用户配额。

---

## 三、技术栈

| 分类 | 技术 |
|---|---|
| 前端框架 | Vue 3 |
| 前端构建 | Vite 6 |
| UI 组件 | Element Plus |
| 状态管理 | Pinia |
| 路由管理 | Vue Router |
| HTTP 请求 | Axios |
| Web Terminal | xterm.js、WebSocket |
| 后端框架 | Python 3.11、FastAPI |
| ORM | SQLAlchemy 2 |
| 数据库 | MySQL 8.0 |
| 数据库迁移 | Alembic |
| 身份认证 | JWT |
| 密码安全 | Argon2 |
| 容器技术 | Docker |
| 容器编排 | Kubernetes |
| Kubernetes 接口 | Kubernetes Python Client |
| 监控 | Metrics Server |
| Web 服务 | Nginx |

---

## 四、项目目录

```text
mini-paas/
│
├── backend/                         # 后端项目
│   ├── app/
│   │   ├── api/                     # REST API 和 WebSocket 接口
│   │   ├── core/                    # 配置、认证、安全及参数校验
│   │   ├── db/                      # 数据库连接与 Session
│   │   ├── models/                  # SQLAlchemy 数据模型
│   │   ├── schemas/                 # Pydantic 数据结构
│   │   ├── services/                # 业务服务及 Kubernetes 操作
│   │   ├── cli.py                   # 后端命令行管理工具
│   │   └── main.py                  # FastAPI 应用入口
│   │
│   ├── alembic/                     # 数据库迁移
│   ├── tests/                       # 后端测试
│   ├── requirements.txt             # Python 依赖
│   ├── Dockerfile                   # 后端镜像构建
│   └── .env.example                 # 环境变量示例
│
├── frontend/                        # 前端项目
│   ├── src/
│   │   ├── api/                     # 后端接口封装
│   │   ├── components/              # 公共组件
│   │   ├── composables/             # 组合式逻辑
│   │   ├── layouts/                 # 页面布局
│   │   ├── router/                  # 路由配置
│   │   ├── stores/                  # Pinia 状态管理
│   │   ├── styles/                  # 全局样式
│   │   ├── utils/                   # 工具函数
│   │   └── views/                   # 页面视图
│   │
│   ├── tests/                       # 前端测试
│   ├── package.json                 # Node.js 依赖
│   ├── Dockerfile                   # 前端镜像构建
│   └── nginx.conf                   # Nginx 配置
│
├── deploy/
│   └── kubernetes/                  # Kubernetes 部署清单
│       ├── backend/                 # 后端 Deployment、RBAC、Job
│       ├── frontend/                # 前端 Deployment、Service
│       ├── mysql/                   # MySQL StatefulSet、Service
│       ├── namespace.yaml           # 平台 Namespace
│       ├── configmap.yaml           # 配置
│       └── secret.example.yaml      # Secret 配置模板
│
├── scripts/
│   ├── build-images.ps1             # 构建前后端镜像
│   └── push-images.ps1              # 推送前后端镜像
│
├── components.yaml                  # Metrics Server 部署清单
├── .gitignore
└── README.md
```

---

## 五、运行环境要求

### 本地开发环境

| 组件 | 版本 |
|---|---|
| Python | 3.11 |
| Node.js | 22 |
| MySQL | 8.0 |
| Docker | 已安装 |
| Kubernetes | 按需连接测试集群 |

### Kubernetes 部署环境

部署前需要准备：

1. 可正常运行的 Kubernetes 集群。
2. 支持 NetworkPolicy 的 CNI 网络插件。
3. 可动态创建 PVC 的 StorageClass。
4. Metrics Server（用于资源监控）。
5. 可供集群节点访问的容器镜像仓库。
6. 可供后端使用的 MySQL 持久化存储。

默认 StorageClass 名称为 `local-path`，可根据实际集群环境调整。

---

## 六、本地开发

### 1. 创建 MySQL 数据库

使用 MySQL 管理员账号执行：

```sql
CREATE DATABASE IF NOT EXISTS mini_paas
CHARACTER SET utf8mb4
COLLATE utf8mb4_0900_ai_ci;

CREATE USER IF NOT EXISTS 'mini_paas_app'@'127.0.0.1'
IDENTIFIED BY 'CHANGE_ME';

GRANT ALL PRIVILEGES ON mini_paas.*
TO 'mini_paas_app'@'127.0.0.1';
```

### 2. 启动后端

进入 backend 目录：

```powershell
cd backend

py -3.11 -m venv .venv

.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt

Copy-Item .env.example .env
```

修改 `.env`，填写数据库密码、JWT 密钥、邮箱 SMTP 配置及验证码 Pepper 等参数。

执行数据库迁移：

```powershell
alembic upgrade head
```

启动后端：

```powershell
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

后端 API 文档：

```text
http://127.0.0.1:8000/docs
```

### 3. 启动前端

另开终端：

```powershell
cd frontend

npm ci

npm run dev
```

前端访问地址：

```text
http://localhost:5173
```

Vite 已配置 `/api` 代理，默认转发到本地 FastAPI 服务。

本地开发环境下，若需要操作 Kubernetes 集群，请确保后端能够通过本机 kubeconfig 访问目标集群。

---

## 七、Kubernetes 部署

以下步骤以仓库当前 Kubernetes 清单为基础，部署前需要根据实际镜像仓库和集群环境修改配置。

### 1. 检查集群

```bash
kubectl get nodes -o wide

kubectl get storageclass

kubectl get pods -A
```

确认节点正常，且存在可用的 StorageClass。

如果集群尚未安装 Metrics Server，可执行：

```bash
kubectl apply -f components.yaml
```

### 2. 构建及推送镜像

在仓库根目录使用 PowerShell：

```powershell
.\scripts\build-images.ps1 `
  -Registry "<REGISTRY_HOST>" `
  -Project "<PROJECT>" `
  -Tag "v1.0.0"
```

推送镜像：

```powershell
.\scripts\push-images.ps1 `
  -Registry "<REGISTRY_HOST>" `
  -Project "<PROJECT>" `
  -Tag "v1.0.0"
```

将以下清单中的镜像地址修改为实际推送地址：

- `deploy/kubernetes/frontend/deployment.yaml`
- `deploy/kubernetes/backend/deployment.yaml`
- `deploy/kubernetes/backend/migration-job.yaml`
- `deploy/kubernetes/backend/instance-reconciler-cronjob.yaml`

确保 Kubernetes 节点能够访问镜像仓库。

如果仓库需要认证，还需要在 `niu-service` Namespace 中创建 `registry-credentials` Secret，与部署清单中的 `imagePullSecrets` 对应。

### 3. 修改配置文件

复制 Secret 模板：

```powershell
Copy-Item deploy/kubernetes/secret.example.yaml deploy/kubernetes/secret.yaml
```

修改 `secret.yaml`：

- `MYSQL_ROOT_PASSWORD`：MySQL root 密码。
- `MYSQL_PASSWORD`：MySQL 应用用户密码。
- `DB_PASSWORD`：后端数据库密码，必须与 `MYSQL_PASSWORD` 一致。
- `JWT_SECRET_KEY`：JWT 签名密钥。
- `EMAIL_CODE_PEPPER`：邮箱验证码哈希密钥。
- `SMTP_USERNAME`：SMTP 用户名。
- `SMTP_PASSWORD`：SMTP 密码或授权码。

修改 `deploy/kubernetes/configmap.yaml`：

- 数据库连接地址。
- 镜像仓库 API 地址。
- 镜像仓库地址前缀。
- 用户默认资源配额。
- 单个实例资源规格上限。
- StorageClass 名称。
- SMTP 邮件服务器地址及发送配置。
- `SSH_ALLOWED_CIDRS`：允许访问 SSH 的客户端来源网段。

注意：SSH 白名单必须填写客户端访问时实际使用的源 IP 或 CIDR。如果客户端经过 NAT、虚拟网卡或其他网络转发，应以目标网络实际观察到的源地址为准。

### 4. 创建平台 Namespace

```bash
kubectl apply -f deploy/kubernetes/namespace.yaml
```

### 5. 创建配置和权限

```bash
kubectl apply -f deploy/kubernetes/configmap.yaml

kubectl apply -f deploy/kubernetes/secret.yaml

kubectl apply -f deploy/kubernetes/backend/rbac.yaml
```

如果使用需要认证的镜像仓库，还需要创建 `registry-credentials` Secret。

### 6. 部署 MySQL

```bash
kubectl apply -f deploy/kubernetes/mysql/headless-service.yaml

kubectl apply -f deploy/kubernetes/mysql/service.yaml

kubectl apply -f deploy/kubernetes/mysql/statefulset.yaml
```

等待 MySQL 启动：

```bash
kubectl rollout status statefulset/mysql -n niu-service
```

### 7. 执行数据库迁移

```bash
kubectl apply -f deploy/kubernetes/backend/migration-job.yaml
```

等待迁移完成：

```bash
kubectl wait --for=condition=complete job/mini-paas-migration -n niu-service --timeout=180s
```

查看迁移日志：

```bash
kubectl logs job/mini-paas-migration -n niu-service
```

### 8. 部署后端

```bash
kubectl apply -f deploy/kubernetes/backend/service.yaml

kubectl apply -f deploy/kubernetes/backend/deployment.yaml
```

等待后端启动：

```bash
kubectl rollout status deployment/backend -n niu-service
```

### 9. 部署实例协调任务

```bash
kubectl apply -f deploy/kubernetes/backend/instance-reconciler-cronjob.yaml
```

该 CronJob 每分钟执行一次实例协调任务，用于处理实例创建状态、启停状态、异常清理及资源配额同步。

### 10. 部署前端

```bash
kubectl apply -f deploy/kubernetes/frontend/service.yaml

kubectl apply -f deploy/kubernetes/frontend/deployment.yaml
```

等待前端启动：

```bash
kubectl rollout status deployment/frontend -n niu-service
```

### 11. 检查部署状态

```bash
kubectl get pods,svc,pvc -n niu-service

kubectl get cronjob -n niu-service

kubectl get apiservice v1beta1.metrics.k8s.io
```

前端默认通过 NodePort 30080 对外提供访问。

访问地址：

```text
http://<NODE_IP>:30080
```

后端健康检查：

```text
http://<NODE_IP>:30080/api/health/ready
```

FastAPI 接口文档：

```text
http://<NODE_IP>:30080/api/docs
```

---

## 八、用户工作空间初始化

用户注册成功后，后端会自动尝试创建对应的 Kubernetes Namespace，并初始化资源配额、LimitRange、NetworkPolicy 和相关 RBAC 权限。

对于已有用户，或需要批量重新初始化用户工作空间的情况，可以执行：

```bash
kubectl exec -n niu-service deploy/backend -- python -m app.cli provision-all-user-namespaces
```

初始化指定用户：

```bash
kubectl exec -n niu-service deploy/backend -- python -m app.cli provision-namespace --username <USERNAME>
```

如果实例状态需要主动协调，也可以执行：

```bash
kubectl exec -n niu-service deploy/backend -- python -m app.cli reconcile-instances
```

---

## 九、默认资源配置

当前部署配置中的默认资源参数如下，均可通过环境变量及 ConfigMap 调整。

| 配置项 | 默认值 |
|---|---:|
| 用户 CPU 配额 | 2000m |
| 用户内存配额 | 2048Mi |
| 用户存储配额 | 20Gi |
| 用户最大 Pod 数 | 3 |
| 用户最大 PVC 数 | 3 |
| 单实例最大 CPU | 1000m |
| 单实例最大内存 | 1024Mi |
| 单实例最大存储 | 10Gi |
| 实例创建超时时间 | 600 秒 |
| 实例协调批次大小 | 100 |

当前实例可选规格：

| 资源 | 可选规格 |
|---|---|
| CPU | 250m / 500m / 1000m |
| 内存 | 256Mi / 512Mi / 1024Mi |
| 存储 | 1Gi / 5Gi / 10Gi |

注意：

- 用户资源配额中的 allocated 表示实例已预留资源，不等同于实际使用量。
- 实际 CPU 和内存使用量通过 Metrics Server 获取。
- 实例停止或重启不会删除工作空间 PVC。
- 永久删除实例会删除其 Deployment、Pod、PVC 和实例记录，工作空间文件也会随 PVC 删除。

---

## 十、重要部署说明

1. **数据库密码**：`MYSQL_PASSWORD` 与后端 `DB_PASSWORD` 必须保持一致。MySQL 已有持久化数据时，修改 Kubernetes Secret 不会自动修改现有数据库账号密码。

2. **持久化存储**：默认使用 `local-path`，数据保存在节点本地磁盘，不具备跨节点数据复制能力。MySQL 使用 StatefulSet 和 PVC，实例工作目录挂载至 `/workspace`。

3. **Metrics Server**：集群监控及工作空间实际资源使用量依赖 Kubernetes Metrics API。Metrics Server 不可用时，实际 Usage 指标可能无法获取。

4. **网络策略**：集群 CNI 必须支持 Kubernetes NetworkPolicy，否则用户工作空间的网络隔离及 SSH 来源限制无法按预期生效。

5. **镜像仓库**：后端需要能够访问 Registry V2 API，Kubernetes 节点需要能够拉取实际工作负载镜像。两者的网络访问条件需要分别确认。

6. **SSH 网络访问**：SSH 使用 Kubernetes NodePort，端口由 Kubernetes 分配。实例运行节点、节点防火墙、网络路由及 `SSH_ALLOWED_CIDRS` 必须相互匹配。

7. **生产配置**：生产环境设置 `APP_ENV=production`，后端通过 Kubernetes ServiceAccount 使用集群内配置访问 Kubernetes API，不依赖本地管理员 kubeconfig。

8. **部署规模**：当前 Kubernetes 清单默认采用单副本部署，MySQL 为单实例 StatefulSet，适用于当前项目部署规模，不代表高可用部署方案。

9. **敏感信息**：不要将数据库密码、SMTP 密码、JWT 密钥及其他真实凭据提交至 Git 仓库。

---

## 十一、测试

### 后端测试

```bash
cd backend

pip install pytest

pytest
```

### 前端测试

```bash
cd frontend

npm test
```

前端生产构建：

```bash
npm run build
```

---

## 十二、项目说明

Mini-PaaS 通过 Vue 3、FastAPI 和 Kubernetes 构建完整的容器实例管理流程，将用户管理、资源配额、容器实例生命周期、持久化工作空间、远程终端及集群监控整合在统一的平台中。

项目重点在于利用 Kubernetes 原生资源实现多用户工作空间隔离和容器实例自动化管理，形成从用户申请资源到容器创建、运行、监控和释放的完整管理闭环。

## RAG 检索配置

Agent、RAG 和报告模型请求的内部 Token 预算、调用入口及旧配置迁移，见 [内部输入 Token 预算](backend/TOKEN_BUDGET.md)。内部计数不是模型供应商的计费 Token，部署时需按实际模型窗口调整。

`KNOWLEDGE_DENSE_SCORE_THRESHOLD` 控制向量检索的 Cosine 相似度下限，范围为 0 到 1。 `KNOWLEDGE_BM25_SCORE_THRESHOLD` 控制 BM25 原始分数下限，范围为非负数。两者默认均为 0.75，分数尺度不同，应分别基于语料评估和调整。两个通道分别过滤，再按 RRF 融合。设置保存在 `backend/.env.example` 和 `deploy/kubernetes/knowledge/configmap.yaml`。

检索评测使用 `backend/eval/knowledge/run.py`，集成评测要求隔离的评测数据库、文档目录和 Qdrant 集合。比较调整前后的 Recall、Precision 和误召回后再部署阈值。

BM25 使用原始相关性分数，0.75 不表示 75% 的相关概率，当前没有实测依据修改默认阈值。使用隔离的 `_eval` 数据库、目录和 Qdrant 集合，先按 `python -m eval.knowledge.run check` 校验标注，再按现有 `seed`、`upgrade` 和 `run --actors <A用户ID> <B用户ID> <管理员ID>` 流程运行。保持语料、模型和租户不变，通过环境变量分别测试 0.0、0.25、0.5、0.75、1.0，保存每次输出文件再比较 Dense、BM25、混合召回及重排后的 Recall@20、Precision@6、无答案误命中和越权数。评测专用输出的 scores 是服务端阈值过滤之后的分布，观察低分候选需先在隔离环境将阈值降为 0。0 并非降低误召回的生产建议。候选命中不等于最终答案的证据支持，筛选仍受模型判断和漏召回影响，历史消息不批量重写。

本次会话标题功能需要执行 `alembic upgrade head`，新增 `title_state` 字段，历史会话按手动标题处理。首问入库时按当前用户现存会话数量生成兜底标题，再异步调用模型生成标题。删除会话或并发创建时编号可能重名。标题及证据筛选各可能增加一次模型调用和成本。助手消息时间保存在数据库的 UTC 时间，接口按 UTC 输出，页面按 Asia/Shanghai 显示。


## 检查点恢复与定时任务依赖

后端在后台连接 PostgreSQL，默认每 5 秒重试一次，可用 `CHECKPOINT_RETRY_INTERVAL_SECONDS` 调整。未配置 `CHECKPOINT_DB_PASSWORD` 时显示配置缺失，进程不会持续重试。环境变量和 Kubernetes Secret 的变更需要更新并重建使用它们的 Pod。检查点可用状态基于数据库连接、迁移版本以及相关表的只读查询，不能保证后续写入权限或运行中的所有请求成功。工具监控页展示处理当前请求的后端进程状态，多进程或多副本时各实例状态可能不同。

实例对账任务先使用业务账号执行 MySQL `SELECT 1`，并使用 ServiceAccount 列出当前 Namespace 中最多一个 Pod。Agent 恢复任务先使用各自业务账号对 MySQL 和 PostgreSQL 执行 `SELECT 1`。这些检查不替代数据库迁移，也不能保证后续业务操作一定成功。所有依赖共用 120 秒等待预算，每轮间隔 5 秒。MySQL 和 PostgreSQL 单次检查最多 5 秒，Kubernetes API 检查子进程默认最多 45 秒，可用 `DEPENDENCY_KUBERNETES_PROBE_TIMEOUT_SECONDS` 配置。子进程时限包括 Python 启动、模块导入和 API 请求，若总预算剩余不足则使用剩余时间。任务的 `activeDeadlineSeconds: 420` 覆盖依赖等待、任务执行和 Job 重试，现有 `backoffLimit: 1` 不变。

`concurrencyPolicy: Forbid` 继续生效。实例对账任务等待时，每分钟的新调度可能被跳过，避免任务积压并并发对账。日志会输出“正在等待 MySQL”“MySQL 已就绪”和依赖检查未通过的错误类型或 Kubernetes 状态码。总预算耗尽时，日志区分本轮未确认和之前检查成功的依赖。

部署时需重建前后端镜像并由运维人员自行选择标签，更新后端和前端 Deployment 以及两个 CronJob 的镜像引用。重新应用后端 ConfigMap、两个 CronJob 和两个 Deployment，滚动更新后端和前端。镜像标签及现有迁移 Job 保持由部署人员管理。

在测试环境可先使用 `kubectl get cronjob -n niu-service` 检查两个 CronJob 的配置和镜像，随后通过 `kubectl create job -n niu-service --from=cronjob/mini-paas-instance-reconciler <测试任务名>` 和对应的 `mini-paas-agent-recovery` 创建一次性测试任务，使用 `kubectl logs -n niu-service job/<测试任务名>` 检查依赖就绪日志及任务结果。分别验证 PostgreSQL 启动延迟后无需重启后端即可恢复工具状态，并在管理员助手监控页刷新确认。故障和超时验证应在隔离环境进行。
