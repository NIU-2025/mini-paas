from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Literal
from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from sqlalchemy import URL


class Settings(BaseSettings):
    eval_concurrency: int = Field(1, ge=1, le=3)
    eval_daily_tokens: int = Field(2000000, ge=1000, le=100000000)
    eval_daily_calls: int = Field(1000, ge=1, le=10000)
    eval_namespace_uid: str = ""
    eval_cluster_ca_sha256: str = ""
    eval_cni_verified: bool = False
    eval_build_sha: str = "unknown"
    eval_build_dirty: bool | None = None
    eval_feedback_days: int = Field(90, ge=1, le=365)

    system_logs_enabled: bool = True
    system_log_min_level: Literal['DEBUG','INFO','WARNING','ERROR','CRITICAL'] = 'INFO'
    system_log_batch_size: int = Field(50, ge=1, le=500)
    system_alert_timeout_seconds: int = Field(45, ge=5, le=180)
    system_log_debug: bool = False
    system_log_queue_size: int = Field(1024, ge=32, le=65536)
    system_log_retention_days: int = Field(14, ge=1, le=365)
    system_error_retention_days: int = Field(90, ge=1, le=730)
    system_warning_retention_days: int = Field(30, ge=1, le=365)
    system_access_retention_days: int = Field(7, ge=1, le=30)
    system_alerts_enabled: bool = True
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')
    model_service_master_key: SecretStr = SecretStr('')
    model_service_trusted_targets: str = '{}'
    model_service_network_mode: Literal['direct', 'proxy'] = 'direct'
    model_service_proxy_url: SecretStr = SecretStr('')
    model_service_proxy_allowed_hosts: str = '[]'
    embedding_retention_hours: int = Field(24, ge=1, le=8760)
    embedding_capacity_query: str = 'min(kubelet_volume_stats_available_bytes{namespace="niu-service",persistentvolumeclaim="knowledge-qdrant"})'
    embedding_chunk_limit: int | None = None
    app_env: str = 'development'
    db_host: str = '127.0.0.1'
    db_port: int = 3306
    db_name: str = 'mini_paas'
    db_user: str = 'mini_paas_app'
    db_password: str
    db_pool_size: int = 5
    db_max_overflow: int = 5
    knowledge_storage_path: str = '/data/mini-paas/documents'
    knowledge_retrieval_enabled: bool = False
    knowledge_dense_score_threshold: float = Field(default=0.75, ge=0, le=1)
    knowledge_bm25_score_threshold: float = Field(default=0.75, ge=0)
    knowledge_dense_top_k: int = Field(20, ge=1, le=50)
    knowledge_bm25_top_k: int = Field(20, ge=1, le=50)
    knowledge_fusion_top_k: int = Field(20, ge=1, le=20)
    knowledge_final_top_k: int = Field(6, ge=1, le=8)
    knowledge_context_max_tokens: int = Field(3000, ge=256, le=8000)
    knowledge_context_max_bytes: int = Field(14000, ge=1024, le=40000)
    knowledge_search_timeout_seconds: int = Field(25, ge=3, le=60)
    knowledge_search_concurrency: int = Field(3, ge=1, le=16)
    knowledge_max_searches_per_run: int = Field(2, ge=1, le=5)
    embedding_revision: str = 'default'
    reranker_api_url: str = ''
    reranker_api_key: str = ''
    reranker_model: str = ''
    reranker_provider: str = 'generic'
    reranker_timeout_seconds: int = Field(8, ge=1, le=20)
    knowledge_report_enabled: bool = False
    knowledge_report_timezone: str = 'Asia/Shanghai'
    knowledge_report_worker_concurrency: int = Field(1, ge=1, le=3)
    knowledge_report_max_output_tokens: int = Field(2048, ge=256, le=4096)
    knowledge_report_lease_seconds: int = Field(180, ge=30, le=900)
    knowledge_report_max_attempts: int = Field(3, ge=1, le=6)
    knowledge_report_snapshot_wait_seconds: int = Field(7200, ge=0, le=86400)
    knowledge_report_step_seconds: int = Field(300, ge=150, le=3600)
    knowledge_report_batch_size: int = Field(100, ge=1, le=500)
    knowledge_job_timeout_seconds: int = Field(1800, ge=120, le=7200)
    knowledge_uploads_per_hour: int = Field(30, ge=1, le=1000)
    knowledge_capacity_mb: int = Field(1024, ge=1, le=100000)
    knowledge_max_pages: int = Field(300, ge=1, le=2000)
    knowledge_max_chunks: int = Field(10000, ge=10, le=20000)
    ocr_backend: str = 'tesseract'
    ocr_languages: str = 'chi_sim+eng'
    knowledge_max_upload_size_mb: int = Field(50, ge=1)
    knowledge_chunk_size: int = Field(500, ge=8, le=4096)
    knowledge_chunk_overlap: int = Field(100, ge=0)
    knowledge_tokenizer: str = 'cl100k_base'
    knowledge_worker_concurrency: int = Field(1, ge=1, le=8)
    knowledge_lease_seconds: int = Field(120, ge=30)
    knowledge_max_attempts: int = Field(3, ge=1, le=10)
    qdrant_url: str = 'http://qdrant:6333'
    qdrant_api_key: str = ''
    qdrant_collection: str = 'mini_paas_knowledge'
    embedding_api_base_url: str = ''
    embedding_api_key: str = ''
    embedding_model: str = ''
    embedding_dimensions: int | None = Field(None, gt=0)
    embedding_batch_size: int = Field(4, ge=1, le=128)
    checkpoint_db_host: str = '127.0.0.1'
    checkpoint_db_port: int = 5432
    checkpoint_db_name: str = 'mini_paas_checkpoint'
    checkpoint_db_user: str = 'mini_paas_checkpoint_app'
    checkpoint_db_password: str = ''
    checkpoint_db_pool_min_size: int = Field(default=1, ge=1)
    checkpoint_db_pool_max_size: int = Field(default=3, ge=1)
    checkpoint_db_connect_timeout_seconds: int = Field(default=5, ge=1)
    checkpoint_retry_interval_seconds: float = Field(default=5, gt=0)
    dependency_kubernetes_probe_timeout_seconds: float = Field(default=45, gt=0) # Kubernetes API 检查子进程总时限（秒）
    agent_platform_replica_max: int = Field(default=20, ge=1)
    agent_platform_rollout_timeout_seconds: int = Field(default=600, ge=1)
    agent_platform_diagnosis_timeout_seconds: int = Field(default=20, ge=1, le=120)
    agent_trace_retention_days: int = Field(default=90, ge=1, le=3650)
    agent_approval_ttl_seconds: int = Field(default=900, ge=1)
    agent_recovery_lease_seconds: int = Field(default=180, ge=1) 
    agent_recovery_batch_size: int = Field(default=20, ge=1) # 每次恢复任务处理的最大代理运行数
    agent_checkpoint_retention_days: int = Field(default=3, ge=1) # 默认保留30天的检查点，ge代表最小值为1天
    jwt_secret_key: str = ''
    jwt_algorithm: str = 'HS256'
    access_token_expire_minutes: int = 30
    smtp_host: str = ''
    smtp_port: int = 465
    smtp_username: str = ''
    smtp_password: str = ''
    smtp_from_email: str = ''
    smtp_from_name: str = 'Mini-PaaS'
    smtp_use_ssl: bool = True # 是否使用SSL
    smtp_use_starttls: bool = False # 是否使用STARTTLS
    smtp_timeout_seconds: int = 10
    smtp_api_key: str = ''
    email_code_expire_minutes: int = 5
    email_code_resend_interval_seconds: int = 60
    email_code_max_attempts: int = 5
    email_code_max_sends_per_hour: int = 5
    email_code_pepper: str = ''
    k8s_storage_class_name: str = 'local-path'
    default_user_quota_cpu_millicores: int = 2000
    default_user_quota_memory_mib: int = 2048
    default_user_quota_storage_gib: int = 20
    user_namespace_quota_pods: int = 3
    user_namespace_quota_pvcs: int = 3
    instance_max_cpu_millicores: int = 2000
    instance_max_memory_mib: int = 2048
    instance_max_storage_gib: int = 20
    instance_provisioning_timeout_seconds: int = 600
    instance_reconcile_batch_size: int = 100
    instance_log_max_tail_lines: int = 500
    registry_api_url: str = ''
    registry_image_prefix: str = 'DESKTOP-12UBIUV:5000'
    registry_repository_prefix: str = 'mini-paas/workloads/'
    registry_http_timeout_seconds: int = 8
    registry_username: str = ''
    registry_password: str = ''
    image_build_enabled: bool = False
    build_namespace: str = 'mini-paas-build'
    build_image: str = 'moby/buildkit:v0.23.2-rootless'
    build_scanner: str = 'aquasec/trivy:0.64.1'
    build_registry_check_image: str = 'curlimages/curl:8.24.0'
    build_registry_secret: str = ''
    build_timeout_seconds: int = Field(default=3600, ge=300, le=7200)
    build_context_limit: int = Field(default=524288, ge=16384, le=700000)
    build_max_attempts: int = Field(default=3, ge=1, le=5)
    build_block_critical: bool = True
    build_cpu: str = '1000m'
    build_memory: str = '1536Mi'
    build_storage: str = '12Gi'
    build_catalog_dir: str = '/var/lib/mini-paas/catalog'
    build_hub_sources: str = 'https://registry-1.docker.io'
    build_pip_sources: str = 'https://pypi.org/simple'
    build_npm_sources: str = 'https://registry.npmjs.org'
    build_apt_sources: str = ''
    build_uv_version: str = '0.8.22'
    build_python_version: str = '3.11'
    build_node_version: str = '22'
    ssh_allowed_cidrs: str = ''
    llm_api_key: str = ''
    llm_base_url: str = ''
    llm_model: str = ''
    llm_max_output_tokens: int = 2048
    langfuse_public_key: str = ''
    langfuse_secret_key: str = ''
    langfuse_base_url: str = ''
    langfuse_project_id: str = ''
    agent_max_tool_supplements: int = Field(2, ge=0, le=5)
    agent_max_list_pages: int = Field(3, ge=1, le=10)
    agent_max_list_items: int = Field(100, ge=1, le=500)
    agent_max_tool_calls: int = 10
    agent_max_parallel_write_operations: int = Field(default=2, ge=1, le=3)
    agent_max_parallel_read_tools: int = Field(default=3, ge=1, le=3)
    prometheus_base_url: AnyHttpUrl = 'http://monitoring-kube-prometheus-prometheus.monitoring.svc.cluster.local:9090'
    prometheus_timeout_seconds: int = Field(default=5, ge=1, le=30)
    prometheus_query_cache_ttl_seconds: int = Field(default=20, ge=0, le=300)
    prometheus_max_range_days: int = Field(default=7, ge=1, le=7)
    prometheus_max_points: int = Field(default=600, ge=2, le=600)
    workload_startup_grace_seconds: int = Field(default=120, ge=1, le=3600)
    workload_controller_allowlist: str = 'Deployment:backend,Deployment:frontend,Deployment:knowledge-qdrant,Deployment:knowledge-report-worker,Deployment:knowledge-worker,StatefulSet:mysql,StatefulSet:postgresql,CronJob:mini-paas-agent-recovery,CronJob:mini-paas-instance-reconciler,CronJob:mini-paas-package-catalog-sync,CronJob:knowledge-daily-snapshot,CronJob:knowledge-weekly-reports,CronJob:knowledge-monthly-reports,Job:mini-paas-migration,Job:checkpoint-migration'
    workload_storage_cache_seconds: int = Field(default=300, ge=30, le=3600)
    workload_storage_scan_timeout_seconds: int = Field(default=10, ge=1, le=60)
    workload_platform_namespaces: str = 'niu-service'
    workload_system_namespaces: str = 'kube-system,calico-system,monitoring'
    agent_max_iterations: int = 8
    agent_run_timeout_seconds: int = 120
    agent_intent_history_tokens: int = Field(default=1200, ge=0, le=10000)
    agent_intent_timeout_seconds: float = Field(default=30, gt=0, le=300)
    agent_intent_max_output_tokens: int = Field(default=3000, gt=0)
    agent_intent_response_format: Literal['json_object', 'json_schema', 'text'] = 'json_object'
    agent_tool_timeout_seconds: int = 15
    agent_recent_turns: int = 10
    agent_summary_token_budget: int = 2000
    agent_memory_token_budget: int = 1000
    agent_tool_result_token_budget: int = 4000
    agent_context_token_budget: int = 16000
    # Internal cl100k_base estimates, independent of provider usage/output limits.
    internal_budget_input_tokens: int = Field(default=42800, gt=0, le=1000000)
    internal_budget_safety_tokens: int = Field(default=1500, ge=0, le=1000000)
    # Existing prompt modules can exceed 5,500 tokens before permission context.
    internal_budget_system_tokens: int = Field(default=8000, gt=0, le=1000000)
    internal_budget_user_tokens: int = Field(default=1500, gt=0, le=1000000)
    internal_budget_summary_tokens: int = Field(default=3000, ge=0, le=1000000)
    internal_budget_history_tokens: int = Field(default=10000, ge=0, le=1000000)
    internal_budget_memory_tokens: int = Field(default=800, ge=0, le=1000000)
    internal_budget_tools_tokens: int = Field(default=3000, ge=0, le=1000000)
    internal_budget_tool_results_tokens: int = Field(default=8000, ge=0, le=1000000)
    internal_budget_evidence_tokens: int = Field(default=15000, ge=0, le=1000000)
    langfuse_query_timeout_seconds: int = Field(default=60, ge=1, le=300)
    langfuse_upload_timeout_seconds: int = Field(default=60, ge=1, le=300)
    langfuse_trace_cache_ttl_seconds: int = 60

    @field_validator('embedding_dimensions', mode='before')
    @classmethod
    def optional_dimension(cls, value):
        return None if value == '' else value

    @model_validator(mode='after')
    def knowledge_limits(self):
        from zoneinfo import ZoneInfo
        ZoneInfo(self.knowledge_report_timezone)
        if self.knowledge_chunk_overlap >= self.knowledge_chunk_size:
            raise ValueError('Chunk overlap must be smaller than chunk size')
        if self.knowledge_final_top_k > self.knowledge_fusion_top_k:
            raise ValueError('Final top K exceeds fusion top K')
        if self.internal_budget_input_tokens <= self.internal_budget_safety_tokens:
            raise ValueError('Internal input budget must exceed its safety margin')
        return self

    def database_url(self):
        return URL.create('mysql+pymysql', username=self.db_user, password=self.db_password,
                          host=self.db_host, port=self.db_port, database=self.db_name,
                          query={'charset': 'utf8mb4'})


settings = Settings()

# These old names were inconsistently interpreted as bytes or characters.
# Never reinterpret them as internal tokens; one startup warning suffices.
_legacy_budget_fields = {'agent_summary_token_budget', 'agent_memory_token_budget',
                         'agent_tool_result_token_budget', 'agent_context_token_budget'}
_configured_legacy = sorted(_legacy_budget_fields.intersection(settings.model_fields_set))
if _configured_legacy:
    import logging
    logging.getLogger('uvicorn.error').warning(
        'Deprecated agent budget settings ignored for internal token budgets: %s', ', '.join(_configured_legacy))
