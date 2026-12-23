# Mini-PaaS

**基于 Kubernetes 的轻量级容器工作空间管理平台，集成 AI Agent、知识库与资源监控。**

Mini-PaaS 面向希望统一管理容器工作空间的学习和实验场景。平台通过 Vue 3 与 FastAPI 提供统一入口，使用 Kubernetes 管理实例和资源隔离，并结合 Agent、RAG 和监控能力，帮助用户创建、使用及排查容器实例。

> 本仓库中的部署清单包含特定实验环境的镜像地址、节点名和存储配置。部署前需要按实际环境调整；当前清单为单集群、单副本实验配置，不代表已验证的高可用生产方案。

## 功能概览

### 用户与工作空间

- 邮箱验证码注册、登录、找回密码，JWT 身份认证和角色授权。
- 用户使用独立的 Kubernetes Namespace；配合 ResourceQuota、LimitRange、NetworkPolicy 和 RBAC 管理工作空间。
- 管理员管理用户、角色和资源配额；用户查看自己的资源申请量及剩余额度。

### 容器实例与远程访问

- 从可用镜像创建实例，选择 CPU、内存和工作目录容量。
- 创建和管理 Deployment、Pod 与 PVC，支持启动、停止、重启、重建及删除实例。
- 实例状态由数据库和 Kubernetes 协同管理，后台对账任务处理状态与资源清理。
- 查看实例日志；通过 Web Terminal 访问容器。对于已启用 SSH 且符合配置的镜像，可使用 SSH 连接。
- 实例停止、重启时保留工作目录；**删除实例会进入关联资源及 PVC 清理流程，工作目录数据可能无法恢复**。底层 PV 的最终处理取决于存储配置及回收策略。

### 镜像管理与构建

- 管理平台镜像，设置镜像地址、启动方式、拉取策略及可用状态；支持从私有 Registry 导入。
- 管理员在启用构建功能后可创建镜像构建任务，查看任务状态和结果；构建流程结合 BuildKit、私有 Registry 和镜像扫描策略。
- 构建能力依赖额外的构建命名空间、网络、仓库访问和运行环境，并不是部署前后端后自动具备。

### 集群、工作负载与存储监控

- 查看集群节点和工作空间的状态、资源申请以及 CPU、内存使用情况。
- 管理员按集群组件、平台服务、用户实例等分类查看工作负载；查看异常、容器状态、事件、日志及资源趋势。
- 查看 PVC、PV 和 Pod 的存储关联。实际用量优先使用可用的卷指标；目录扫描得到的是估算值，指标、权限或容器工具不可用时显示暂无数据。
- 在授权范围内管理其他普通用户的实例；平台服务控制器配置页面提供受限制的 YAML 查看、校验与编辑。

### AI 助手

- 基于 LangGraph 和工具调用处理平台相关问题，支持对话和 SSE 输出。
- 结合用户角色与资源归属访问工具；涉及实例变更等写操作时，先生成操作计划并由用户确认。
- 支持会话历史、摘要、记忆和检查点；通过 PostgreSQL 保存 Agent 检查点，并提供恢复机制。
- 支持助手运行记录和可观测信息；Langfuse 的能力需要配置对应服务和凭据。

### 知识库、RAG 与报告

- 支持上传、解析、分块和索引文档，格式包括 TXT、Markdown、PDF、DOCX、XLSX、PPTX、PNG、JPG/JPEG；图片与扫描内容依赖 OCR。
- 使用 Qdrant 和外部 Embedding 服务进行向量检索，结合 BM25、RRF 融合及可选重排；检索受用户权限约束。
- 助手可根据检索结果生成带来源的回答；检索、模型或相关依赖不可用时功能可能降级。
- 支持日快照及周、月报告任务；报告依赖相应定时任务、Worker 和数据源。

## 系统架构

```mermaid
flowchart TB
    User[用户与管理员浏览器] --> UI[Vue 3 + Nginx]
    UI -->|REST / SSE / WebSocket| API[FastAPI]
    API --> MySQL[(MySQL 业务数据)]
    API --> PG[(PostgreSQL Agent 检查点)]
    API --> K8s[Kubernetes API]
    API --> Model[LLM / Embedding / 可选重排服务]
    API --> Qdrant[(Qdrant)]
    API --> Registry[镜像仓库]
    API --> Observe[Metrics Server / Prometheus / Langfuse]
    Worker[知识入库与报告 Worker] --> MySQL
    Worker --> Qdrant
    Worker --> Model
    Worker --> Files[文档持久化存储]
    API --> Files
    K8s --> Workloads[用户 Namespace / Deployment / Pod / PVC]
```

