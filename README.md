# PyLedger

Motor de transações financeiras (depósitos e transferências entre contas) com ledger contábil imutável, locks transacionais anti-deadlock e controle real de idempotência (`SHA-256`), escrito em Python 3, SQLAlchemy 2.0 e PostgreSQL.

O projeto está sendo construído de dentro para fora em etapas incrementais — começando pela integridade do banco relacional, regras puras de domínio e camada transacional antes de acoplar framework web e infraestrutura.

## Estado atual

- [x] **Fase 1 — Banco de dados (PostgreSQL):** modelagem relacional com 5 tabelas, constraints de integridade, 4 índices e bateria de 11 testes de validação em PL/pgSQL.
- [x] **Fase 2 — Domínio em Python puro:** entidades, enums, exceções padronizadas (`DomainError` + erros de negócio/conflito/recurso não encontrado), regras de depósito/transferência e 16 testes unitários (`unittest`).
- [ ] **Fase 3 — Persistência, migrations e concorrência (em andamento):**
  - [x] **3A — Conexão e ORM (SQLAlchemy 2.0 + `psycopg` 3):** configuração *fail-fast* via `.env`, fábrica de `Engine`/`Session` parametrizável para testes e 5 ORM models 1:1 com o PostgreSQL (constraints nomeadas, 4 índices e `lazy="raise"`).
  - [x] **3B — Repositório transacional completo (`infra/db/repository.py`):** criação atômica de usuário + conta (`DuplicateUserError` via SQLSTATE `23505`), consultas de conta, depósito com `FOR UPDATE`, transferência com lock ordenado (`ORDER BY accounts.id ASC FOR UPDATE`), idempotência real via `SHA-256` canônico + `SAVEPOINT` (`session.begin_nested()`), extrato paginado (`created_at DESC, id DESC`) e **14 testes de integração reais contra PostgreSQL** (`tests/test_repository.py`).
  - [x] **3C — Migrations com Alembic:** ambiente configurado (`alembic.ini` sem credenciais com `file_template` cronológico, `alembic/env.py` conectado a `get_database_url()`, `Base.metadata` e `compare_server_default=True`), migration inicial revisada 1:1 com o schema (`16912ee76812_create_initial_tables.py`), ciclo `upgrade head` → `downgrade base` → `upgrade head` validado, `alembic check` com **zero drift** e **11/11 testes PL/pgSQL** passando sobre o banco migrado pelo Alembic.
  - [ ] **3D — Evolução da suíte de testes:** migração e expansão dos testes de integração com fixtures em `pytest`.
- [ ] **Fase 4 — API REST e autenticação:** endpoints em FastAPI, validação Pydantic v2, autenticação JWT, proteção anti-IDOR e notificação via webhook.
- [ ] **Fase 5 — Infraestrutura e testes de carga:** Docker Compose, rate limiting com Redis, testes de concorrência com `pytest` e CI no GitHub Actions.

## Arquitetura (Implementado vs. Planejado)

```mermaid
flowchart TD
    Client["Cliente HTTP (Fase 4)"] -.-> API["API REST — FastAPI + JWT (Fase 4)"]
    API -.-> Redis["Redis — Rate Limit (Fase 5)"]
    API -.-> Webhook["Webhook em Background (Fase 4)"]
    API -.-> Repo["Repositório Transacional — FOR UPDATE & SHA-256 (Fase 3B ✅)"]
    Repo --> Domain["Domínio Puro — domain/ (Fase 2 ✅)"]
    Repo --> ORM["Config, Sessão & 5 ORM Models — infra/db/ (Fase 3A ✅)"]
    Migrations["Migrations — Alembic (Fase 3C ✅)"] --> ORM
    ORM --> PG["PostgreSQL — 5 tabelas + 4 índices (Fase 1 ✅)"]

    classDef done fill:#064e3b,stroke:#10b981,stroke-width:2px,color:#ecfdf5;
    classDef planned fill:#1e293b,stroke:#64748b,stroke-dasharray: 5 5,color:#cbd5e1;
    class Domain,ORM,Repo,Migrations,PG done;
    class Client,API,Redis,Webhook planned;
```

> Caixas em **verde** (`Fase 1`, `Fase 2`, `Fase 3A`, `Fase 3B` e `Fase 3C`) já estão implementadas e validadas contra PostgreSQL 18; caixas pontilhadas representam camadas planejadas no roadmap. `domain/` permanece 100% puro e não importa SQLAlchemy nem framework web.

## Decisões técnicas

