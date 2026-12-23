from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker
from infra.db.config import get_database_url


def get_engine(database_url:str | None = None) -> Engine:

    if database_url is None:
        database_url = get_database_url()

    engine = create_engine(database_url, pool_pre_ping=True)

    return engine


def get_session_factory(engine:Engine | None = None) -> sessionmaker[Session]:

    if engine is None:
        engine = get_engine()

    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    return session