| 组件 | 作用 |
|---|---|
| Vue 3、Element Plus、ECharts、xterm.js | 页面、图表和浏览器终端 |
| FastAPI、SQLAlchemy、Alembic | 业务 API、数据库访问和迁移 |
| MySQL | 用户、镜像、实例、配额、会话及知识库等业务数据 |
| PostgreSQL | Agent 检查点及恢复所需状态 |
| Kubernetes、Metrics Server | 工作负载、存储、资源隔离与实时指标 |
| Prometheus | 资源历史趋势和报告所需监控数据 |
| Qdrant、Embedding、可选重排服务 | 知识库索引与检索 |
| LangGraph、LLM、可选 Langfuse | 助手编排、模型调用和可观测性 |
| Registry、BuildKit、扫描工具 | 镜像存储、构建及扫描 |

## 技术栈

| 类别 | 技术 |
|---|---|
| 前端 | Vue 3、Vite、Element Plus、Pinia、Vue Router、Axios、ECharts、xterm.js |
| 后端 | Python 3.11、FastAPI、SQLAlchemy 2、Alembic、Kubernetes Python Client |
| 认证 | JWT、Argon2 密码哈希、邮箱验证码 |
| AI 与知识库 | LangGraph、LangChain OpenAI 兼容客户端、Qdrant、Tesseract OCR、tiktoken |
| 数据与运维 | MySQL 8、PostgreSQL、Kubernetes、Metrics Server、Prometheus、Docker Registry、Nginx |

版本和依赖以 [`backend/requirements.txt`](backend/requirements.txt)、[`frontend/package.json`](frontend/package.json) 及实际部署清单为准。

## 项目结构

```text
mini-paas/
├── backend/
│   ├── app/
│   │   ├── agent/                # Agent、工具、会话和检查点
│   │   ├── api/                  # HTTP / SSE / WebSocket 接口
│   │   ├── core/                 # 配置、认证与 Token 预算
│   │   ├── knowledge/            # 文档处理、检索、入库和报告
│   │   ├── models/、schemas/     # 数据模型与接口结构
│   │   └── services/             # Kubernetes、实例、监控和镜像等业务
│   ├── alembic/                  # MySQL 迁移
│   ├── eval/knowledge/           # 知识检索评测
│   ├── tests/                    # 后端测试
│   ├── .env.example              # 开发配置示例
│   └── Dockerfile
├── frontend/
│   ├── src/                      # 页面、组件、路由和接口封装
│   ├── tests/                    # 前端测试
│   ├── Dockerfile
│   └── nginx.conf
├── deploy/kubernetes/
│   ├── backend/、frontend/       # 应用、权限和后台任务
│   ├── mysql/、PostgreSQL/       # 数据库及检查点迁移
│   ├── knowledge/                # Qdrant、文档存储和 Worker
│   ├── build/、monitoring/       # 镜像构建及监控授权
│   ├── configmap.yaml
│   └── secret.example.yaml
├── image/                        # SSH 镜像相关文件，详见该目录说明
├── scripts/                      # PowerShell 镜像构建和推送脚本
├── components.yaml               # Metrics Server 清单
└── README.md
```

## 运行条件

- 已配置 `kubectl` 的 Kubernetes 集群；用户工作空间网络隔离需要支持 NetworkPolicy 的 CNI。
- 可用的 StorageClass。清单中的 `local-path` 使用本地存储，注意节点故障、调度与数据持久化限制。
- 节点可访问的镜像仓库；私有仓库需要对应的拉取凭据。
- MySQL 和 PostgreSQL；知识库还需要 Qdrant、可访问的 Embedding 服务及文档存储。
- Metrics Server 用于实时 CPU/内存指标；Prometheus 用于历史趋势及报告数据。
- AI 功能需要配置兼容的 LLM 服务；邮件注册需要可用的 SMTP 服务。OCR 使用 Tesseract 及相应语言包。
- 本地开发建议 Python 3.11、Node.js 22；Kubernetes 对象操作需要正确的 kubeconfig 和权限。

## 本地开发

以下为 Windows PowerShell 示例。开发前请先准备可连接的 MySQL；如需 Agent 检查点、知识库等功能，还需准备对应服务并修改 `backend/.env`。本地运行不能替代目标 Kubernetes 集群中的网络和存储条件。

### 1. 启动后端

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