- **Precisão monetária:** valores guardados como `NUMERIC(12, 2)` no PostgreSQL e manipulados com `Decimal` no Python e nos models (`Mapped[Decimal]`, nunca `float`). Valores não finitos (`NaN`, `Infinity`), `<= 0` ou com mais de duas casas decimais são rejeitados antes de tocar no banco.
- **Ledger imutável e auditoria:** cada operação gera lançamentos (`DEBIT`/`CREDIT`) em `ledger_entries`. Em Python, `LedgerEntry` usa `@dataclass(frozen=True)`. As chaves estrangeiras não utilizam `ON DELETE CASCADE` (nem no SQL nem nos models) para impedir perda de histórico financeiro; encerramento de conta usa status (`CLOSED`).
- **Lock transacional anti-deadlock (`ORDER BY accounts.id ASC FOR UPDATE`):** em transferências (`execute_transfer`), as contas de origem e destino são buscadas e travadas em uma única consulta ordenada por `id` crescente. Se duas transferências opostas (`A → B` e `B → A`) chegarem simultaneamente, ambas adquirem locks na mesma ordem determinística, eliminando *deadlocks* e *race conditions* de saldo.
- **Idempotência real com JSON canônico (`SHA-256`) e `SAVEPOINT`:** ao receber `(user_id, idempotency_key)`, o repositório normaliza o valor monetário (`validate_amount`), gera o hash `SHA-256` em JSON canônico ordenado (`sort_keys=True`) e reserva a chave em `idempotency_keys` (`status='PROCESSING'`) dentro de `session.begin_nested()`. Em caso de colisão em `(user_id, key)` (SQLSTATE `23505`), apenas o savepoint sofre rollback: payloads divergentes ou chaves em `PROCESSING`/`FAILED` levantam `IdempotencyConflictError`, enquanto chaves `COMPLETED` com mesmo hash retornam a `TransactionModel` original sem alterar saldos. Como `request_hash` não tem `UNIQUE`, o mesmo usuário pode repetir o mesmo valor em novas chaves.
- **Integridade garantida no banco e espelhada 1:1 no ORM:** PKs usam `BIGINT GENERATED ALWAYS AS IDENTITY` (`Identity(always=True)`), CPF usa `CHAR(11)` com regex (preservando zeros à esquerda), `CHECK (balance >= 0)` em `accounts`, e regra composta `chk_source_account` em `transactions`. Todas as constraints (`CheckConstraint`, `UniqueConstraint`) e os 4 índices (incluindo `(account_id, created_at DESC)`) possuem nomes explícitos nos models para migrations previsíveis no Alembic.
- **Prevenção estrita de N+1 (`lazy="raise"`):** todos os relacionamentos ORM em `infra/db/models.py` usam `lazy="raise"`. Em vez de permitir *lazy loads* silenciosos ou *over-fetching* fixo durante transações travadas por lock, qualquer tentativa implícita de carregar relações dispara `InvalidRequestError`, exigindo estratégias explícitas por query (`selectinload` / `joinedload`) quando necessário.
- **Configuração segura e sessão preparada para testes:** `infra/db/config.py` valida variáveis obrigatórias em modo *fail-fast* (`ValueError` em `None` ou string só com espaços, sem fallback hardcoded de senha). `infra/db/session.py` configura `pool_pre_ping=True`, `autoflush=False` e `expire_on_commit=False`, aceitando `database_url` / `engine` opcionais para isolar o banco `pyledger_test` nos testes.
- **Migrations versionadas e verificadas com Alembic (`zero drift`):** o `alembic.ini` não armazena credenciais (a URL é injetada dinamicamente via `get_database_url()` no `alembic/env.py` com escape de `%`), usa `file_template` cronológico e `compare_server_default=True`. A migration inicial (`16912ee76812`) foi revisada 1:1 contra `sql/schema.sql` — preservando `Identity(always=True)`, `CheckConstraint`s, `UniqueConstraint` e o índice composto `(account_id, created_at DESC)` — e validada tanto em `upgrade`/`downgrade`/`alembic check` quanto nos 11 testes PL/pgSQL.
- **Domínio desacoplado:** `domain/` não depende de ORM nem de framework web. O repositório converte `AccountModel → Account`, executa as regras puras de `domain/services.py` e persiste transação + lançamentos + conclusão da chave de idempotência em uma única transação ACID (com `rollback()` completo em qualquer falha).

## Trade-offs e limitações atuais

