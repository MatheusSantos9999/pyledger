# PyLedger

Motor de transações financeiras (depósitos e transferências entre contas) com ledger imutável e controle de idempotência, escrito em Python e PostgreSQL.

O projeto está sendo construído em etapas incrementais, começando pela integridade do banco de dados e pelas regras puras de domínio antes de acoplar ORM, framework web e infraestrutura.

## Estado atual

- [x] **Fase 1 — Banco de dados (PostgreSQL):** modelagem relacional com 5 tabelas, constraints de integridade, índices e bateria de 11 testes de validação em PL/pgSQL.
- [x] **Fase 2 — Domínio em Python puro:** entidades, enums, exceções padronizadas, regras de depósito/transferência e 16 testes unitários (`unittest`).
- [ ] **Fase 3 — Persistência e concorrência:** integração com PostgreSQL via SQLAlchemy 2.0 + Alembic, controle real de idempotência e locks transacionais (`SELECT FOR UPDATE`).
- [ ] **Fase 4 — API REST e autenticação:** endpoints em FastAPI, autenticação JWT e notificação via webhook.
- [ ] **Fase 5 — Infraestrutura e testes de carga:** Docker Compose, rate limiting com Redis, testes com `pytest` e CI no GitHub Actions.

## Decisões técnicas

- **Precisão monetária:** valores guardados como `NUMERIC(12, 2)` no PostgreSQL e manipulados com `Decimal` no Python (nunca `float`). Valores não finitos (`NaN`, `Infinity`), `<= 0` ou com mais de duas casas decimais são rejeitados.
- **Ledger imutável e auditoria:** cada operação gera lançamentos (`DEBIT`/`CREDIT`) em `ledger_entries`. Em Python, `LedgerEntry` usa `@dataclass(frozen=True)`. As chaves estrangeiras não utilizam `ON DELETE CASCADE` para impedir a perda de histórico financeiro; encerramento de conta usa status (`CLOSED`).
- **Integridade garantida no banco:** CPF armazenado como `CHAR(11)` com regex (preservando zeros à esquerda), `CHECK (balance >= 0)` em `accounts` e regra composta em `transactions` garantindo que depósitos tenham conta de origem nula e transferências tenham origem e destino distintos.
- **Idempotência:** unicidade composta em `(user_id, key)` na tabela `idempotency_keys`, mantendo `request_hash` sem `UNIQUE` para permitir que um mesmo usuário realize transferências futuras com o mesmo valor usando novas chaves.
- **Domínio desacoplado:** `domain/` não depende de ORM nem de framework web. Todas as validações rodam antes de alterar qualquer saldo em memória.

## Estrutura do repositório

```text
pyledger/
├── domain/
│   ├── entities.py      # Account, Transaction e LedgerEntry (frozen)
│   ├── enums.py         # Enums alinhados aos CHECKs do PostgreSQL
│   ├── exceptions.py    # DomainError com código padronizado e exceções de negócio
│   └── services.py      # validate_amount, deposit e transfer
├── sql/
│   ├── schema.sql       # DDL das 5 tabelas, constraints e 4 índices
│   └── test_schema.sql  # 11 testes em PL/pgSQL com ROLLBACK ao final
└── tests/
    └── test_domain.py   # 16 testes unitários do domínio
```

## Como rodar os testes

### Testes unitários (Python 3.11+, sem dependências externas)

Na raiz do projeto:

```bash
python -m unittest discover -s tests -v
```

### Validação do schema no PostgreSQL

Crie um banco vazio e execute o schema seguido da bateria de testes (o script roda dentro de `BEGIN ... ROLLBACK`, sem deixar dados no banco):

```bash
createdb -U postgres pyledger_dev
psql -U postgres -d pyledger_dev -f sql/schema.sql
psql -U postgres -d pyledger_dev -f sql/test_schema.sql
```

*(Também pode ser executado diretamente na Query Tool do pgAdmin 4).*
