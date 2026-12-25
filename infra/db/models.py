"""Modelos ORM SQLAlchemy 2.0 espelhando 1:1 o schema relacional do PostgreSQL."""

from datetime import datetime
from decimal import Decimal
from typing import List, Optional
from sqlalchemy import BigInteger, CHAR, CheckConstraint, UniqueConstraint, DateTime, ForeignKey, Identity, Numeric, String, Text, func, Index
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Classe base declarativa compartilhada pelos modelos ORM do PyLedger."""

    pass


class UserModel(Base):
    """Modelo ORM da tabela ``users`` (cadastro e credenciais de usuários).

    Mantém unicidade de ``email`` e ``cpf`` (validado por regex de 11 dígitos)
    e relacionamentos com ``lazy="raise"`` para evitar carregamentos implícitos.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    cpf: Mapped[str] = mapped_column(CHAR(11), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    account: Mapped[Optional["AccountModel"]] = relationship(back_populates="user", lazy="raise")
    idempotency_key: Mapped[List["IdempotencyKeyModel"]] = relationship(foreign_keys="IdempotencyKeyModel.user_id", back_populates="user", lazy="raise")
    
    __table_args__ = (
        CheckConstraint("cpf ~ '^[0-9]{11}$'", name="check_cpf"),
    )


class AccountModel(Base):
    """Modelo ORM da tabela ``accounts`` (conta financeira vinculada 1:1 a um usuário).

    Garante saldo não negativo em precisão decimal fixa (``NUMERIC(12, 2)``),
    código de moeda ISO de 3 letras maiúsculas e estados válidos de conta.
    """

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True),  primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), unique=True, nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), server_default='BRL', nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default="ACTIVE", nullable=False)
    balance: Mapped[Decimal] = mapped_column(Numeric(12,2), server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user: Mapped[UserModel] = relationship(back_populates="account", lazy="raise")
    outgoing_transactions: Mapped[List["TransactionModel"]] = relationship(foreign_keys="TransactionModel.source_account_id",back_populates="source_account", lazy="raise")
    incoming_transactions: Mapped[List["TransactionModel"]] = relationship(foreign_keys="TransactionModel.destination_account_id",back_populates="destination_account", lazy="raise")
    ledger_entries: Mapped[List["LedgerEntryModel"]] = relationship(foreign_keys="LedgerEntryModel.account_id", back_populates="ledger_entry_account", lazy="raise")

    __table_args__ = (
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="check_currency_iso"),
        CheckConstraint("status IN ('ACTIVE', 'BLOCKED', 'CLOSED')", name="check_status"),
        CheckConstraint("balance >= 0", name="check_balance"),
    )


class TransactionModel(Base):
    """Modelo ORM da tabela ``transactions`` (depósitos e transferências).

    Enforça via ``chk_source_account`` que depósitos tenham conta de origem nula
    e transferências possuam origem e destino distintos, além de índices nas duas FKs.
    """

    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default="PENDING", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    source_account_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=True)
    destination_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    source_account: Mapped[Optional["AccountModel"]] = relationship(foreign_keys=[source_account_id], back_populates="outgoing_transactions", lazy="raise")
    destination_account: Mapped[AccountModel] = relationship(foreign_keys=[destination_account_id], back_populates="incoming_transactions", lazy="raise")
    ledger_entries: Mapped[List["LedgerEntryModel"]] = relationship(foreign_keys="LedgerEntryModel.transaction_id", back_populates="ledger_entry_transaction", lazy="raise")
    idempotency_key: Mapped[List["IdempotencyKeyModel"]] = relationship(foreign_keys="IdempotencyKeyModel.transaction_id",back_populates="transaction", lazy="raise")

    __table_args__ = (
        CheckConstraint("type IN ('DEPOSIT', 'TRANSFER')", name="check_type"),
        CheckConstraint("status IN ('PENDING', 'COMPLETED', 'FAILED')", name="status_check"),
        CheckConstraint("amount > 0", name="amount_check"),
        CheckConstraint("(type = 'DEPOSIT' AND source_account_id IS NULL AND destination_account_id IS NOT NULL) OR (type = 'TRANSFER' AND source_account_id IS NOT NULL AND destination_account_id IS NOT NULL AND source_account_id <> destination_account_id)",
        name="chk_source_account"),
        Index("idx_transactions_source_account", "source_account_id"),
        Index("idx_transactions_destination_account", "destination_account_id"),
        )


class LedgerEntryModel(Base):
    """Modelo ORM da tabela ``ledger_entries`` (lançamentos contábeis imutáveis).

    Registra partidas de ``DEBIT`` e ``CREDIT`` associadas a uma transação e conta,
    com índice composto ``(account_id, created_at DESC)`` otimizado para extratos.
    """

    __tablename__ = "ledger_entries"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    transaction_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("transactions.id"), nullable=False)
    account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id"), nullable=False)
    entry_type: Mapped[str] = mapped_column(String(10), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    ledger_entry_transaction: Mapped[TransactionModel] = relationship(foreign_keys=[transaction_id], back_populates="ledger_entries", lazy="raise")
    ledger_entry_account: Mapped[AccountModel] = relationship(foreign_keys=[account_id], back_populates="ledger_entries", lazy="raise")

    __table_args__ = (
        CheckConstraint("entry_type IN('DEBIT', 'CREDIT')", name="check_entry_type"),
        CheckConstraint("amount > 0", name="check_amount"),
        Index("idx_ledger_entries_account_created_at", "account_id", created_at.desc()),
        Index("idx_ledger_entries_transaction_id", "transaction_id"),
    )


class IdempotencyKeyModel(Base):
    """Modelo ORM da tabela ``idempotency_keys`` (controle de idempotência).

    Aplica unicidade composta em ``(user_id, key)`` sem restringir ``request_hash``
    como único, permitindo operações futuras com mesmo payload em novas chaves.
    """

    __tablename__ = "idempotency_keys"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    key: Mapped[str] = mapped_column(String(255), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    transaction_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("transactions.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), server_default="PROCESSING", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user: Mapped[UserModel] = relationship(foreign_keys=[user_id], back_populates="idempotency_key", lazy="raise")
    transaction: Mapped[Optional["TransactionModel"]] = relationship(foreign_keys=[transaction_id], back_populates="idempotency_key", lazy="raise")

    __table_args__ = (
        CheckConstraint("status IN('PROCESSING', 'COMPLETED', 'FAILED')", name="check_status"),
        UniqueConstraint("user_id", "key", name="idempotency_key"),
    )
