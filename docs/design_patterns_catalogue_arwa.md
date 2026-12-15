# Design Patterns Catalogue — Biller Integration (Student 2: Arwa Atef)

## Pattern Mapping Table

| Design Pattern | Module / Folder Path | Primary Problem Solved |
| :--- | :--- | :--- |
| **Adapter Pattern** | `modules/arwa/billers/adapters/` (`electroco.py`, `aquaco.py`, `topupnet.py`) | Isolates REST/JSON, SOAP/XML, and Async Webhook protocols behind `BillerAdapterPort` (`FR-15`). |
| **Factory Pattern** | `modules/arwa/billers/domain/factory.py` (`BillerAdapterFactory`) | Resolves biller adapters dynamically from configuration keys so new billers require zero core changes (Hard Case #8). |

---

## 1. Adapter Pattern (`BillerAdapterPort`)

### Problem
PayLink integrates with three billers using incompatible protocols, field names, and error formats: ElectroCo (signed JSON with piasters), AquaCo (SOAP-style XML), and TopUpNet (asynchronous REST + webhook). Coupling `PaymentService` directly to these formats would violate `FR-15` and break core payment logic whenever a biller changes its API.

### Code Before (Coupled Conditional Logic)
```python
def send_to_biller(biller_code: str, amount: Decimal, ref: str):
    if biller_code == "ELECTROCO":
        # Raw JSON POST with ElectroCo-specific fields
        ...
    elif biller_code == "AQUACO":
        # Raw XML string formatting and ElementTree parsing inside PaymentService
        ...
```

### AI Refactoring Prompt & Summary of Answer
* **Prompt:** *"Act as a senior Python backend architect. Refactor the biller calls into the Adapter pattern using a `Protocol` port (`BillerAdapterPort`) and immutable `Decimal` DTOs (`BillerPaymentRequest`, `BillerPaymentResult`) so core payment logic never sees XML, biller field names, or raw error codes."*
* **AI Answer Summary:** Generated `BillerAdapterPort` with `inquire`, `pay`, and `query_status`, plus concrete classes `ElectroCoAdapter`, `AquaCoAdapter`, and `TopUpNetAdapter`.

### Critique of AI Answer (What Was Fixed)
1. **Missing Pre-Call Overpayment Guard:** The initial AI draft for `AquaCoAdapter` sent amounts greater than `bill_amount` over HTTP instead of rejecting them locally per decision `A-16`. Added an early guard returning `REFUSED` (`AMOUNT_ABOVE_BILL`).
2. **Float Conversion Risk:** The initial `ElectroCoAdapter` v2 draft multiplied `float(amount) * 100`. Replaced with exact `Decimal` quantization `(amount_egp * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)` before casting to `int`.

### Final Code Reference
* **Port Interface:** `modules/arwa/billers/domain/ports.py`
* **Concrete Adapters:** `modules/arwa/billers/adapters/electroco.py`, `modules/arwa/billers/adapters/aquaco.py`, `modules/arwa/billers/adapters/topupnet.py`

---

## 2. Factory Pattern (`BillerAdapterFactory`)

### Problem
Instantiating adapters with hard-coded `if/elif` blocks requires modifying orchestration code whenever a new utility company is onboarded, violating `NFR-4` (Modifiability) and Hard Case #8.

### Code Before
```python
def get_adapter(code: str):
    if code == "ELECTROCO":
        return ElectroCoAdapter()
    elif code == "AQUACO":
        return AquaCoAdapter()
    raise ValueError("Unsupported")
```

### AI Refactoring Prompt & Summary of Answer
* **Prompt:** *"Implement a registry-based `BillerAdapterFactory` in Python 3.12 that maps configuration `adapter_key` strings to `BillerAdapterPort` constructors and allows runtime registration of new adapters without modifying existing code."*
* **AI Answer Summary:** Provided a dictionary-backed factory with `register()` and `create()`.

### Critique of AI Answer (What Was Fixed)
* **Case-Sensitivity & Empty Key Bug:** The AI's `register()` and `create()` methods performed raw dictionary lookups without normalizing case or rejecting blank keys, causing `"ELECTROCO"` vs `"electroco"` mismatches. Added `.strip().lower()` normalization and empty-string validation.

### Final Code Reference
* **Factory Implementation:** `modules/arwa/billers/domain/factory.py`