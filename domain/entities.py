"""Entidades puras da camada de domínio do PyLedger (sem acoplamento com ORM)."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from domain.enums import AccountStatus, TransactionType, TransactionStatus, EntryType


def utc_now() -> datetime:
    """Retorna o timestamp atual em UTC com fuso horário explícito.

    Returns:
        Instância ``datetime`` aware em ``timezone.utc``.
    """
    return datetime.now(timezone.utc)


@dataclass
class Account:
    """Entidade de domínio representando uma conta financeira.

    Attributes:
        id: Identificador único da conta.
        user_id: Identificador do usuário proprietário da conta.
        currency: Código ISO de 3 letras da moeda. Padrão: ``'BRL'``.
        status: Estado atual da conta (``ACTIVE``, ``BLOCKED`` ou ``CLOSED``).
        balance: Saldo atual da conta em ``Decimal`` (precisão de 2 casas decimais).
        created_at: Data e hora de criação em UTC.
        updated_at: Data e hora da última atualização em UTC.
    """

    id: int
    user_id: int
    currency: str = 'BRL'
    status: AccountStatus = AccountStatus.ACTIVE
    balance : Decimal = Decimal("0.00")
    created_at: datetime = field(default_factory = utc_now)
    updated_at: datetime = field(default_factory = utc_now)

    def is_active(self) -> bool:
        """Indica se a conta está ativa para receber ou enviar movimentações.

        Returns:
            ``True`` se ``status`` for ``AccountStatus.ACTIVE``; caso contrário, ``False``.
        """
        return self.status == AccountStatus.ACTIVE


@dataclass
class Transaction:
    """Entidade de domínio representando uma transação financeira.

    Attributes:
        type: Tipo da operação (``DEPOSIT`` ou ``TRANSFER``).
        amount: Valor monetário da operação em ``Decimal``.
        destination_account_id: ID da conta creditada.
        source_account_id: ID da conta debitada (``None`` para depósitos).
        status: Estado da transação (``PENDING``, ``COMPLETED`` ou ``FAILED``).
        description: Descrição opcional da movimentação.
        id: Identificador persistido da transação (``None`` antes da gravação).
        created_at: Data e hora de criação em UTC.
    """

    type: TransactionType
    amount: Decimal
    destination_account_id:int
    source_account_id: int | None = None
    status : TransactionStatus = TransactionStatus.PENDING
    description: str | None = None
    id: int | None = None
    created_at: datetime = field(default_factory = utc_now)


@dataclass(frozen=True)
class LedgerEntry:
    """Lançamento contábil imutável (``DEBIT`` ou ``CREDIT``) no ledger.

    Attributes:
        account_id: ID da conta impactada pelo lançamento.
        entry_type: Natureza do lançamento (``DEBIT`` ou ``CREDIT``).
        amount: Valor movimentado em ``Decimal``.
        transaction_id: ID da transação associada (``None`` antes da persistência).
        id: Identificador persistido do lançamento.
        created_at: Data e hora de criação em UTC.
    """

    account_id: int
    entry_type: EntryType
    amount: Decimal
    transaction_id : int | None = None
    id: int | None = None
    created_at : datetime = field(default_factory = utc_now)
