from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.core.config import settings

engine = create_engine(settings.database_url(), pool_pre_ping=True,
                       pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow,
                       connect_args={'connect_timeout': 5})
SessionLocal = sessionmaker(bind=engine)
from app.services.system_logs import install
install(SessionLocal)
