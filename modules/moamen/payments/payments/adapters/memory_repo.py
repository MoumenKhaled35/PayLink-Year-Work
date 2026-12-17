"""Thread-safe in-memory repository adapter for local API execution and tests."""

from modules.moamen.payments.payments.adapters.fakes import InMemoryRepo


class MemoryPaymentRepository(InMemoryRepo):
    """Implements PaymentRepositoryPort without coupling the domain to a database."""
