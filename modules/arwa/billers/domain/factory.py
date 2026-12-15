from collections.abc import Callable
from typing import Any

from modules.arwa.billers.adapters.aquaco import AquaCoAdapter
from modules.arwa.billers.adapters.electroco import ElectroCoAdapter
from modules.arwa.billers.adapters.topupnet import TopUpNetAdapter
from modules.arwa.billers.domain.ports import BillerAdapterPort

AdapterBuilder = Callable[..., BillerAdapterPort]


class BillerAdapterFactory:
    """Factory creating biller adapters from configuration keys (Open/Closed)."""

    def __init__(self) -> None:
        self._registry: dict[str, AdapterBuilder] = {
            "electroco": ElectroCoAdapter,
            "aquaco": AquaCoAdapter,
            "topupnet": TopUpNetAdapter,
        }

    def register(self, adapter_key: str, builder: AdapterBuilder) -> None:
        normalized = adapter_key.strip().lower()
        if not normalized:
            raise ValueError("adapter_key cannot be empty")
        self._registry[normalized] = builder

    def create(self, adapter_key: str, **kwargs: Any) -> BillerAdapterPort:
        normalized = adapter_key.strip().lower()
        builder = self._registry.get(normalized)
        if builder is None:
            raise ValueError(f"Unknown biller adapter: {adapter_key}")
        return builder(**kwargs)

    def supported_keys(self) -> list[str]:
        return sorted(self._registry.keys())