根据本机环境修改 `.env`，至少检查 MySQL 连接、`JWT_SECRET_KEY`、`EMAIL_CODE_PEPPER` 与 SMTP；不要提交真实密钥。示例中的 Registry、Qdrant、Prometheus 等地址是占位或环境特定值，必须自行核对。`backend/.env.example` 中存在重复的 Registry/SSH 项，配置时应去重，避免后项覆盖前项。

完成 MySQL 数据库和应用账号准备后，运行：

```powershell
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

接口文档：<http://127.0.0.1:8000/docs>。

如启用检查点，在 `.env` 配置可访问的 PostgreSQL 连接及 `CHECKPOINT_DB_PASSWORD`，并先执行检查点迁移：

```powershell
python -m app.cli migrate-checkpoints
```

### 2. 启动前端

```powershell
cd frontend
npm ci
npm run dev
```

访问 <http://localhost:5173>。Vite 将 `/api` 转发至本地 `127.0.0.1:8000`。本地启用文档入库或报告时，还需要单独启动对应 Worker；仅启动前后端不会自动处理这些后台任务。

## Kubernetes 部署

本节说明仓库清单的依赖顺序，适用于**首次部署**；请先在自己的测试环境验证。命令需要在仓库根目录执行，并确保当前 `kubectl` 指向目标集群。重复部署时，已存在的 Job 可能不能直接修改 Pod 模板，需要按运维流程处理，不能把删除数据库或 PVC 作为重建 Job 的步骤。

### 1. 部署前检查和配置

```bash
kubectl get nodes -o wide
kubectl get storageclass
kubectl get pods -A
```

检查并按环境修改：

1. **镜像**：统一检查前端、后端、两个迁移 Job、对账/恢复 CronJob、知识库 Worker、报告 Worker 和报告 CronJob 等清单中的镜像地址与标签。仓库现有清单的标签并不完全一致，不能假定只修改两个 Deployment 就完成升级。
2. **节点和存储**：检查清单中的 `nodeSelector`（如 `k8s-worker1`、`k8s-worker2`）及 `storageClassName: local-path`。`knowledge-documents` 为 `ReadWriteOnce`，使用它的后端和 Worker 应与实际存储的访问模式、节点调度相匹配。
3. **ConfigMap**：调整 `deploy/kubernetes/configmap.yaml` 和 `deploy/kubernetes/knowledge/configmap.yaml` 中的数据库、Registry、SMTP、Prometheus、LLM、Embedding、Qdrant 和功能开关。
4. **Secret**：根据 `deploy/kubernetes/secret.example.yaml` 准备不提交到仓库的 Secret 文件。MySQL 应用密码在初始化 Secret 与后端 Secret 中要一致；PostgreSQL 初始化与检查点连接使用的密码也要正确配置。JWT 和邮箱验证码密钥应使用不同的随机值。
5. **YAML 检查**：当前示例 `deploy/kubernetes/configmap.yaml` 有重复的配置键，`deploy/kubernetes/frontend/deployment.yaml` 的启动探针中也有重复的 `timeoutSeconds`。应用前请核对并去重，以免严格校验报错或产生歧义。
6. **镜像拉取**：多个清单引用 `registry-credentials`；根据实际仓库创建该 Secret，或修改清单中不需要的引用。确保集群节点能拉取镜像。
7. **外部指标与网络**：确认 Metrics Server、Prometheus、CNI、Registry 和模型服务的地址及连通性；按实际需要检查 PostgreSQL NetworkPolicy。

构建与推送前后端镜像的 PowerShell 脚本见 [`scripts/`](scripts/)。例如，在仓库根目录：

```powershell
.\scripts\build-images.ps1 -Registry '<REGISTRY_HOST>' -Project '<PROJECT>' -Tag '<TAG>'
.\scripts\push-images.ps1 -Registry '<REGISTRY_HOST>' -Project '<PROJECT>' -Tag '<TAG>'
```

### 2. Namespace、配置和权限

```bash
kubectl apply -f deploy/kubernetes/namespace.yaml
kubectl apply -f deploy/kubernetes/configmap.yaml
kubectl apply -f deploy/kubernetes/knowledge/configmap.yaml
kubectl apply -f deploy/kubernetes/backend/rbac.yaml
```

使用本地准备好的 Secret 文件创建 Secret，例如 `kubectl apply -f <自己的-secret文件>`；不要把文件中的真实凭据提交到仓库。

### 3. 数据库和知识存储

```bash
kubectl apply -f deploy/kubernetes/mysql/headless-service.yaml
kubectl apply -f deploy/kubernetes/mysql/service.yaml
kubectl apply -f deploy/kubernetes/mysql/statefulset.yaml

