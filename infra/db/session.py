"""Criação de Engine e fábrica de sessões SQLAlchemy para o PostgreSQL."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker
from infra.db.config import get_database_url


def get_engine(database_url: str | None = None) -> Engine:
    """Cria e retorna um Engine SQLAlchemy com verificação prévia de conexão.

    Args:
        database_url: URL de conexão opcional. Quando ``None``, utiliza o valor
            retornado por ``get_database_url()``.

    Returns:
        Instância configurada de ``Engine`` com ``pool_pre_ping=True``.
    """
    if database_url is None:
        database_url = get_database_url()

    engine = create_engine(database_url, pool_pre_ping=True)

    return engine


def get_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    """Cria e retorna uma fábrica de sessões ORM configurada para transações explícitas.

    Args:
        engine: Instância opcional de ``Engine``. Quando ``None``, um novo
            engine é criado via ``get_engine()``.

    Returns:
        Objeto ``sessionmaker[Session]`` com ``autoflush=False`` e
        ``expire_on_commit=False``.
    """
    if engine is None:
        engine = get_engine()

    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    return session
