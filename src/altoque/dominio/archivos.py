"""Reglas de archivos privados (PD-02) y analizador geométrico STL binario/ASCII."""

import math
import struct
from dataclasses import dataclass
from decimal import Decimal

LIMITE_STL_BYTES = 20 * 1024 * 1024  # 20 MiB (PD-02)
LIMITE_MEDIA_BYTES = 10 * 1024 * 1024  # 10 MiB (PD-02)
VIGENCIA_URL_SEGUNDOS = 300  # 5 minutos (PD-12)
DIAS_LIMPIEZA_HUERFANO = 7  # PD-12

MIME_CHAT = frozenset({"image/jpeg", "image/png", "application/pdf"})
MIME_IMAGEN = frozenset({"image/jpeg", "image/png"})
MIME_STL = frozenset({"model/stl", "application/sla", "application/octet-stream", "text/plain"})


def validar_archivo_declarado(finalidad: str, mime: str, tamano_bytes: int) -> None:
    mime_norm = mime.strip().lower()
    if tamano_bytes < 1:
        raise ValueError("El archivo debe tener al menos 1 byte.")
    if finalidad == "chat":
        if mime_norm not in MIME_CHAT:
            raise ValueError("El chat solo admite JPEG, PNG o PDF.")
        if tamano_bytes > LIMITE_MEDIA_BYTES:
            raise ValueError("El adjunto del chat supera 10 MiB.")
    elif finalidad in {"evidencia", "producto_presentacion", "portfolio"}:
        if mime_norm not in MIME_IMAGEN:
            raise ValueError("Esta finalidad solo admite imágenes JPEG o PNG.")
        if tamano_bytes > LIMITE_MEDIA_BYTES:
            raise ValueError("La imagen supera 10 MiB.")
    elif finalidad in {"solicitud", "producto_fabricacion"}:
        if mime_norm not in MIME_STL:
            raise ValueError("Se espera un archivo STL válido.")
        if tamano_bytes > LIMITE_STL_BYTES:
            raise ValueError("El STL supera 20 MiB.")
    else:
        raise ValueError(f"Finalidad de archivo no soportada: {finalidad}")


def detectar_mime_real(contenido: bytes) -> str | None:
    if contenido.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if contenido.startswith(b"%PDF-"):
        return "application/pdf"
    if parece_stl(contenido):
        return "model/stl"
    return None


def parece_stl(contenido: bytes) -> bool:
    if len(contenido) >= 84:
        triangulos = struct.unpack_from("<I", contenido, 80)[0]
        if 84 + triangulos * 50 == len(contenido) and triangulos > 0:
            return True
    inicio = contenido[:256].lstrip()
    if inicio.startswith(b"solid") and b"facet normal" in contenido[:4096]:
        return True
    return False


@dataclass(frozen=True)
class ResultadoAnalisisStl:
    estado: str  # completado | invalido
    dimension_x_mm: Decimal
    dimension_y_mm: Decimal
    dimension_z_mm: Decimal
    volumen_mm3: Decimal
    malla_cerrada: bool
    advertencias: tuple[str, ...]
    motivo_error: str | None = None


Vertice = tuple[float, float, float]
Triangulo = tuple[Vertice, Vertice, Vertice]


def _leer_triangulos_stl(contenido: bytes) -> list[Triangulo]:
    if len(contenido) >= 84:
        n = struct.unpack_from("<I", contenido, 80)[0]
        if 84 + n * 50 == len(contenido) and n > 0:
            tris: list[Triangulo] = []
            offset = 84
            for _ in range(n):
                vals = struct.unpack_from("<12f", contenido, offset)
                v1: Vertice = (float(vals[3]), float(vals[4]), float(vals[5]))
                v2: Vertice = (float(vals[6]), float(vals[7]), float(vals[8]))
                v3: Vertice = (float(vals[9]), float(vals[10]), float(vals[11]))
                tris.append((v1, v2, v3))
                offset += 50
            return tris
    # Parser ASCII STL
    texto = contenido.decode("utf-8", errors="ignore")
    tris_ascii: list[Triangulo] = []
    actual: list[Vertice] = []
    for linea in texto.splitlines():
        partes = linea.strip().split()
        if len(partes) == 4 and partes[0].lower() == "vertex":
            actual.append((float(partes[1]), float(partes[2]), float(partes[3])))
            if len(actual) == 3:
                tris_ascii.append((actual[0], actual[1], actual[2]))
                actual = []
    return tris_ascii


def _redondear_vertice(v: tuple[float, float, float]) -> tuple[int, int, int]:
    return (round(v[0] * 1000), round(v[1] * 1000), round(v[2] * 1000))


def analizar_stl(contenido: bytes) -> ResultadoAnalisisStl:
    """Calcula dimensiones y volumen con signo; detecta mallas abiertas."""
    try:
        tris = _leer_triangulos_stl(contenido)
    except (ValueError, struct.error):
        tris = []
    if not tris:
        return ResultadoAnalisisStl(
            estado="invalido",
            dimension_x_mm=Decimal("0"),
            dimension_y_mm=Decimal("0"),
            dimension_z_mm=Decimal("0"),
            volumen_mm3=Decimal("0"),
            malla_cerrada=False,
            advertencias=(),
            motivo_error="No se pudieron leer triángulos válidos del archivo STL.",
        )

    xs = [v[0] for t in tris for v in t]
    ys = [v[1] for t in tris for v in t]
    zs = [v[2] for t in tris for v in t]
    dx = max(xs) - min(xs)
    dy = max(ys) - min(ys)
    dz = max(zs) - min(zs)

    # Volumen firmado por tetraedros respecto del origen.
    vol = 0.0
    aristas: dict[tuple[tuple[int, int, int], tuple[int, int, int]], int] = {}
    for a, b, c in tris:
        cross_x = b[1] * c[2] - b[2] * c[1]
        cross_y = b[2] * c[0] - b[0] * c[2]
        cross_z = b[0] * c[1] - b[1] * c[0]
        vol += (a[0] * cross_x + a[1] * cross_y + a[2] * cross_z) / 6.0
        va, vb, vc = _redondear_vertice(a), _redondear_vertice(b), _redondear_vertice(c)
        for u, v in ((va, vb), (vb, vc), (vc, va)):
            clave = (u, v) if u < v else (v, u)
            aristas[clave] = aristas.get(clave, 0) + 1

    malla_cerrada = all(cnt == 2 for cnt in aristas.values())
    advertencias: list[str] = []
    if not malla_cerrada:
        advertencias.append("malla_abierta")
    if not math.isfinite(vol) or abs(vol) <= 0.0:
        advertencias.append("volumen_no_utilizable")

    volumen_final = (
        Decimal(str(round(abs(vol), 3))) if malla_cerrada and vol != 0.0 else Decimal("0")
    )
    return ResultadoAnalisisStl(
        estado="completado" if malla_cerrada else "invalido",
        dimension_x_mm=Decimal(str(round(dx, 3))),
        dimension_y_mm=Decimal(str(round(dy, 3))),
        dimension_z_mm=Decimal(str(round(dz, 3))),
        volumen_mm3=volumen_final,
        malla_cerrada=malla_cerrada,
        advertencias=tuple(advertencias),
        motivo_error=None
        if malla_cerrada
        else "La malla STL está abierta y el volumen no es confiable.",
    )
