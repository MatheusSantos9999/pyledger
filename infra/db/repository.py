"""Repositório transacional ligando a camada de domínio pura ao PostgreSQL via SQLAlchemy."""

from infra.db.models import AccountModel, UserModel, TransactionModel, LedgerEntryModel, IdempotencyKeyModel
from domain.services import deposit, transfer
from domain.entities import Account
from domain.enums import AccountStatus
from domain.exceptions import DuplicateUserError, AccountNotFoundError, SameAccountTransferError
from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError,DataError
from hashlib import sha256
from json import dumps


def _to_domain_account(account_model: AccountModel) -> Account:
    """Converte um modelo ORM ``AccountModel`` na entidade pura de domínio ``Account``.

    Args:
        account_model: Instância ORM carregada da tabela ``accounts``.

    Returns:
        Entidade ``Account`` desacoplada do ORM com ``status`` convertido para ``AccountStatus``.
    """
    account_status = AccountStatus(account_model.status)
    account = Account(account_model.id, account_model.user_id, account_model.currency, account_status, account_model.balance, account_model.created_at, account_model.updated_at)
    return account


def _persist_transaction_and_entries():
    """Helper planejado para centralizar a persistência de transações e lançamentos no ledger.

    Note:
        Placeholder intencional: será implementado na próxima refatoração do
        repositório para eliminar duplicação entre depósito e transferência.
    """
    pass


def _compute_request_hash(payload:dict) -> str:
    """Calcula o hash SHA-256 determinístico de um payload em JSON canônico.

    Ordena as chaves e remove espaços supérfluos antes da codificação em UTF-8,
    garantindo que payloads semanticamente equivalentes produzam o mesmo digest
    de 64 caracteres hexadecimais para validação de idempotência.

    Args:
        payload: Dicionário serializável em JSON representando os parâmetros
            da operação financeira.

    Returns:
        String hexadecimal SHA-256 de 64 caracteres.
    """
    canonical_json = dumps(payload, sort_keys=True, separators=(",",":"), ensure_ascii=False)
    request_hash = sha256(canonical_json.encode("utf-8")).hexdigest()

    return request_hash


def create_user_with_account(session: Session, full_name:str, email:str, cpf:str, password_hash:str, currency:str = "BRL") -> tuple[UserModel, AccountModel]:
    """Cria um usuário e sua conta financeira inicial em uma única transação ACID.

    Args:
        session: Sessão SQLAlchemy ativa.
        full_name: Nome completo do usuário.
        email: Endereço de e-mail único do usuário.
        cpf: CPF numérico com 11 dígitos sem pontuação.
        password_hash: Hash seguro da senha do usuário.
        currency: Código ISO de 3 letras da moeda da conta. Padrão: ``"BRL"``.

    Returns:
        Tupla ``(UserModel, AccountModel)`` contendo o usuário e a conta persistidos
        com saldo inicial ``Decimal("0.00")``.

    Raises:
        DuplicateUserError: Se ``email`` ou ``cpf`` violarem restrição de unicidade (SQLSTATE 23505).
        ValueError: Se alguma constraint ``CHECK`` de integridade for violada.
        DataError: Se algum dado exceder tamanho ou tipo aceito pelo PostgreSQL.
    """
    try:
        user = UserModel(full_name = full_name, email = email, cpf = cpf, password_hash = password_hash)
        session.add(user)
        session.flush()

        account = AccountModel(user_id = user.id, currency = currency, balance = Decimal("0.00"))
        session.add(account)
        session.commit()

    except IntegrityError as exc:
        session.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise DuplicateUserError("Email ou CPF já cadastrado") from exc
        
        raise ValueError(f"Formato Inválido {exc.orig}") from exc

    except DataError as exc:
        session.rollback()
        raise

    except Exception as exc:
        session.rollback()
        raise 

    return (user, account)


def get_account_by_id(session: Session, account_id: int) -> AccountModel | None:
    """Busca uma conta financeira pela chave primária.

    Args:
        session: Sessão SQLAlchemy ativa.
        account_id: Identificador da conta na tabela ``accounts``.

    Returns:
        Instância ``AccountModel`` encontrada ou ``None`` se inexistente.
    """
    model = session.get(AccountModel, account_id)
    return model


def get_account_by_user_id(session: Session, user_id: int) -> AccountModel | None:
    """Busca a conta financeira associada a um usuário específico.

    Args:
        session: Sessão SQLAlchemy ativa.
        user_id: Identificador do usuário na tabela ``users``.

    Returns:
        Instância ``AccountModel`` vinculada ao usuário ou ``None`` se inexistente.
    """
    stmt = select(AccountModel).where(AccountModel.user_id == user_id)
    result = session.execute(stmt)
    return result.scalar_one_or_none()


