"""Cálculos y formato de importes monetarios (ADR-005 D5-01, C-10).

El servidor calcula y redondea con Decimal. Los importes se transportan como
cadena decimal con dos decimales y moneda explícita.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MONEDA_POR_DEFECTO = "ARS"
_DOS_DECIMALES = Decimal("0.01")


def redondear_importe(valor: Decimal) -> Decimal:
    return valor.quantize(_DOS_DECIMALES, rounding=ROUND_HALF_UP)


def parsear_importe(cadena: str) -> Decimal:
    try:
        valor = Decimal(cadena)
    except InvalidOperation as error:
        raise ValueError(f"Importe inválido: {cadena!r}") from error
    if not valor.is_finite():
        raise ValueError("El importe debe ser un número finito.")
    return redondear_importe(valor)


def formatear_importe(valor: Decimal) -> str:
    return f"{redondear_importe(valor):.2f}"


@dataclass(frozen=True)
class Dinero:
    importe: Decimal
    moneda: str = MONEDA_POR_DEFECTO

    def __post_init__(self) -> None:
        object.__setattr__(self, "importe", redondear_importe(self.importe))
        if not self.moneda or len(self.moneda) != 3 or not self.moneda.isupper():
            raise ValueError("La moneda debe ser un código ISO 4217 en mayúsculas (p. ej. ARS).")

    @classmethod
    def desde_str(cls, importe: str, moneda: str = MONEDA_POR_DEFECTO) -> "Dinero":
        return cls(parsear_importe(importe), moneda)

    def como_dict(self) -> dict[str, str]:
        return {"importe": formatear_importe(self.importe), "moneda": self.moneda}

    def multiplicar(self, factor: int | Decimal) -> "Dinero":
        return Dinero(self.importe * Decimal(factor), self.moneda)
