"""Enums de domínio alinhados 1:1 com as constraints CHECK do PostgreSQL."""

from enum import StrEnum


class AccountStatus(StrEnum):
    """Estados permitidos para uma conta financeira."""

    ACTIVE = 'ACTIVE'
    BLOCKED = 'BLOCKED'
    CLOSED = 'CLOSED'


class TransactionType(StrEnum):
    """Tipos de transações suportados pelo motor financeiro."""

    DEPOSIT = 'DEPOSIT'
    TRANSFER = 'TRANSFER'


class TransactionStatus(StrEnum):
    """Estados do ciclo de vida de uma transação."""

    PENDING = 'PENDING'
    COMPLETED = 'COMPLETED'
    FAILED = 'FAILED'


class EntryType(StrEnum):
    """Natureza contábil de um lançamento no ledger imutável."""

    DEBIT = 'DEBIT'
    CREDIT = 'CREDIT'


class IdempotencyStatus(StrEnum):
    """Estados de processamento de uma chave de idempotência."""

    PROCESSING = 'PROCESSING'
    COMPLETED = 'COMPLETED'
    FAILED = 'FAILED'
