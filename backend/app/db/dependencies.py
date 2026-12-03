from app.db.session import SessionLocal


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        # Session 关闭会将连接归还连接池，而不一定断开物理连接。
        db.close()