kubectl apply -f deploy/kubernetes/PostgreSQL/init-configmap.yaml
kubectl apply -f deploy/kubernetes/PostgreSQL/headless-service.yaml
kubectl apply -f deploy/kubernetes/PostgreSQL/service.yaml
kubectl apply -f deploy/kubernetes/PostgreSQL/statefulset.yaml
kubectl apply -f deploy/kubernetes/PostgreSQL/network-policy.yaml

kubectl apply -f deploy/kubernetes/knowledge/documents-pvc.yaml
kubectl apply -f deploy/kubernetes/knowledge/qdrant-pvc.yaml
kubectl apply -f deploy/kubernetes/knowledge/qdrant-service.yaml
kubectl apply -f deploy/kubernetes/knowledge/qdrant-deployment.yaml
```

等待数据库与 Qdrant 就绪，并检查 PVC：

```bash
kubectl rollout status statefulset/mysql -n niu-service --timeout=600s
kubectl rollout status statefulset/postgresql -n niu-service --timeout=600s
kubectl rollout status deployment/knowledge-qdrant -n niu-service --timeout=600s
kubectl get pvc -n niu-service
```

PostgreSQL 初始化脚本仅在新数据目录初始化时生效；已有 PVC 时，修改 Secret 不会自动重置数据库中的账号密码。

### 4. 数据库迁移

确保两个数据库与对应凭据可用后，执行首次迁移：

```bash
kubectl apply -f deploy/kubernetes/backend/migration-job.yaml
kubectl wait --for=condition=complete job/mini-paas-migration -n niu-service --timeout=300s

kubectl apply -f deploy/kubernetes/PostgreSQL/migration-job.yaml
kubectl wait --for=condition=complete job/checkpoint-migration -n niu-service --timeout=300s
```

排查失败：

```bash
kubectl logs -n niu-service job/mini-paas-migration
kubectl logs -n niu-service job/checkpoint-migration
```

### 5. 应用与后台任务

```bash
kubectl apply -f deploy/kubernetes/backend/service.yaml
kubectl apply -f deploy/kubernetes/backend/deployment.yaml
kubectl apply -f deploy/kubernetes/frontend/service.yaml
kubectl apply -f deploy/kubernetes/frontend/deployment.yaml

kubectl apply -f deploy/kubernetes/backend/instance-reconciler-cronjob.yaml
kubectl apply -f deploy/kubernetes/backend/agent-recovery-cronjob.yaml
kubectl apply -f deploy/kubernetes/knowledge/worker-deployment.yaml
kubectl apply -f deploy/kubernetes/knowledge/report-worker-rbac.yaml
kubectl apply -f deploy/kubernetes/knowledge/report-worker-deployment.yaml
kubectl apply -f deploy/kubernetes/knowledge/report-cronjobs.yaml
```

知识库检索与报告是否启用由配置和依赖共同决定。镜像构建如需启用，还应检查 `deploy/kubernetes/build/` 下的 Namespace、RBAC、BuildKit 配置，以及 `deploy/kubernetes/backend/package-catalog-cronjob.yaml` 的目录同步任务和网络策略。存储目录扫描涉及 `pods/exec` 授权，应按实际目标命名空间及最小权限配置。

### 6. 验证

```bash
kubectl rollout status deployment/backend -n niu-service --timeout=600s
kubectl rollout status deployment/frontend -n niu-service --timeout=600s
kubectl get pods,svc,pvc -n niu-service
kubectl get cronjob -n niu-service
kubectl get apiservice v1beta1.metrics.k8s.io
```

前端 Service 当前示例使用 NodePort `30080`：

- 页面：`http://<NODE_IP>:30080/`
- 后端就绪检查：`http://<NODE_IP>:30080/api/health/ready`
- 接口文档：`http://<NODE_IP>:30080/api/docs`

就绪检查主要反映后端及 MySQL 连接，不代表 PostgreSQL、模型、Qdrant 或所有后台任务均已就绪；应分别检查各功能依赖。

### 7. 首个管理员

注册接口会创建普通用户；数据库迁移创建 `admin` / `user` 角色，但不会自动创建管理员账号。先配置 SMTP 并注册、验证目标账号，然后由有数据库管理权限的人员在受控环境中为该账号配置管理员角色。已有管理员可通过用户管理页面管理角色。

