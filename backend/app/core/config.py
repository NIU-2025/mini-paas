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

    def database_url(self):
        return URL.create('mysql+pymysql', username=self.db_user, password=self.db_password,
                          host=self.db_host, port=self.db_port, database=self.db_name,
                          query={'charset': 'utf8mb4'})


settings = Settings()
