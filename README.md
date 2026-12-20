# PyLedger

Motor de transações financeiras (depósitos e transferências entre contas) com ledger contábil imutável e controle de idempotência, escrito em Python 3 e PostgreSQL.

O projeto está sendo construído de dentro para fora em etapas incrementais — começando pela integridade do banco relacional e pelas regras puras de domínio antes de acoplar ORM, framework web e infraestrutura.

## Estado atual

- [x] **Fase 1 — Banco de dados (PostgreSQL):** modelagem relacional com 5 tabelas, constraints de integridade, 4 índices e bateria de 11 testes de validação em PL/pgSQL.
- [x] **Fase 2 — Domínio em Python puro:** entidades, enums, exceções padronizadas, regras de depósito/transferência e 16 testes unitários (`unittest`).
- [ ] **Fase 3 — Persistência e concorrência:** integração com PostgreSQL via SQLAlchemy 2.0 + Alembic, controle real de idempotência (`SHA-256`) e locks transacionais (`SELECT FOR UPDATE` ordenado por `id`).
- [ ] **Fase 4 — API REST e autenticação:** endpoints em FastAPI, validação Pydantic v2, autenticação JWT, proteção anti-IDOR e notificação via webhook.
- [ ] **Fase 5 — Infraestrutura e testes de carga:** Docker Compose, rate limiting com Redis, testes de concorrência com `pytest` e CI no GitHub Actions.

## Arquitetura (Implementado vs. Planejado)

```mermaid
flowchart TD
    Client["Cliente HTTP (Fase 4)"] -.-> API["API REST — FastAPI + JWT (Fase 4)"]
    API -.-> Redis["Redis — Rate Limit (Fase 5)"]
    API -.-> Webhook["Webhook em Background (Fase 4)"]
    API -.-> Infra["Persistência / Repositório — SQLAlchemy + Alembic (Fase 3)"]
    Infra -.-> Domain["Domínio Puro — domain/ (Fase 2 ✅)"]
    Infra -.-> PG["PostgreSQL — 5 tabelas + 4 índices (Fase 1 ✅)"]

    classDef done fill:#064e3b,stroke:#10b981,stroke-width:2px,color:#ecfdf5;
    classDef planned fill:#1e293b,stroke:#64748b,stroke-dasharray: 5 5,color:#cbd5e1;
    class Domain,PG done;
    class Client,API,Redis,Webhook,Infra planned;
```

> Caixas em **verde** (`Fase 1` e `Fase 2`) já estão implementadas e testadas neste repositório; caixas pontilhadas representam camadas planejadas no roadmap. `domain/` não importa ORM nem framework web.

## Decisões técnicas

- **Precisão monetária:** valores guardados como `NUMERIC(12, 2)` no PostgreSQL e manipulados com `Decimal` no Python (nunca `float`). Valores não finitos (`NaN`, `Infinity`), `<= 0` ou com mais de duas casas decimais são rejeitados.
- **Ledger imutável e auditoria:** cada operação gera lançamentos (`DEBIT`/`CREDIT`) em `ledger_entries`. Em Python, `LedgerEntry` usa `@dataclass(frozen=True)`. As chaves estrangeiras não utilizam `ON DELETE CASCADE` para impedir a perda de histórico financeiro; encerramento de conta usa status (`CLOSED`).
- **Integridade garantida no banco:** CPF armazenado como `CHAR(11)` com regex (preservando zeros à esquerda), `CHECK (balance >= 0)` em `accounts` e regra composta em `transactions` garantindo que depósitos tenham conta de origem nula e transferências tenham origem e destino distintos.
- **Idempotência:** unicidade composta em `(user_id, key)` na tabela `idempotency_keys`, mantendo `request_hash` sem `UNIQUE` para permitir que um mesmo usuário realize transferências futuras com o mesmo valor usando novas chaves.
- **Domínio desacoplado:** `domain/` não depende de ORM nem de framework web. Todas as validações rodam antes de alterar qualquer saldo em memória.

## Trade-offs e limitações atuais

- **Por que começar pelo banco e domínio puro antes da API?** Em sistemas financeiros, regras como saldo não negativo, partidas dobradas (`DEBIT`/`CREDIT`) e validação monetária não podem depender de uma rota HTTP ou de um framework específico. Construir o núcleo primeiro mantém os testes unitários instantâneos (sem banco nem rede) e reduz acoplamento estrutural.
- **Persistência ainda desacoplada do Python:** o schema SQL (`sql/schema.sql`) e o domínio (`domain/`) já espelham os mesmos enums, tipos e invariantes, mas a ponte transacional entre ambos será entregue na **Fase 3** (SQLAlchemy 2.0 + Alembic).
- **Concorrência multi-processo:** hoje a atomicidade das regras é validada em memória nos testes unitários e via constraints no PostgreSQL; a proteção contra *race conditions* e *deadlocks* sob requisições simultâneas entra na **Fase 3** com `SELECT ... FOR UPDATE` ordenando as contas por `id` crescente.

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

## Exemplo de uso do domínio (Python)

```python
from decimal import Decimal
from domain.entities import Account
from domain.services import deposit, transfer

alice = Account(id=1, user_id=10)
bob = Account(id=2, user_id=20)

tx_dep, dep_entries = deposit(alice, Decimal("250.00"), description="Depósito inicial")
tx_trf, trf_entries = transfer(alice, bob, Decimal("75.50"), description="Pagamento #42")

print(alice.balance, bob.balance)          # 174.50 75.50
print(tx_trf.status, len(trf_entries))     # COMPLETED 2 (1 DEBIT + 1 CREDIT)
```

## Como rodar os testes

### Testes unitários (Python 3.11+, sem dependências externas)

Na raiz do projeto:

```bash
python -m unittest discover -s tests -v
```

Saída esperada:

```text
test_deposit_rejects_inactive_accounts_without_mutating_balance ... ok
test_deposit_rejects_negative_amount ... ok
test_deposit_success ... ok
test_ledger_entry_is_immutable ... ok
...
----------------------------------------------------------------------
Ran 16 tests in 0.001s

OK
```

### Validação do schema no PostgreSQL

Crie um banco vazio e execute o schema seguido da bateria de testes (o script roda dentro de `BEGIN ... ROLLBACK`, sem deixar dados no banco):

```bash
createdb -U postgres pyledger_dev
psql -U postgres -d pyledger_dev -f sql/schema.sql
psql -U postgres -d pyledger_dev -f sql/test_schema.sql
```

*(Também pode ser executado diretamente na Query Tool do pgAdmin 4).*