例如，确认用户名及角色后，在 MySQL 中为指定账号替换为管理员角色（将占位用户名替换为已核验账号；执行前先备份并确认目标）：

```sql
START TRANSACTION;
SELECT id, username FROM users WHERE username = '<USERNAME>' FOR UPDATE;
DELETE ur FROM user_roles ur JOIN users u ON u.id = ur.user_id
WHERE u.username = '<USERNAME>';
INSERT INTO user_roles (user_id, role_id)
SELECT u.id, r.id FROM users u JOIN roles r ON r.role_code = 'admin'
WHERE u.username = '<USERNAME>';
COMMIT;
```

该示例会替换目标账号的原有角色。完成后核对 `user_roles`，让用户重新登录，并按需要初始化对应 Namespace。请勿使用默认密码或把数据库凭据写入仓库。

## 常用运维命令

```bash
# 查看平台资源
kubectl get pods,svc,pvc -n niu-service -o wide

# 后端日志
kubectl logs -n niu-service deploy/backend --tail=200

# 重新初始化所有用户的 Namespace
kubectl exec -n niu-service deploy/backend -- python -m app.cli provision-all-user-namespaces

# 初始化指定用户的 Namespace
kubectl exec -n niu-service deploy/backend -- python -m app.cli provision-namespace --username <USERNAME>

# 执行一次实例状态对账
kubectl exec -n niu-service deploy/backend -- python -m app.cli reconcile-instances
```

实例对账和 Agent 恢复任务带有依赖检查及等待；如果依赖长时间不可用，应结合 Job 事件和日志排查 MySQL、PostgreSQL、Kubernetes API 及权限，而不是只根据某次 Pod 的状态判断整个服务。

## 关键配置说明

| 场景 | 配置位置 / 关键项 |
|---|---|
| MySQL | `DB_HOST`、`DB_PORT`、`DB_NAME`、`DB_USER`、`DB_PASSWORD` |
| Agent 与模型 | `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`、`LLM_MAX_OUTPUT_TOKENS` |
| Agent 检查点 | `CHECKPOINT_DB_*`、`CHECKPOINT_RETRY_INTERVAL_SECONDS` |
| 知识库 | `QDRANT_URL`、`QDRANT_API_KEY`、`EMBEDDING_*`、`KNOWLEDGE_RETRIEVAL_ENABLED` |
| 重排 | `RERANKER_API_URL`、`RERANKER_MODEL`、`RERANKER_API_KEY`；未配置时不启用 |
| 报告 | `KNOWLEDGE_REPORT_ENABLED`、报告 Worker 和 CronJob |
| 监控 | `PROMETHEUS_BASE_URL`，以及 Metrics Server、卷用量采集相关配置 |
| 镜像构建 | `IMAGE_BUILD_ENABLED`、`REGISTRY_*`、`BUILD_*` 及构建命名空间 |
| Token 预算 | `INTERNAL_BUDGET_*`；内部使用固定分词器计量，不等同于供应商计费 Token |

完整配置及当前部署值分别参考 [`backend/.env.example`](backend/.env.example)、[`deploy/kubernetes/configmap.yaml`](deploy/kubernetes/configmap.yaml)、[`deploy/kubernetes/knowledge/configmap.yaml`](deploy/kubernetes/knowledge/configmap.yaml) 和 [`deploy/kubernetes/secret.example.yaml`](deploy/kubernetes/secret.example.yaml)。功能启用后仍需对应服务、权限、网络和存储均可用。

### 检索与 Token 预算

向量检索与 BM25 的阈值分别由 `KNOWLEDGE_DENSE_SCORE_THRESHOLD`、`KNOWLEDGE_BM25_SCORE_THRESHOLD` 控制。两种分数尺度不同，BM25 原始分数 `0.75` 不表示 75% 的相关概率；应根据实际语料与测试集分别评估。可选重排不可用时，系统会按现有降级逻辑处理。

项目使用 `cl100k_base` 作为内部内容预算计量工具；内部估算不等于模型供应商的实际 Token 或费用。切换模型时，应结合实际上下文窗口、输出上限和任务观察结果调整预算。

## 测试

```bash
# 后端：从 backend 目录运行
pip install pytest
pytest
```

```bash
# 前端：从 frontend 目录运行
npm ci
npm test
npm run build
```

部分集成测试需要单独准备 MySQL、PostgreSQL、Kubernetes 或模型相关依赖；以具体测试中的环境要求为准。涉及资源删除、并发和失败恢复的测试应在隔离环境中执行。
