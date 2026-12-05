from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')
    app_env: str = 'development'
    db_host: str = '127.0.0.1'
    db_port: int = 3306
    db_name: str = 'mini_paas'
    db_user: str = 'mini_paas_app'
    db_password: str
    db_pool_size: int = 5
    db_max_overflow: int = 5
    jwt_secret_key: str = ''
    jwt_algorithm: str = 'HS256'
    access_token_expire_minutes: int = 30
    smtp_host: str = ''
    smtp_port: int = 465
    smtp_username: str = ''
    smtp_password: str = ''
    smtp_from_email: str = ''
    smtp_from_name: str = 'Mini-PaaS'
    smtp_use_ssl: bool = True
    smtp_use_starttls: bool = False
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
    instance_max_cpu_millicores: int = 1000
    instance_max_memory_mib: int = 1024
    instance_max_storage_gib: int = 10
    instance_provisioning_timeout_seconds: int = 600
    instance_reconcile_batch_size: int = 100
    instance_log_max_tail_lines: int = 500
    registry_api_url: str = ''
    registry_image_prefix: str = 'DESKTOP-12UBIUV:5000'
    registry_repository_prefix: str = 'mini-paas/workloads/'
    registry_http_timeout_seconds: int = 8
    ssh_allowed_cidrs: str = ''

    def database_url(self):
        return URL.create('mysql+pymysql', username=self.db_user, password=self.db_password,
                          host=self.db_host, port=self.db_port, database=self.db_name,
                          query={'charset': 'utf8mb4'})


settings = Settings()
