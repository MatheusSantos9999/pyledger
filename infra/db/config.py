from dotenv import load_dotenv
import os

load_dotenv()

def _required_env(name:str) -> str:

    value = os.getenv(name)
    
    if value is None or value.strip() == "":
        raise ValueError(f"a variável de ambiente {name} não foi encontrada")

    return value.strip()


def get_database_url() -> str:

    database_url = _required_env("DATABASE_URL")
    return database_url


def get_test_database_url() -> str:

    test_database_url = _required_env("TEST_DATABASE_URL")
    return test_database_url

