"""Testes de integração da camada de persistência (infra/db) contra PostgreSQL real."""

import os
import unittest
from decimal import Decimal

from dotenv import load_dotenv
from sqlalchemy import event, select, text
from sqlalchemy.exc import DataError, InvalidRequestError

from domain.enums import AccountStatus, EntryType, IdempotencyStatus, TransactionStatus, TransactionType
from domain.exceptions import (
    AccountNotFoundError,
    CurrencyMismatchError,
    DuplicateUserError,
    IdempotencyConflictError,
    InactiveAccountError,
    InsufficientBalanceError,
    InvalidAmountError,
    SameAccountTransferError,
)
from infra.db.config import get_test_database_url
from infra.db.models import (
    AccountModel,
    Base,
    IdempotencyKeyModel,
    LedgerEntryModel,
    TransactionModel,
    UserModel,
)
from infra.db.repository import (
    _compute_request_hash,
    _to_domain_account,
    create_user_with_account,
    execute_deposit,
    execute_transfer,
    get_account_by_id,
    get_account_by_user_id,
    get_account_statement,
)
from infra.db.session import get_engine, get_session_factory


class TestRepositoryIntegration(unittest.TestCase):
    """Valida ORM models, transações ACID, locks FOR UPDATE, idempotência e extrato no PostgreSQL."""

    @classmethod
    def setUpClass(cls) -> None:
        load_dotenv()
        raw_url = os.getenv("TEST_DATABASE_URL")
        if raw_url is None or raw_url.strip() == "":
            raise unittest.SkipTest("TEST_DATABASE_URL não configurada; pulando testes de integração.")

        test_url = get_test_database_url()
        cls.engine = get_engine(test_url)

        db_name = (cls.engine.url.database or "").lower()
        if "test" not in db_name:
            cls.engine.dispose()
            raise RuntimeError(
                f"Segurança: TEST_DATABASE_URL aponta para '{cls.engine.url.database}', "
                "que não contém 'test' no nome. Abortando para proteger o banco."
            )

        Base.metadata.drop_all(cls.engine)
        Base.metadata.create_all(cls.engine)
        cls.SessionLocal = get_session_factory(cls.engine)

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "engine"):
            Base.metadata.drop_all(cls.engine)
            cls.engine.dispose()

    def setUp(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE idempotency_keys, ledger_entries, transactions, accounts, users "
                    "RESTART IDENTITY CASCADE"
                )
            )
        self.session = self.SessionLocal()

    def tearDown(self) -> None:
        self.session.close()

    def test_create_user_with_account_persists_zero_balance_and_converts_to_domain(self) -> None:
        user, account = create_user_with_account(
            self.session,
            full_name="Alice Silva",
            email="alice@pyledger.test",
            cpf="11111111111",
            password_hash="pbkdf2:hash1",
        )

        with self.SessionLocal() as verify_session:
            db_user = verify_session.get(UserModel, user.id)
            db_account = verify_session.get(AccountModel, account.id)
            self.assertIsNotNone(db_user)
            self.assertIsNotNone(db_account)
            assert db_user is not None and db_account is not None

            self.assertEqual(db_user.cpf, "11111111111")
            self.assertEqual(db_account.user_id, db_user.id)
            self.assertEqual(db_account.currency, "BRL")
            self.assertEqual(db_account.status, AccountStatus.ACTIVE.value)
            self.assertEqual(db_account.balance, Decimal("0.00"))

            domain_account = _to_domain_account(db_account)
            self.assertEqual(domain_account.id, db_account.id)
            self.assertEqual(domain_account.user_id, db_user.id)
            self.assertEqual(domain_account.status, AccountStatus.ACTIVE)
            self.assertEqual(domain_account.balance, Decimal("0.00"))

    def test_create_user_with_account_rejects_duplicate_email_and_cpf(self) -> None:
        create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash1"
        )

        with self.assertRaises(DuplicateUserError):
            create_user_with_account(
                self.session, "Alice Clone", "alice@pyledger.test", "22222222222", "hash2"
            )

        with self.assertRaises(DuplicateUserError):
            create_user_with_account(
                self.session, "CPF Clone", "outra@pyledger.test", "11111111111", "hash3"
            )

        with self.SessionLocal() as verify_session:
            users_count = len(verify_session.scalars(select(UserModel)).all())
            accounts_count = len(verify_session.scalars(select(AccountModel)).all())
            self.assertEqual(users_count, 1)
            self.assertEqual(accounts_count, 1)

    def test_create_user_with_account_rolls_back_atomically_on_invalid_account_data(self) -> None:
        with self.assertRaises(ValueError):
            create_user_with_account(
                self.session, "Check Fail", "check@pyledger.test", "33333333333", "hash", currency="123"
            )

        with self.assertRaises(DataError):
            create_user_with_account(
                self.session, "Data Fail", "data@pyledger.test", "44444444444", "hash", currency="INVALID"
            )

        with self.SessionLocal() as verify_session:
            self.assertEqual(len(verify_session.scalars(select(UserModel)).all()), 0)
            self.assertEqual(len(verify_session.scalars(select(AccountModel)).all()), 0)

    def test_get_account_by_id_and_by_user_id(self) -> None:
        user, account = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash"
        )

        found_by_id = get_account_by_id(self.session, account.id)
        found_by_user = get_account_by_user_id(self.session, user.id)
        self.assertIsNotNone(found_by_id)
        self.assertIsNotNone(found_by_user)
        assert found_by_id is not None and found_by_user is not None
        self.assertEqual(found_by_id.id, account.id)
        self.assertEqual(found_by_user.id, account.id)

        self.assertIsNone(get_account_by_id(self.session, 999999))
        self.assertIsNone(get_account_by_user_id(self.session, 999999))

    def test_orm_relationships_enforce_lazy_raise(self) -> None:
        user, account = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash"
        )

        with self.SessionLocal() as verify_session:
            loaded_user = verify_session.get(UserModel, user.id)
            loaded_account = verify_session.get(AccountModel, account.id)
            assert loaded_user is not None and loaded_account is not None

            with self.assertRaises(InvalidRequestError):
                _ = loaded_user.account

            with self.assertRaises(InvalidRequestError):
                _ = loaded_account.user

    def test_execute_deposit_persists_balance_transaction_and_credit_entry_with_for_update(self) -> None:
        _, alice = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash"
        )

        sql_statements: list[str] = []

        def _capture_sql(conn, cursor, statement, parameters, context, executemany):
            sql_statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", _capture_sql)
        try:
            tx = execute_deposit(self.session, alice.id, Decimal("250.5"), description="Depósito inicial")
        finally:
            event.remove(self.engine, "before_cursor_execute", _capture_sql)

        self.assertTrue(
            any("FROM accounts" in q and "FOR UPDATE" in q for q in sql_statements),
            f"Esperava SELECT ... FROM accounts ... FOR UPDATE. SQLs: {sql_statements}",
        )

        with self.SessionLocal() as verify_session:
            db_acc = verify_session.get(AccountModel, alice.id)
            db_tx = verify_session.get(TransactionModel, tx.id)
            entries = verify_session.scalars(
                select(LedgerEntryModel).where(LedgerEntryModel.transaction_id == tx.id)
            ).all()

            assert db_acc is not None and db_tx is not None
            self.assertEqual(db_acc.balance, Decimal("250.50"))
            self.assertEqual(db_tx.type, TransactionType.DEPOSIT.value)
            self.assertEqual(db_tx.status, TransactionStatus.COMPLETED.value)
            self.assertEqual(db_tx.amount, Decimal("250.50"))
            self.assertIsNone(db_tx.source_account_id)
            self.assertEqual(db_tx.destination_account_id, alice.id)
            self.assertEqual(db_tx.description, "Depósito inicial")

            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0].account_id, alice.id)
            self.assertEqual(entries[0].entry_type, EntryType.CREDIT.value)
            self.assertEqual(entries[0].amount, Decimal("250.50"))

    def test_execute_deposit_rejects_invalid_cases_without_persisting_changes(self) -> None:
        _, alice = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash1"
        )
        _, blocked = create_user_with_account(
            self.session, "Blocked", "blocked@pyledger.test", "22222222222", "hash2"
        )
        blocked.status = AccountStatus.BLOCKED.value
        self.session.commit()

        with self.assertRaises(AccountNotFoundError):
            execute_deposit(self.session, 999999, Decimal("10.00"))

        with self.assertRaises(InvalidAmountError):
            execute_deposit(self.session, alice.id, Decimal("-10.00"))

        with self.assertRaises(InactiveAccountError):
            execute_deposit(self.session, blocked.id, Decimal("10.00"))

        with self.SessionLocal() as verify_session:
            self.assertEqual(verify_session.get(AccountModel, alice.id).balance, Decimal("0.00"))  # type: ignore[union-attr]
            self.assertEqual(verify_session.get(AccountModel, blocked.id).balance, Decimal("0.00"))  # type: ignore[union-attr]
            self.assertEqual(len(verify_session.scalars(select(TransactionModel)).all()), 0)
            self.assertEqual(len(verify_session.scalars(select(LedgerEntryModel)).all()), 0)

    def test_execute_transfer_persists_both_directions_with_ordered_for_update_lock(self) -> None:
        _, alice = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash1"
        )
        _, bob = create_user_with_account(
            self.session, "Bob", "bob@pyledger.test", "22222222222", "hash2"
        )
        execute_deposit(self.session, alice.id, Decimal("250.00"))

        sql_ab: list[str] = []
        sql_ba: list[str] = []

        def _capture(target: list[str]):
            def _listener(conn, cursor, statement, parameters, context, executemany):
                target.append(statement)
            return _listener

        listener_ab = _capture(sql_ab)
        event.listen(self.engine, "before_cursor_execute", listener_ab)
        try:
            tx_ab = execute_transfer(self.session, alice.id, bob.id, Decimal("100.50"), description="Aluguel")
        finally:
            event.remove(self.engine, "before_cursor_execute", listener_ab)

        listener_ba = _capture(sql_ba)
        event.listen(self.engine, "before_cursor_execute", listener_ba)
        try:
            tx_ba = execute_transfer(self.session, bob.id, alice.id, Decimal("20.50"), description="Estorno")
        finally:
            event.remove(self.engine, "before_cursor_execute", listener_ba)

        self.assertTrue(
            any("ORDER BY accounts.id ASC FOR UPDATE" in q for q in sql_ab),
            f"Faltou ORDER BY accounts.id ASC FOR UPDATE em A->B. SQLs: {sql_ab}",
        )
        self.assertTrue(
            any("ORDER BY accounts.id ASC FOR UPDATE" in q for q in sql_ba),
            f"Faltou ORDER BY accounts.id ASC FOR UPDATE em B->A. SQLs: {sql_ba}",
        )

        with self.SessionLocal() as verify_session:
            db_alice = verify_session.get(AccountModel, alice.id)
            db_bob = verify_session.get(AccountModel, bob.id)
            assert db_alice is not None and db_bob is not None
            self.assertEqual(db_alice.balance, Decimal("170.00"))
            self.assertEqual(db_bob.balance, Decimal("80.00"))

            db_tx_ab = verify_session.get(TransactionModel, tx_ab.id)
            db_tx_ba = verify_session.get(TransactionModel, tx_ba.id)
            assert db_tx_ab is not None and db_tx_ba is not None
            self.assertEqual(db_tx_ab.source_account_id, alice.id)
            self.assertEqual(db_tx_ab.destination_account_id, bob.id)
            self.assertEqual(db_tx_ba.source_account_id, bob.id)
            self.assertEqual(db_tx_ba.destination_account_id, alice.id)

            entries_ab = verify_session.scalars(
                select(LedgerEntryModel).where(LedgerEntryModel.transaction_id == tx_ab.id)
            ).all()
            self.assertEqual(len(entries_ab), 2)
            entries_map = {(e.account_id, e.entry_type): e.amount for e in entries_ab}
            self.assertEqual(entries_map[(alice.id, EntryType.DEBIT.value)], Decimal("100.50"))
            self.assertEqual(entries_map[(bob.id, EntryType.CREDIT.value)], Decimal("100.50"))

    def test_execute_transfer_rolls_back_atomically_on_all_business_and_lookup_errors(self) -> None:
        _, alice = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash1", currency="BRL"
        )
        _, bob = create_user_with_account(
            self.session, "Bob", "bob@pyledger.test", "22222222222", "hash2", currency="BRL"
        )
        _, usd = create_user_with_account(
            self.session, "Carl", "carl@pyledger.test", "33333333333", "hash3", currency="USD"
        )
        _, blocked = create_user_with_account(
            self.session, "Blocked", "blocked@pyledger.test", "44444444444", "hash4", currency="BRL"
        )
        blocked.status = AccountStatus.BLOCKED.value
        self.session.commit()

        execute_deposit(self.session, alice.id, Decimal("100.00"))

        cases = [
            (lambda: execute_transfer(self.session, alice.id, bob.id, Decimal("500.00")), InsufficientBalanceError),
            (lambda: execute_transfer(self.session, alice.id, alice.id, Decimal("10.00")), SameAccountTransferError),
            (lambda: execute_transfer(self.session, alice.id, usd.id, Decimal("10.00")), CurrencyMismatchError),
            (lambda: execute_transfer(self.session, alice.id, blocked.id, Decimal("10.00")), InactiveAccountError),
            (lambda: execute_transfer(self.session, blocked.id, bob.id, Decimal("10.00")), InactiveAccountError),
            (lambda: execute_transfer(self.session, alice.id, 999999, Decimal("10.00")), AccountNotFoundError),
            (lambda: execute_transfer(self.session, 999999, bob.id, Decimal("10.00")), AccountNotFoundError),
            (lambda: execute_transfer(self.session, alice.id, bob.id, Decimal("0.00")), InvalidAmountError),
        ]

        for operation, expected_exc in cases:
            with self.assertRaises(expected_exc):
                operation()

        with self.SessionLocal() as verify_session:
            self.assertEqual(verify_session.get(AccountModel, alice.id).balance, Decimal("100.00"))  # type: ignore[union-attr]
            self.assertEqual(verify_session.get(AccountModel, bob.id).balance, Decimal("0.00"))  # type: ignore[union-attr]
            self.assertEqual(len(verify_session.scalars(select(TransactionModel)).all()), 1)
            self.assertEqual(len(verify_session.scalars(select(LedgerEntryModel)).all()), 1)

    def test_deposit_idempotency_replay_conflict_and_missing_user_id(self) -> None:
        user, alice = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash1"
        )

        with self.assertRaises(ValueError):
            execute_deposit(self.session, alice.id, Decimal("50.00"), idempotency_key="dep-no-user")

        tx1 = execute_deposit(
            self.session, alice.id, Decimal("200.00"), "Depósito", user_id=user.id, idempotency_key="dep-1"
        )
        tx1_replay = execute_deposit(
            self.session, alice.id, Decimal("200"), "Depósito", user_id=user.id, idempotency_key="dep-1"
        )
        self.assertEqual(tx1_replay.id, tx1.id)

        with self.assertRaises(IdempotencyConflictError):
            execute_deposit(
                self.session, alice.id, Decimal("300.00"), "Depósito", user_id=user.id, idempotency_key="dep-1"
            )

        with self.SessionLocal() as verify_session:
            self.assertEqual(verify_session.get(AccountModel, alice.id).balance, Decimal("200.00"))  # type: ignore[union-attr]
            self.assertEqual(len(verify_session.scalars(select(TransactionModel)).all()), 1)
            idem = verify_session.scalar(
                select(IdempotencyKeyModel).where(
                    IdempotencyKeyModel.user_id == user.id,
                    IdempotencyKeyModel.key == "dep-1",
                )
            )
            assert idem is not None
            self.assertEqual(idem.status, IdempotencyStatus.COMPLETED.value)
            self.assertEqual(idem.transaction_id, tx1.id)

    def test_idempotency_key_is_scoped_per_user(self) -> None:
        user_a, alice = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash1"
        )
        user_b, bob = create_user_with_account(
            self.session, "Bob", "bob@pyledger.test", "22222222222", "hash2"
        )

        tx_a = execute_deposit(
            self.session, alice.id, Decimal("100.00"), "Init", user_id=user_a.id, idempotency_key="shared-key"
        )
        tx_b = execute_deposit(
            self.session, bob.id, Decimal("25.00"), "Init", user_id=user_b.id, idempotency_key="shared-key"
        )
        self.assertNotEqual(tx_a.id, tx_b.id)

        with self.SessionLocal() as verify_session:
            self.assertEqual(verify_session.get(AccountModel, alice.id).balance, Decimal("100.00"))  # type: ignore[union-attr]
            self.assertEqual(verify_session.get(AccountModel, bob.id).balance, Decimal("25.00"))  # type: ignore[union-attr]

    def test_transfer_idempotency_replay_conflict_new_key_and_rollback_on_failure(self) -> None:
        user_a, alice = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash1"
        )
        _, bob = create_user_with_account(
            self.session, "Bob", "bob@pyledger.test", "22222222222", "hash2"
        )
        execute_deposit(self.session, alice.id, Decimal("200.00"))

        tr1 = execute_transfer(
            self.session, alice.id, bob.id, Decimal("50.00"), "Pix", user_id=user_a.id, idempotency_key="trf-1"
        )
        tr1_replay = execute_transfer(
            self.session, alice.id, bob.id, Decimal("50"), "Pix", user_id=user_a.id, idempotency_key="trf-1"
        )
        self.assertEqual(tr1_replay.id, tr1.id)

        with self.assertRaises(IdempotencyConflictError):
            execute_transfer(
                self.session, alice.id, bob.id, Decimal("60.00"), "Pix", user_id=user_a.id, idempotency_key="trf-1"
            )

        # Mesmo payload com chave NOVA deve ser aceito (request_hash não tem UNIQUE)
        tr2 = execute_transfer(
            self.session, alice.id, bob.id, Decimal("50.00"), "Pix", user_id=user_a.id, idempotency_key="trf-2"
        )
        self.assertNotEqual(tr2.id, tr1.id)

        # Operação que falha por saldo insuficiente deve dar rollback também na chave de idempotência
        with self.assertRaises(InsufficientBalanceError):
            execute_transfer(
                self.session, alice.id, bob.id, Decimal("999.00"), "Fail", user_id=user_a.id, idempotency_key="trf-fail"
            )

        with self.SessionLocal() as verify_session:
            self.assertEqual(verify_session.get(AccountModel, alice.id).balance, Decimal("100.00"))  # type: ignore[union-attr]
            self.assertEqual(verify_session.get(AccountModel, bob.id).balance, Decimal("100.00"))  # type: ignore[union-attr]
            orphan_key = verify_session.scalar(
                select(IdempotencyKeyModel).where(IdempotencyKeyModel.key == "trf-fail")
            )
            self.assertIsNone(orphan_key)

    def test_idempotency_rejects_keys_in_processing_or_failed_status(self) -> None:
        user_a, alice = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash1"
        )
        _, bob = create_user_with_account(
            self.session, "Bob", "bob@pyledger.test", "22222222222", "hash2"
        )
        execute_deposit(self.session, alice.id, Decimal("100.00"))

        payload_hash = _compute_request_hash(
            {
                "operation": "TRANSFER",
                "source_account_id": alice.id,
                "destination_account_id": bob.id,
                "amount": "25.00",
                "description": "Pix",
            }
        )
        self.session.add_all(
            [
                IdempotencyKeyModel(
                    key="k-processing",
                    user_id=user_a.id,
                    request_hash=payload_hash,
                    status=IdempotencyStatus.PROCESSING.value,
                ),
                IdempotencyKeyModel(
                    key="k-failed",
                    user_id=user_a.id,
                    request_hash=payload_hash,
                    status=IdempotencyStatus.FAILED.value,
                ),
            ]
        )
        self.session.commit()

        for blocked_key in ("k-processing", "k-failed"):
            with self.assertRaises(IdempotencyConflictError):
                execute_transfer(
                    self.session,
                    alice.id,
                    bob.id,
                    Decimal("25.00"),
                    "Pix",
                    user_id=user_a.id,
                    idempotency_key=blocked_key,
                )

        with self.SessionLocal() as verify_session:
            self.assertEqual(verify_session.get(AccountModel, alice.id).balance, Decimal("100.00"))  # type: ignore[union-attr]
            self.assertEqual(verify_session.get(AccountModel, bob.id).balance, Decimal("0.00"))  # type: ignore[union-attr]

    def test_get_account_statement_ordering_pagination_and_validation(self) -> None:
        _, alice = create_user_with_account(
            self.session, "Alice", "alice@pyledger.test", "11111111111", "hash1"
        )
        _, bob = create_user_with_account(
            self.session, "Bob", "bob@pyledger.test", "22222222222", "hash2"
        )

        self.assertEqual(get_account_statement(self.session, alice.id), [])

        execute_deposit(self.session, alice.id, Decimal("200.00"), "Dep")
        execute_transfer(self.session, alice.id, bob.id, Decimal("50.00"), "Trf 1")
        execute_transfer(self.session, alice.id, bob.id, Decimal("30.00"), "Trf 2")

        all_entries = get_account_statement(self.session, alice.id, limit=10, offset=0)
        self.assertEqual(
            [(e.entry_type, e.amount) for e in all_entries],
            [
                (EntryType.DEBIT.value, Decimal("30.00")),
                (EntryType.DEBIT.value, Decimal("50.00")),
                (EntryType.CREDIT.value, Decimal("200.00")),
            ],
        )

        page1 = get_account_statement(self.session, alice.id, limit=2, offset=0)
        page2 = get_account_statement(self.session, alice.id, limit=2, offset=2)
        page3 = get_account_statement(self.session, alice.id, limit=2, offset=10)
        self.assertEqual(len(page1), 2)
        self.assertEqual(page1[0].amount, Decimal("30.00"))
        self.assertEqual(page1[1].amount, Decimal("50.00"))
        self.assertEqual(len(page2), 1)
        self.assertEqual(page2[0].entry_type, EntryType.CREDIT.value)
        self.assertEqual(page2[0].amount, Decimal("200.00"))
        self.assertEqual(page3, [])

        with self.assertRaises(AccountNotFoundError):
            get_account_statement(self.session, 999999)

        with self.assertRaises(ValueError):
            get_account_statement(self.session, alice.id, limit=0)

        with self.assertRaises(ValueError):
            get_account_statement(self.session, alice.id, limit=-1)

        with self.assertRaises(ValueError):
            get_account_statement(self.session, alice.id, offset=-1)


if __name__ == "__main__":
    unittest.main()
