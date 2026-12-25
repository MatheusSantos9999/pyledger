"""Hierarquia de exceções padronizadas da camada de domínio do PyLedger."""


class DomainError(Exception):
    """Exceção base para violações de regras de negócio no domínio.

    Attributes:
        code: Código simbólico padronizado para mapeamento em camadas superiores (ex.: HTTP).
        message: Mensagem descritiva do erro de negócio.
    """

    code = 'DOMAIN_ERROR'
    
    def __init__(self, message: str, code: str | None = None) -> None:
        """Inicializa a exceção de domínio com mensagem e código opcional.

        Args:
            message: Mensagem explicativa do erro.
            code: Código de erro personalizado para sobrescrever o padrão da classe.
        """
        self.message = message

        if code is not None:
            self.code = code

        super().__init__(message)


class InvalidAmountError(DomainError):
    """Levantada quando um valor monetário não é ``Decimal``, é ``<= 0``, não finito ou tem >2 casas."""

    code = 'INVALID_AMOUNT'


class InactiveAccountError(DomainError):
    """Levantada quando uma operação envolve uma conta bloqueada ou encerrada."""

    code = 'INACTIVE_ACCOUNT'


class SameAccountTransferError(DomainError):
    """Levantada ao tentar transferir valores de uma conta para ela mesma."""

    code = 'SAME_ACCOUNT_TRANSFER'
  

class CurrencyMismatchError(DomainError):
    """Levantada ao tentar transferir entre contas com moedas diferentes."""

    code = 'CURRENCY_MISMATCH'


class InsufficientBalanceError(DomainError):
    """Levantada quando a conta de origem não possui saldo suficiente para a transferência."""

    code = 'INSUFFICIENT_BALANCE'
  

class IdempotencyConflictError(DomainError):
    """Levantada quando uma chave de idempotência é reutilizada em conflito ou ainda em processamento."""

    code = 'IDEMPOTENCY_CONFLICT'


class UserNotFoundError(DomainError):
    """Levantada quando o usuário solicitado não é encontrado."""

    code = "USER_NOT_FOUND"


class AccountNotFoundError(DomainError):
    """Levantada quando a conta financeira solicitada não é encontrada."""

    code = "ACCOUNT_NOT_FOUND"


class DuplicateUserError(DomainError):
    """Levantada quando um cadastro viola unicidade de e-mail ou CPF."""

    code = "DUPLICATE_USER"
