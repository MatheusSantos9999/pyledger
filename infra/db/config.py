"""Carregamento e validação de variáveis de ambiente para conexão com o banco."""

from dotenv import load_dotenv
import os

load_dotenv()


def _required_env(name: str) -> str:
    """Obtém uma variável de ambiente obrigatória em modo fail-fast.

    Args:
        name: Nome da variável de ambiente esperada.

    Returns:
        Valor da variável de ambiente sem espaços nas extremidades.

    Raises:
        ValueError: Se a variável não estiver definida ou contiver apenas espaços.
    """
    value = os.getenv(name)
    
    if value is None or value.strip() == "":
        raise ValueError(f"a variável de ambiente {name} não foi encontrada")

    return value.strip()


def get_database_url() -> str:
    """Retorna a URL de conexão do banco de dados principal.

    Returns:
        String de conexão PostgreSQL configurada em ``DATABASE_URL``.

    Raises:
        ValueError: Se ``DATABASE_URL`` não estiver definida ou estiver vazia.
    """
    database_url = _required_env("DATABASE_URL")
    return database_url


def get_test_database_url() -> str:
    """Retorna a URL de conexão do banco de dados de testes.

    Returns:
        String de conexão PostgreSQL configurada em ``TEST_DATABASE_URL``.

    Raises:
        ValueError: Se ``TEST_DATABASE_URL`` não estiver definida ou estiver vazia.
    """
    test_database_url = _required_env("TEST_DATABASE_URL")
    return test_database_url