- **Por que construir banco, domínio puro e repositório transacional antes da API?** Em sistemas financeiros, invariantes como saldo não negativo, partidas dobradas (`DEBIT`/`CREDIT`), locks anti-deadlock e idempotência não podem depender de uma rota HTTP ou framework. Construir o núcleo primeiro mantém os testes unitários instantâneos (sem banco nem rede) e reduz acoplamento estrutural.
- **Evolução da suíte para `pytest` (Fase 3D):** os 30 testes Python atuais (`16` unitários + `14` de integração real contra PostgreSQL) rodam em `unittest` sem dependências extras; a migração para fixtures e parametrização em **`pytest`** fecha a **Fase 3** antes da camada HTTP em FastAPI.
- **Concorrência sob carga multi-thread/multi-processo:** o lock ordenado (`ORDER BY accounts.id ASC FOR UPDATE`) já está implementado no repositório; o teste de estresse concorrente com múltiplas threads simultâneas entra na **Fase 5** junto com Docker Compose, Redis e CI no GitHub Actions.

## Estrutura do repositório

```text
pyledger/
├── .env.example             # Modelo de variáveis de ambiente (DATABASE_URL e TEST_DATABASE_URL)
├── LICENSE                  # Licença MIT
├── alembic.ini              # Configuração do Alembic (sem credenciais hardcoded)
├── requirements.txt         # Dependências Python fixadas (SQLAlchemy, Alembic, psycopg[binary], python-dotenv)
├── alembic/
│   ├── env.py               # Ponte dinâmica com get_database_url(), Base.metadata e compare_server_default=True
│   ├── script.py.mako       # Template de geração de scripts de migration
│   └── versions/
│       └── 2026_12_29_1838-16912ee76812_create_initial_tables.py  # Migration inicial 1:1 com PostgreSQL
├── domain/
│   ├── entities.py          # Account, Transaction e LedgerEntry (frozen)
│   ├── enums.py             # Enums alinhados aos CHECKs do PostgreSQL
│   ├── exceptions.py        # DomainError com código padronizado e exceções de negócio
│   └── services.py          # validate_amount, deposit e transfer
├── infra/
│   └── db/
│       ├── config.py        # Leitura fail-fast de DATABASE_URL e TEST_DATABASE_URL (.env)
│       ├── session.py       # Engine (psycopg 3, pool_pre_ping) e sessionmaker parametrizável
│       ├── models.py        # 5 ORM models SQLAlchemy 2.0 (1:1 com PostgreSQL, 4 índices, lazy="raise")
│       └── repository.py    # Repositório ACID (usuário/conta, depósito, transferência FOR UPDATE, idempotência SHA-256 e extrato)
├── sql/
│   ├── schema.sql           # DDL das 5 tabelas, constraints e 4 índices
│   └── test_schema.sql      # 11 testes em PL/pgSQL com ROLLBACK ao final
└── tests/
    ├── test_domain.py       # 16 testes unitários do domínio (sem dependências externas)
    └── test_repository.py   # 14 testes de integração reais contra PostgreSQL (ACID, FOR UPDATE, SHA-256, extrato)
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

### 1. Testes unitários do domínio (Python 3.11+, sem banco e sem dependências externas)

Na raiz do projeto:

```bash
python -m unittest tests/test_domain.py -v
```

### 2. Suíte completa (16 unitários + 14 integração contra PostgreSQL real = 30 testes)

Crie um ambiente virtual, instale as dependências via `requirements.txt`, configure seu `.env` a partir do `.env.example` e crie o banco vazio `pyledger_test` no PostgreSQL *(a suíte valida que o nome do banco contém `"test"` antes de criar/truncar tabelas)*:

```bash
python -m venv .venv
pip install -r requirements.txt
cp .env.example .env
createdb -U postgres pyledger_test
python -m unittest discover -s tests -v
```

Saída esperada:

```text
test_deposit_rejects_inactive_accounts_without_mutating_balance ... ok
...
test_execute_transfer_persists_both_directions_with_ordered_for_update_lock ... ok
test_transfer_idempotency_replay_conflict_new_key_and_rollback_on_failure ... ok
----------------------------------------------------------------------
Ran 30 tests in 1.781s

OK
```

### 3. Migrations com Alembic e validação do schema no PostgreSQL

Crie o banco vazio `pyledger_dev`, aplique o schema via **Alembic**, verifique se não há drift (`alembic check`) e opcionalmente rode a bateria de 11 testes em PL/pgSQL (executa dentro de `BEGIN ... ROLLBACK`, sem deixar dados no banco):

```bash
createdb -U postgres pyledger_dev
alembic upgrade head
alembic check
psql -U postgres -d pyledger_dev -f sql/test_schema.sql
```

*(O script `sql/schema.sql` permanece como referência DDL original da Fase 1; a partir da Fase 3C, o versionamento oficial do banco é feito pelo Alembic.)*
