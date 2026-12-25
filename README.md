# PyLedger

Motor de transações financeiras (depósitos e transferências entre contas) com ledger contábil imutável e controle de idempotência, escrito em Python 3, SQLAlchemy 2.0 e PostgreSQL.

O projeto está sendo construído de dentro para fora em etapas incrementais — começando pela integridade do banco relacional e pelas regras puras de domínio antes de acoplar persistência transacional, framework web e infraestrutura.

## Estado atual

- [x] **Fase 1 — Banco de dados (PostgreSQL):** modelagem relacional com 5 tabelas, constraints de integridade, 4 índices e bateria de 11 testes de validação em PL/pgSQL.
- [x] **Fase 2 — Domínio em Python puro:** entidades, enums, exceções padronizadas (`DomainError` + erros de negócio/conflito/recurso não encontrado), regras de depósito/transferência e 16 testes unitários (`unittest`).
- [ ] **Fase 3 — Persistência, migrations e concorrência (em andamento):**
  - [x] **3A — Conexão e ORM (SQLAlchemy 2.0 + `psycopg` 3):** configuração *fail-fast* via `.env`, fábrica de `Engine`/`Session` parametrizável para testes e 5 ORM models 1:1 com o PostgreSQL (constraints nomeadas, 4 índices e `lazy="raise"`).
  - [ ] **3B — Repositório transacional (em andamento):**
    - [x] Criação atômica de usuário + conta (`DuplicateUserError` via SQLSTATE `23505`), consultas de conta, depósito com `FOR UPDATE` e transferência com lock ordenado (`ORDER BY accounts.id ASC FOR UPDATE`) integrados ao `domain/`.
    - [ ] Controle real de idempotência (`SHA-256` + savepoint em `idempotency_keys`) e extrato paginado (`created_at DESC`).
  - [ ] **3C / 3D — Migrations e testes de integração:** Alembic conectado ao `Base.metadata` e suíte automatizada em `pytest` contra `pyledger_test`.
- [ ] **Fase 4 — API REST e autenticação:** endpoints em FastAPI, validação Pydantic v2, autenticação JWT, proteção anti-IDOR e notificação via webhook.
- [ ] **Fase 5 — Infraestrutura e testes de carga:** Docker Compose, rate limiting com Redis, testes de concorrência com `pytest` e CI no GitHub Actions.

## Arquitetura (Implementado vs. Planejado)

```mermaid
flowchart TD
    Client["Cliente HTTP (Fase 4)"] -.-> API["API REST — FastAPI + JWT (Fase 4)"]
    API -.-> Redis["Redis — Rate Limit (Fase 5)"]
    API -.-> Webhook["Webhook em Background (Fase 4)"]
    API -.-> Repo["Repositório Transacional & Alembic (Fase 3B–3C)"]
    Repo -.-> Domain["Domínio Puro — domain/ (Fase 2 ✅)"]
    Repo -.-> ORM["Config, Sessão & 5 ORM Models — infra/db/ (Fase 3A ✅)"]
    ORM --> PG["PostgreSQL — 5 tabelas + 4 índices (Fase 1 ✅)"]

    classDef done fill:#064e3b,stroke:#10b981,stroke-width:2px,color:#ecfdf5;
    classDef planned fill:#1e293b,stroke:#64748b,stroke-dasharray: 5 5,color:#cbd5e1;
    class Domain,ORM,PG done;
    class Client,API,Redis,Webhook,Repo planned;
```

> Caixas em **verde** (`Fase 1`, `Fase 2` e `Fase 3A`) já estão implementadas e validadas neste repositório; caixas pontilhadas representam camadas planejadas no roadmap. `domain/` permanece 100% puro e não importa SQLAlchemy nem framework web.

## Decisões técnicas

