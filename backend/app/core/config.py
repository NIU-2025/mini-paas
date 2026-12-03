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

    def database_url(self):
        return URL.create('mysql+pymysql', username=self.db_user, password=self.db_password,
                          host=self.db_host, port=self.db_port, database=self.db_name,
                          query={'charset': 'utf8mb4'})


settings = Settings()
