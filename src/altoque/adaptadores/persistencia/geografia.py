"""Consultas geográficas en PostGIS con el perímetro de CABA (PD-04, C-15).

El polígono base aproxima el perímetro oficial de la Ciudad Autónoma de Buenos Aires
(Buenos Aires Data) y está identificado como configuración reemplazable (C-14).
"""

import uuid

from sqlalchemy import Connection, insert, text

from altoque.adaptadores.persistencia.tablas import ubicaciones
from altoque.aplicacion.puertos import Reloj
from altoque.dominio import errores as e

# Polígono simplificado de CABA (WGS84 lon lat, cerrado).
POLIGONO_CABA_WKT = (
    "POLYGON(("
    "-58.5315 -34.6150, -58.5290 -34.5780, -58.5080 -34.5450, -58.4630 -34.5265, "
    "-58.4310 -34.5360, -58.3930 -34.5640, -58.3630 -34.5850, -58.3380 -34.6180, "
    "-58.3480 -34.6360, -58.3680 -34.6480, -58.3950 -34.6580, -58.4380 -34.6770, "
    "-58.4780 -34.6990, -58.5030 -34.6820, -58.5160 -34.6540, -58.5315 -34.6150"
    "))"
)

VERSION_PERIMETRO_CABA = "caba-perimetro-piloto-v1"


def esta_en_caba(conexion: Connection, lat: float, lon: float) -> bool:
    """Evalúa pertenencia estricta al perímetro de CABA usando PostGIS."""
    resultado = conexion.execute(
        text(
            "SELECT ST_Covers("
            "  ST_GeomFromText(:poligono, 4326),"
            "  ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)"
            ")"
        ),
        {"poligono": POLIGONO_CABA_WKT, "lat": lat, "lon": lon},
    ).scalar_one()
    return bool(resultado)


def distancia_postgis_metros(
    conexion: Connection, lat_a: float, lon_a: float, lat_b: float, lon_b: float
) -> float:
    """Calcula distancia geodésica en metros usando geography en PostGIS."""
    valor = conexion.execute(
        text(
            "SELECT ST_Distance("
            "  ST_SetSRID(ST_MakePoint(:lon_a, :lat_a), 4326)::geography,"
            "  ST_SetSRID(ST_MakePoint(:lon_b, :lat_b), 4326)::geography"
            ")"
        ),
        {"lat_a": lat_a, "lon_a": lon_a, "lat_b": lat_b, "lon_b": lon_b},
    ).scalar_one()
    return float(valor)


def crear_ubicacion_caba(
    conexion: Connection,
    *,
    propietario_id: uuid.UUID,
    zona_publica: str,
    latitud: float,
    longitud: float,
    reloj: Reloj,
) -> uuid.UUID:
    """Valida pertenencia a CABA con PostGIS y crea una ubicación confirmada."""
    if not esta_en_caba(conexion, latitud, longitud):
        raise e.ErrorAplicacion(
            e.VALIDATION_FAILED,
            "La ubicación debe estar dentro de CABA.",
            (e.ErrorDeCampo("ubicacion", "Elegí un barrio o punto dentro de CABA."),),
        )
    ub_id = uuid.uuid4()
    ahora = reloj.ahora()
    conexion.execute(
        insert(ubicaciones).values(
            id=ub_id,
            propietario_id=propietario_id,
            latitud=latitud,
            longitud=longitud,
            zona_publica=zona_publica.strip(),
            precision_publica="celda_1km",
            origen="manual",
            confirmada_en=ahora,
            creado_en=ahora,
        )
    )
    return ub_id