- **Precisão monetária:** valores guardados como `NUMERIC(12, 2)` no PostgreSQL e manipulados com `Decimal` no Python e nos models (`Mapped[Decimal]`, nunca `float`). Valores não finitos (`NaN`, `Infinity`), `<= 0` ou com mais de duas casas decimais são rejeitados.
- **Ledger imutável e auditoria:** cada operação gera lançamentos (`DEBIT`/`CREDIT`) em `ledger_entries`. Em Python, `LedgerEntry` usa `@dataclass(frozen=True)`. As chaves estrangeiras não utilizam `ON DELETE CASCADE` (nem no SQL nem nos models) para impedir perda de histórico financeiro; encerramento de conta usa status (`CLOSED`).
- **Integridade garantida no banco e espelhada 1:1 no ORM:** PKs usam `BIGINT GENERATED ALWAYS AS IDENTITY` (`Identity(always=True)`), CPF usa `CHAR(11)` com regex (preservando zeros à esquerda), `CHECK (balance >= 0)` em `accounts`, e regra composta `chk_source_account` em `transactions`. Todas as constraints (`CheckConstraint`, `UniqueConstraint`) e os 4 índices (incluindo `(account_id, created_at DESC)`) possuem nomes explícitos nos models para facilitar migrations previsíveis no Alembic.
- **Prevenção estrita de N+1 (`lazy="raise"`):** todos os relacionamentos ORM em `infra/db/models.py` usam `lazy="raise"`. Em vez de permitir *lazy loads* silenciosos ou *over-fetching* fixo durante transações travadas por lock, qualquer tentativa implícita de carregar relações dispara `InvalidRequestError`, exigindo estratégias explícitas por query (`selectinload` / `joinedload`) quando necessário.
- **Configuração segura e sessão preparada para testes:** `infra/db/config.py` valida variáveis obrigatórias em modo *fail-fast* (`ValueError` em `None` ou string só com espaços, sem fallback hardcoded de senha). `infra/db/session.py` configura `pool_pre_ping=True`, `autoflush=False` e `expire_on_commit=False`, aceitando `database_url` / `engine` opcionais para isolar o banco `pyledger_test` nos testes.
- **Idempotência:** unicidade composta em `(user_id, key)` na tabela `idempotency_keys`, mantendo `request_hash` sem `UNIQUE` para permitir que um mesmo usuário realize transferências futuras com o mesmo valor usando novas chaves.
- **Domínio desacoplado:** `domain/` não depende de ORM nem de framework web. Todas as validações rodam antes de alterar qualquer saldo em memória.

## Trade-offs e limitações atuais

- **Por que começar pelo banco, domínio puro e ORM antes da API?** Em sistemas financeiros, regras como saldo não negativo, partidas dobradas (`DEBIT`/`CREDIT`), validação monetária e constraints de schema não podem depender de uma rota HTTP ou framework. Construir o núcleo primeiro mantém os testes unitários instantâneos (sem banco nem rede) e reduz acoplamento estrutural.
- **Camada de repositório ainda em construção:** os 5 ORM models, a conexão via `psycopg` 3 e o DDL já foram validados contra PostgreSQL 18, mas a ponte transacional (`infra/db/repository.py`) ligando `domain/` ao banco será entregue na próxima etapa (**Fase 3B**).
- **Concorrência multi-processo e migrations:** a proteção contra *race conditions* e *deadlocks* sob requisições simultâneas (`SELECT ... FOR UPDATE` ordenando contas por `id` crescente), o versionamento de schema via Alembic e a bateria de integração em `pytest` concluem a **Fase 3**.

## Estrutura do repositório

```text
pyledger/
├── .env.example             # Modelo de variáveis de ambiente (DATABASE_URL e TEST_DATABASE_URL)
├── LICENSE                  # Licença MIT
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
│       └── repository.py    # Operações ACID persistidas (usuário/conta, depósito e transferência com FOR UPDATE)
├── sql/
│   ├── schema.sql           # DDL das 5 tabelas, constraints e 4 índices
│   └── test_schema.sql      # 11 testes em PL/pgSQL com ROLLBACK ao final
└── tests/
    └── test_domain.py       # 16 testes unitários do domínio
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

## Como rodar os testes e validar a camada ORM

### 1. Testes unitários do domínio (Python 3.11+, sem dependências externas)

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
Ran 16 tests in 0.002s

OK
```

### 2. Ambiente local da camada `infra/db/` (SQLAlchemy 2.0 + PostgreSQL)

Crie um ambiente virtual, instale as dependências e configure seu `.env` a partir do `.env.example`:

```bash
python -m venv .venv
pip install sqlalchemy "psycopg[binary]" python-dotenv
cp .env.example .env
```

Valide o mapeamento ORM e o DDL compilado para o dialeto PostgreSQL:

```bash
python -c "from sqlalchemy.orm import configure_mappers; from infra.db.models import Base; configure_mappers(); print(list(Base.metadata.tables.keys()))"
```

### 3. Validação do schema no PostgreSQL

Crie um banco vazio e execute o schema seguido da bateria de testes (o script roda dentro de `BEGIN ... ROLLBACK`, sem deixar dados no banco):

```bash
createdb -U postgres pyledger_dev
psql -U postgres -d pyledger_dev -f sql/schema.sql
psql -U postgres -d pyledger_dev -f sql/test_schema.sql
```

*(Também pode ser executado diretamente na Query Tool do pgAdmin 4).*
