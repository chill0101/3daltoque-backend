from enum import StrEnum
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Entorno(StrEnum):
    LOCAL = "local"
    PRUEBA = "prueba"
    DEMO = "demo"
    PRODUCCION = "produccion"


class Cobros(StrEnum):
    DESHABILITADOS = "deshabilitados"
    REALES = "reales"
    SIMULADOS = "simulados"


_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def _validar_origen(variable: str, url: str, entorno: Entorno) -> None:
    """Admite esquema, host y puerto. HTTP queda limitado a desarrollo y loopback."""
    partes = urlsplit(url)
    if (
        partes.scheme not in {"http", "https"}
        or not partes.hostname
        or "*" in partes.netloc
        or "@" in partes.netloc
        or partes.path
        or partes.query
        or partes.fragment
    ):
        raise ValueError(f"{variable} requiere un origen con la forma https://host[:puerto]")
    desarrollo = entorno in {Entorno.LOCAL, Entorno.PRUEBA}
    if partes.scheme == "http" and not (desarrollo or partes.hostname in _LOOPBACK):
        raise ValueError(f"{variable} requiere HTTPS en este entorno")


class ConfiguracionInvalida(RuntimeError):
    pass


class Configuracion(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ALTOQUE_", extra="ignore")

    entorno: Entorno
    database_url: SecretStr
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=100)
    cursor_secret: SecretStr = Field(min_length=32)
    cobros: Cobros = Cobros.DESHABILITADOS
    # Identidad. Son opcionales hasta que existan rutas que las usen.
    auth_url: str | None = None
    auth_timeout_segundos: float = Field(default=3.0, gt=0, le=30)
    auth_cookie_segura: bool = True
    # Orígenes Web separados por coma, para las mutaciones autenticadas con cookie.
    origenes_permitidos: str = ""
    # Valores provisionales (PD-13).
    worker_max_intentos: int = Field(default=5, ge=1)
    worker_reserva_segundos: int = Field(default=60, ge=1)
    worker_espera_segundos: int = Field(default=30, ge=1)
    # Lista separada por coma de correos o usuario_id autorizados en simulador (CP-027).
    cuentas_simulador: str = ""
    # Almacenamiento privado (local o S3 compatible: MinIO / R2 / AWS S3).
    storage_backend: Literal["local", "s3"] = "local"
    storage_dir: str = ".storage-local"
    public_api_url: str = "http://127.0.0.1:8000"
    s3_endpoint: str | None = None
    s3_public_endpoint: str | None = None
    s3_bucket: str = "altoque-privado"
    s3_region: str = "us-east-1"
    s3_access_key: SecretStr | None = None
    s3_secret_key: SecretStr | None = None
    # Mercado Pago Checkout Pro (INT-01).
    mp_access_token: SecretStr | None = None
    mp_webhook_secret: SecretStr | None = None
    mp_notification_url: str | None = None
    mp_back_url: str | None = None
    # SMTP opcional para avisos (ej. Mailpit local en 127.0.0.1:1025).
    smtp_host: str | None = None
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    smtp_from: str = "avisos@3daltoque.local"

    @property
    def origenes(self) -> frozenset[str]:
        return frozenset(o.strip() for o in self.origenes_permitidos.split(",") if o.strip())

    @property
    def cuentas_simulador_permitidas(self) -> frozenset[str]:
        return frozenset(c.strip().lower() for c in self.cuentas_simulador.split(",") if c.strip())

    @model_validator(mode="after")
    def _identidad_segura(self) -> "Configuracion":
        if self.auth_url is not None:
            _validar_origen("ALTOQUE_AUTH_URL", self.auth_url, self.entorno)
        for origen in self.origenes:
            _validar_origen("ALTOQUE_ORIGENES_PERMITIDOS", origen, self.entorno)
        if not self.auth_cookie_segura and self.entorno not in {Entorno.LOCAL, Entorno.PRUEBA}:
            raise ValueError("ALTOQUE_AUTH_COOKIE_SEGURA=false solo se admite en local o prueba")
        return self

    @model_validator(mode="after")
    def _simulacion_solo_en_demo(self) -> "Configuracion":
        # DC-39: el simulador solo se habilita en entornos de demostración.
        if self.cobros is Cobros.SIMULADOS and self.entorno is not Entorno.DEMO:
            raise ValueError("ALTOQUE_COBROS=simulados requiere ALTOQUE_ENTORNO=demo")
        return self

    @model_validator(mode="after")
    def _storage_s3_completo(self) -> "Configuracion":
        if self.storage_backend == "s3":
            faltantes = []
            if not self.s3_endpoint:
                faltantes.append("ALTOQUE_S3_ENDPOINT")
            if self.s3_access_key is None or not self.s3_access_key.get_secret_value():
                faltantes.append("ALTOQUE_S3_ACCESS_KEY")
            if self.s3_secret_key is None or not self.s3_secret_key.get_secret_value():
                faltantes.append("ALTOQUE_S3_SECRET_KEY")
            if faltantes:
                raise ValueError("storage_backend=s3 requiere " + ", ".join(faltantes))
        return self

    @model_validator(mode="after")
    def _produccion_completa(self) -> "Configuracion":
        if self.cobros is Cobros.REALES:
            faltan_mp = []
            if self.mp_access_token is None or not self.mp_access_token.get_secret_value():
                faltan_mp.append("ALTOQUE_MP_ACCESS_TOKEN")
            if self.mp_webhook_secret is None or not self.mp_webhook_secret.get_secret_value():
                faltan_mp.append("ALTOQUE_MP_WEBHOOK_SECRET")
            if faltan_mp:
                raise ValueError("ALTOQUE_COBROS=reales requiere " + ", ".join(faltan_mp))
        if self.entorno is Entorno.PRODUCCION:
            if not self.auth_url:
                raise ValueError("ALTOQUE_AUTH_URL es obligatorio en producción")
            if not self.origenes:
                raise ValueError("ALTOQUE_ORIGENES_PERMITIDOS es obligatorio en producción")
            if self.storage_backend != "s3":
                raise ValueError("ALTOQUE_STORAGE_BACKEND=s3 es obligatorio en producción")
            _validar_origen("ALTOQUE_PUBLIC_API_URL", self.public_api_url, self.entorno)
        return self


def cargar_configuracion() -> Configuracion:
    """Falla al arrancar nombrando las variables, sin mostrar sus valores."""
    try:
        return Configuracion()
    except ValidationError as error:
        detalles = []
        for item in error.errors(include_input=False, include_url=False):
            variable = f"ALTOQUE_{item['loc'][0]}".upper() if item["loc"] else "configuración"
            detalles.append(f"{variable}: {item['msg']}")
        raise ConfiguracionInvalida("Configuración inválida. " + "; ".join(detalles)) from None
