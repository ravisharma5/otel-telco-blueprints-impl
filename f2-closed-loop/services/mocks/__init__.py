"""Stateful mocks of the systems of record the closed loop reads and writes.

Each module exposes `app`, `create_app()`, and `main()`, so
`python -m mocks.<name>` serves it on its default port. The shared admin
contract, token kinds, clock, write log, and faults live in mocks.common.
"""
