"""Reglas geográficas del piloto en CABA y grilla pública de 1 km (PD-04, C-15)."""

import math
from dataclasses import dataclass

LADO_CELDA_METROS = 1000
RADIO_INICIAL_METROS = 10000
METROS_POR_GRADO_LAT = 111_320.0
# En la latitud media de CABA (-34.6°), cos(-34.6°) ≈ 0.8231.
_COS_LAT_CABA = math.cos(math.radians(-34.6037))
METROS_POR_GRADO_LON = METROS_POR_GRADO_LAT * _COS_LAT_CABA

# Bounding box aproximado de CABA (verificación rápida previa; la autoridad es el
# polígono en PostGIS `esta_en_caba`).
CABA_MIN_LAT = -34.7055
CABA_MAX_LAT = -34.5265
CABA_MIN_LON = -58.5315
CABA_MAX_LON = -58.3350


@dataclass(frozen=True)
class Coordenada:
    lat: float
    lon: float


@dataclass(frozen=True)
class ZonaMapa:
    lat: float
    lon: float
    tamano_metros: int = LADO_CELDA_METROS
    celda_id: str = ""

    def como_dict(self) -> dict[str, object]:
        return {
            "lat": round(self.lat, 5),
            "lon": round(self.lon, 5),
            "tamano_metros": self.tamano_metros,
            "celda_id": self.celda_id,
        }


def calcular_zona_mapa(lat: float, lon: float, tamano_metros: int = LADO_CELDA_METROS) -> ZonaMapa:
    """Proyecta una coordenada operativa a un punto representativo común por celda de 1 km.

    Nunca devuelve el domicilio exacto (PD-04, C-07).
    """
    paso_lat = tamano_metros / METROS_POR_GRADO_LAT
    paso_lon = tamano_metros / METROS_POR_GRADO_LON
    idx_lat = math.floor(lat / paso_lat)
    idx_lon = math.floor(lon / paso_lon)
    centro_lat = (idx_lat + 0.5) * paso_lat
    centro_lon = (idx_lon + 0.5) * paso_lon
    # Si la celda cruza el borde de CABA, acercamos el punto representativo al interior.
    centro_lat = max(CABA_MIN_LAT + 0.002, min(CABA_MAX_LAT - 0.002, centro_lat))
    centro_lon = max(CABA_MIN_LON + 0.002, min(CABA_MAX_LON - 0.002, centro_lon))
    return ZonaMapa(
        lat=centro_lat,
        lon=centro_lon,
        tamano_metros=tamano_metros,
        celda_id=f"caba:{idx_lat}:{idx_lon}",
    )


def distancia_metros(a: Coordenada, b: Coordenada) -> float:
    """Distancia haversine en metros para cálculos en memoria/unitarios."""
    r = 6_371_000.0
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    dlat = math.radians(b.lat - a.lat)
    dlon = math.radians(b.lon - a.lon)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))
