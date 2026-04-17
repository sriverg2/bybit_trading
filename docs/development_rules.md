# Development Rules

## General
- Python 3.12
- type hints preferred throughout
- use Pydantic for schemas
- use SQLAlchemy + Alembic for DB
- keep services decoupled and testable

## Style
- prefer readability over abstraction
- avoid giant files
- avoid hidden global state
- keep config externalized
- use structured logging

## Testing
Add or update tests for:
- parsers
- validators
- PnL logic
- budget logic
- decision lifecycle

## Docs
Update docs when changing:
- architecture
- runtime rules
- schemas
- budgets
- risk logic