def execute_deposit(session:Session, account_id:int, amount:Decimal, description:str | None = None) -> TransactionModel:
    """Executa e persiste um depósito com lock de linha (``FOR UPDATE``) em transação ACID.

    Aplica as validações puras de ``domain.services.deposit``, atualiza o saldo da
    conta, registra a transação em ``transactions`` e grava o lançamento ``CREDIT``
    em ``ledger_entries``. Em qualquer erro, realiza rollback completo.

    Args:
        session: Sessão SQLAlchemy ativa.
        account_id: ID da conta de destino do depósito.
        amount: Valor monetário positivo em ``Decimal`` (máximo 2 casas decimais).
        description: Descrição opcional da transação.

    Returns:
        Instância ``TransactionModel`` persistida com status ``COMPLETED``.

    Raises:
        AccountNotFoundError: Se a conta de destino não existir.
        InvalidAmountError: Se ``amount`` for inválido segundo as regras de domínio.
        InactiveAccountError: Se a conta de destino não estiver ativa.
    """
    try:
        stmt = select(AccountModel).where(AccountModel.id == account_id).with_for_update()
        result = session.execute(stmt).scalar_one_or_none()

        if result is None:
            raise AccountNotFoundError("Conta não encontrada")
    
        domain_account = _to_domain_account(result)
        domain_tx, domain_entries = deposit(domain_account, amount, description)

        result.balance = domain_account.balance
        result.updated_at = domain_account.updated_at        

        tx_model = TransactionModel(type = domain_tx.type.value, status = domain_tx.status.value, amount = domain_tx.amount, source_account_id = None, destination_account_id=domain_tx.destination_account_id, description = domain_tx.description)
        session.add(tx_model)
        session.flush()

        for entry in domain_entries:
            ledger_entry = LedgerEntryModel(transaction_id = tx_model.id, entry_type=entry.entry_type.value, account_id=entry.account_id, amount = entry.amount)
            session.add(ledger_entry)

        session.commit()
       
    except Exception:
        session.rollback()
        raise

    return tx_model


def execute_transfer(session:Session, source_account_id:int, destination_account_id:int, amount:Decimal, description:str | None = None) -> TransactionModel:
    """Executa e persiste uma transferência entre contas com lock ordenado anti-deadlock.

    Trava origem e destino em uma única consulta ordenada por ``accounts.id ASC``
    com ``FOR UPDATE``, valida a operação via ``domain.services.transfer``, atualiza
    ambos os saldos e persiste a transação junto dos dois lançamentos (``DEBIT`` e
    ``CREDIT``) em uma única transação ACID.

    Args:
        session: Sessão SQLAlchemy ativa.
        source_account_id: ID da conta de origem (debitada).
        destination_account_id: ID da conta de destino (creditada).
        amount: Valor monetário positivo em ``Decimal`` (máximo 2 casas decimais).
        description: Descrição opcional da transferência.

    Returns:
        Instância ``TransactionModel`` persistida com status ``COMPLETED``.

    Raises:
        SameAccountTransferError: Se origem e destino forem a mesma conta.
        AccountNotFoundError: Se a conta de origem ou de destino não existir.
        InvalidAmountError: Se ``amount`` for inválido.
        InactiveAccountError: Se alguma das contas não estiver ativa.
        CurrencyMismatchError: Se as contas tiverem moedas distintas.
        InsufficientBalanceError: Se o saldo da conta de origem for insuficiente.
    """
    try:
        if source_account_id == destination_account_id:
            raise SameAccountTransferError("Erro, se trata da mesma conta!")

        stmt = select(AccountModel).where(AccountModel.id.in_([source_account_id, destination_account_id])).order_by(AccountModel.id.asc()).with_for_update()
        
        result = session.execute(stmt).scalars().all()
        accounts_by_id = {acc.id: acc for acc in result}

        source_model = accounts_by_id.get(source_account_id)
        destination_model = accounts_by_id.get(destination_account_id)

        if source_model is None or destination_model is None:
            raise AccountNotFoundError("Conta não encontrada")
        
        source_domain = _to_domain_account(source_model)
        dest_domain = _to_domain_account(destination_model)

        domain_tx, domain_entries = transfer(source_domain, dest_domain, amount, description)

        source_model.balance = source_domain.balance
        source_model.updated_at = source_domain.updated_at

        destination_model.balance = dest_domain.balance
        destination_model.updated_at = dest_domain.updated_at

        tx_model = TransactionModel(type = domain_tx.type.value, status = domain_tx.status.value, amount = domain_tx.amount, source_account_id = domain_tx.source_account_id, destination_account_id=domain_tx.destination_account_id, description = domain_tx.description)
        session.add(tx_model)
        session.flush()

        for entry in domain_entries:
            ledger_entry = LedgerEntryModel(transaction_id = tx_model.id, entry_type=entry.entry_type.value, account_id=entry.account_id, amount = entry.amount)
            session.add(ledger_entry)
            
        session.commit()

    except Exception:
        session.rollback()
        raise

    return tx_model


def get_account_statement(sessin:Session, account_id: int, limit: int = 20, offset: int = 0) -> list[LedgerEntryModel]:
    """Retorna o extrato paginado de lançamentos contábeis de uma conta.

    Note:
        Placeholder intencional: será implementado na próxima etapa (Parte 3
        do repositório) junto com a consulta ordenada por ``created_at DESC``
        e controle de idempotência.
    """
    pass
