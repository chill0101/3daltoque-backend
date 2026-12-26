"""Cálculo de estimación orientativa inicial según PD-03 (parámetros configurables, C-14)."""

from dataclasses import dataclass
from decimal import Decimal

from altoque.dominio.dinero import redondear_importe

# Marcadores provisionales calibrables con 5 piezas de referencia (PD-03, C-14).
CARGO_BASE_PROVISIONAL_ARS = Decimal("1500.00")
PORCENTAJE_RANGO_DEFAULT = Decimal("20")
COEFICIENTES_MATERIAL_PROVISIONAL: dict[str, Decimal] = {
    "PLA": Decimal("120.00"),
    "PETG": Decimal("160.00"),
    "ABS": Decimal("180.00"),
    "TPU": Decimal("240.00"),
    "RESINA": Decimal("350.00"),
}
VERSION_METODO_ESTIMACION = "pd03-provisional-v1"


@dataclass(frozen=True)
class ResultadoEstimacion:
    estado: str  # disponible | indisponible
    monto_desde: Decimal | None
    monto_hasta: Decimal | None
    moneda: str
    metodo: str
    version_metodo: str
    parametros: dict[str, str]
    advertencias: tuple[str, ...]


def calcular_estimacion(
    *,
    cantidad: int,
    material_codigo: str,
    volumen_mm3: Decimal | None,
    analisis_estado: str | None,
    cargo_base: Decimal = CARGO_BASE_PROVISIONAL_ARS,
    porcentaje_rango: Decimal = PORCENTAJE_RANGO_DEFAULT,
    coeficientes: dict[str, Decimal] | None = None,
) -> ResultadoEstimacion:
    tabla = coeficientes or COEFICIENTES_MATERIAL_PROVISIONAL
    if analisis_estado != "completado" or volumen_mm3 is None or volumen_mm3 <= 0:
        return ResultadoEstimacion(
            estado="indisponible",
            monto_desde=None,
            monto_hasta=None,
            moneda="ARS",
            metodo="volumen_por_material",
            version_metodo=VERSION_METODO_ESTIMACION,
            parametros={"motivo": "volumen_no_utilizable"},
            advertencias=("estimacion_indisponible", "provisional_pd03"),
        )
    coef = tabla.get(material_codigo.upper(), Decimal("150.00"))
    volumen_cm3 = volumen_mm3 / Decimal("1000")
    referencia = Decimal(cantidad) * (cargo_base + volumen_cm3 * coef)
    factor = porcentaje_rango / Decimal("100")
    desde = redondear_importe(referencia * (Decimal("1") - factor))
    hasta = redondear_importe(referencia * (Decimal("1") + factor))
    return ResultadoEstimacion(
        estado="disponible",
        monto_desde=desde,
        monto_hasta=hasta,
        moneda="ARS",
        metodo="volumen_por_material",
        version_metodo=VERSION_METODO_ESTIMACION,
        parametros={
            "cantidad": str(cantidad),
            "volumen_cm3": f"{volumen_cm3:.3f}",
            "cargo_base": f"{cargo_base:.2f}",
            "coeficiente_material": f"{coef:.2f}",
            "porcentaje_rango": f"{porcentaje_rango:.0f}",
        },
        advertencias=("provisional_pd03",),
    )
