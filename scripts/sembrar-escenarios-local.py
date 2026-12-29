"""Siembra escenarios reales end-to-end contra el stack local vivo (no usar en producción)."""

from __future__ import annotations

import hashlib
import os
import struct
import uuid
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

WEB_URL = os.environ.get("ALTOQUE_LOCAL_WEB_URL", "http://127.0.0.1:3000").rstrip("/")
ENTORNO = os.environ.get("ALTOQUE_ENTORNO", "local")

CLIENTE_EMAIL = os.environ.get("ALTOQUE_LOCAL_CLIENTE_EMAIL", "cliente@3daltoque.local")
MAKER_EMAIL = os.environ.get("ALTOQUE_LOCAL_MAKER_EMAIL", "maker@3daltoque.local")
PASSWORD_LOCAL = os.environ.get("ALTOQUE_LOCAL_PASSWORD", "AltoqueLocal2026!")

MATERIAL_PLA = "22222222-2222-4222-8222-222222222201"
MATERIAL_PETG = "22222222-2222-4222-8222-222222222202"
CRITERIOS_VALORACION = "66666666-6666-4666-8666-666666666601"

UBICACION_PALERMO = {
    "zona_publica": "Palermo, CABA",
    "latitud": -34.5781,
    "longitud": -58.4264,
}


def _validar_entorno_local() -> None:
    if ENTORNO != "local":
        raise SystemExit("Este script solo puede ejecutarse con ALTOQUE_ENTORNO=local.")
    if not (WEB_URL.startswith("http://127.0.0.1") or WEB_URL.startswith("http://localhost")):
        raise SystemExit(f"URL no permitida para siembra local: {WEB_URL}")


def _crear_png_demo(
    ancho: int = 320,
    alto: int = 240,
    color_acento: tuple[int, int, int] = (232, 186, 138),
) -> bytes:
    """Genera un PNG válido minimalista con estética oscura y una pieza geométrica."""
    filas = bytearray()
    cx, cy = ancho // 2, alto // 2
    for y in range(alto):
        filas.append(0)
        for x in range(ancho):
            dx = abs(x - cx)
            dy = abs(y - cy)
            # Fondo mate oscuro con grilla sutil y silueta isométrica simple
            if dx < 62 and dy < 44 and (dx + dy) < 88:
                if dy < 16 or (y < cy and dx < 46):
                    r, g, b = color_acento
                elif x < cx:
                    r, g, b = (
                        int(color_acento[0] * 0.7),
                        int(color_acento[1] * 0.7),
                        int(color_acento[2] * 0.7),
                    )
                else:
                    r, g, b = (
                        int(color_acento[0] * 0.45),
                        int(color_acento[1] * 0.45),
                        int(color_acento[2] * 0.45),
                    )
            elif x % 24 == 0 or y % 24 == 0:
                r, g, b = (34, 34, 34)
            else:
                r, g, b = (22, 22, 22)
            filas.extend((r, g, b))

    def chunk(tipo: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tipo + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tipo + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(filas), level=6)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _cargar_stl() -> bytes:
    fixture = (
        Path(__file__).resolve().parents[2]
        / "docs-hidden-vigente"
        / "docs"
        / "pruebas"
        / "fixtures"
        / "cubo-20mm.stl"
    )
    if fixture.exists():
        return fixture.read_bytes()
    # Cubo STL binario cerrado mínimo de 20 mm
    tris = [
        ((0, 0, 0), (20, 20, 0), (20, 0, 0)),
        ((0, 0, 0), (0, 20, 0), (20, 20, 0)),
        ((0, 0, 20), (20, 0, 20), (20, 20, 20)),
        ((0, 0, 20), (20, 20, 20), (0, 20, 20)),
        ((0, 0, 0), (20, 0, 0), (20, 0, 20)),
        ((0, 0, 0), (20, 0, 20), (0, 0, 20)),
        ((0, 20, 0), (20, 20, 20), (20, 20, 0)),
        ((0, 20, 0), (0, 20, 20), (20, 20, 20)),
        ((0, 0, 0), (0, 0, 20), (0, 20, 20)),
        ((0, 0, 0), (0, 20, 20), (0, 20, 0)),
        ((20, 0, 0), (20, 20, 20), (20, 0, 20)),
        ((20, 0, 0), (20, 20, 0), (20, 20, 20)),
    ]
    buf = bytearray(80)
    buf.extend(struct.pack("<I", len(tris)))
    for v1, v2, v3 in tris:
        buf.extend(struct.pack("<12fH", 0, 0, 0, *v1, *v2, *v3, 0))
    return bytes(buf)


def _iniciar_sesion(email: str, password: str) -> httpx.Client:
    client = httpx.Client(
        base_url=WEB_URL,
        headers={"Origin": WEB_URL},
        timeout=30.0,
    )
    r = client.post(
        "/api/auth/sign-in/email",
        json={"email": email, "password": password},
    )
    if r.status_code != 200:
        raise SystemExit(f"No se pudo iniciar sesión como {email}: {r.status_code} {r.text}")
    return client


def _mut(
    client: httpx.Client,
    metodo: str,
    ruta: str,
    payload: dict[str, object] | None = None,
) -> httpx.Response:
    headers = {"Idempotency-Key": str(uuid.uuid4()), "Origin": WEB_URL}
    return client.request(metodo, ruta, json=payload, headers=headers)


def _subir_archivo(
    client: httpx.Client,
    finalidad: str,
    nombre: str,
    mime: str,
    contenido: bytes,
) -> str:
    aut = _mut(
        client,
        "POST",
        "/api/v1/archivos/autorizaciones",
        {
            "finalidad": finalidad,
            "nombre": nombre,
            "tipo": mime,
            "tamano_bytes": len(contenido),
        },
    )
    if aut.status_code not in (200, 201):
        raise SystemExit(f"Error autorizando {nombre}: {aut.status_code} {aut.text}")
    data = aut.json()
    archivo_id = str(data["id"])
    put_url = str(data["url"])
    with httpx.Client(timeout=30.0) as raw:
        put_res = raw.put(put_url, content=contenido, headers={"Content-Type": mime})
        if put_res.status_code not in (200, 201, 204):
            raise SystemExit(f"Error subiendo {nombre} a S3: {put_res.status_code} {put_res.text}")
    sha = hashlib.sha256(contenido).hexdigest()
    fin = _mut(
        client,
        "POST",
        f"/api/v1/archivos/{archivo_id}/finalizacion",
        {"sha256": sha, "tamano_bytes": len(contenido)},
    )
    if fin.status_code != 200:
        raise SystemExit(f"Error finalizando {nombre}: {fin.status_code} {fin.text}")
    return archivo_id


def main() -> None:
    _validar_entorno_local()
    cli = _iniciar_sesion(CLIENTE_EMAIL, PASSWORD_LOCAL)
    mk = _iniciar_sesion(MAKER_EMAIL, PASSWORD_LOCAL)
    stl_bytes = _cargar_stl()
    img_portfolio = _crear_png_demo(color_acento=(156, 195, 240))
    img_producto = _crear_png_demo(color_acento=(232, 186, 138))
    img_evidencia = _crear_png_demo(color_acento=(143, 191, 159))

    perfil_mk = mk.get("/api/v1/identidad/perfil")
    perfil_mk.raise_for_status()
    maker_id = str(perfil_mk.json().get("maker_id") or "")
    if not maker_id:
        raise SystemExit("La cuenta maker@3daltoque.local todavía no tiene perfil maker creado.")

    resumen: dict[str, str] = {"maker_id": maker_id}

    # --- Escenario A: Portfolio y producto con fotos reales en MinIO ---
    port_actual = mk.get(f"/api/v1/makers/{maker_id}/portfolio").json().get("items", [])
    if not any(t.get("titulo") == "Soporte modular de escritorio" for t in port_actual):
        foto_port_id = _subir_archivo(
            mk, "portfolio", "soporte-escritorio.png", "image/png", img_portfolio
        )
        rp = _mut(
            mk,
            "POST",
            "/api/v1/makers/me/portfolio",
            {
                "titulo": "Soporte modular de escritorio",
                "descripcion": "Impreso en PLA gris mate a 0,2 mm de capa con encastres precisos.",
                "archivo_ids": [foto_port_id],
                "estado": "publicado",
            },
        )
        if rp.status_code not in (200, 201):
            raise SystemExit(f"Error creando portfolio: {rp.status_code} {rp.text}")
        resumen["portfolio_id"] = str(rp.json()["id"])

    prods_actuales = mk.get("/api/v1/makers/me/productos").json().get("items", [])
    prod_pub = next(
        (
            p
            for p in prods_actuales
            if p.get("titulo") == "Organizador hexagonal de cables"
            and p.get("estado") == "publicado"
        ),
        None,
    )
    if prod_pub is None:
        foto_prod_id = _subir_archivo(
            mk, "producto_presentacion", "organizador-hex.png", "image/png", img_producto
        )
        rprod = _mut(
            mk,
            "POST",
            "/api/v1/makers/me/productos",
            {
                "titulo": "Organizador hexagonal de cables",
                "descripcion": (
                    "Pieza de escritorio con base antideslizante para ordenar cargadores."
                ),
                "material": "PLA",
                "color": "Negro",
                "dimensiones_mm": [110, 95, 42],
                "precio_unitario": "8500.00",
                "moneda": "ARS",
                "cantidad_minima": 1,
                "cantidad_maxima": 10,
                "plazo": {"cantidad": 2, "unidad": "dias_corridos"},
                "condiciones": "Retiro en Palermo, CABA.",
                "archivo_ids": [foto_prod_id],
            },
        )
        if rprod.status_code not in (200, 201):
            raise SystemExit(f"Error creando producto: {rprod.status_code} {rprod.text}")
        prod_pub = rprod.json()
        rpub = _mut(
            mk,
            "POST",
            f"/api/v1/makers/me/productos/{prod_pub['id']}/publicacion",
            {"version_esperada": prod_pub["version"], "accion": "publicar"},
        )
        if rpub.status_code != 200:
            raise SystemExit(f"Error publicando producto: {rpub.status_code} {rpub.text}")
        prod_pub = rpub.json()
    resumen["producto_id"] = str(prod_pub["id"])

    # --- Escenario B: Solicitud STL con invitación pendiente para el maker ---
    invs_mk = mk.get("/api/v1/makers/me/invitaciones").json().get("items", [])
    if not any(i.get("estado") == "pendiente" for i in invs_mk):
        stl_id = _subir_archivo(cli, "solicitud", "soporte-auricular.stl", "model/stl", stl_bytes)
        rs = _mut(
            cli,
            "POST",
            "/api/v1/solicitudes",
            {
                "archivo_id": stl_id,
                "unidad": "mm",
                "material_id": MATERIAL_PLA,
                "color": "Negro mate",
                "cantidad": 2,
                "descripcion": "Soporte de auricular para escritorio, relleno 25 %.",
                "ubicacion": UBICACION_PALERMO,
            },
        )
        if rs.status_code not in (200, 201):
            raise SystemExit(f"Error creando solicitud B: {rs.status_code} {rs.text}")
        sol_b = rs.json()
        renv = _mut(
            cli,
            "POST",
            f"/api/v1/solicitudes/{sol_b['id']}/enviar",
            {"version_esperada": sol_b["version"]},
        )
        if renv.status_code != 200:
            raise SystemExit(f"Error enviando solicitud B: {renv.status_code} {renv.text}")
        resumen["solicitud_pendiente_id"] = str(sol_b["id"])

    # --- Escenario C: Pedido en revisión con evidencia fotográfica real + chat ---
    pedidos_cli = cli.get("/api/v1/pedidos?rol=cliente").json().get("items", [])
    ped_rev = next((p for p in pedidos_cli if p.get("estado") == "en_revision"), None)
    if ped_rev is None:
        stl_id2 = _subir_archivo(cli, "solicitud", "carcasa-sensor.stl", "model/stl", stl_bytes)
        rs2 = _mut(
            cli,
            "POST",
            "/api/v1/solicitudes",
            {
                "archivo_id": stl_id2,
                "unidad": "mm",
                "material_id": MATERIAL_PETG,
                "color": "Gris",
                "cantidad": 1,
                "descripcion": "Carcasa protectora para sensor, resistente a golpes.",
                "ubicacion": UBICACION_PALERMO,
            },
        )
        if rs2.status_code not in (200, 201):
            raise SystemExit(f"Error creando solicitud C: {rs2.status_code} {rs2.text}")
        sol_c = rs2.json()
        renv2 = _mut(
            cli,
            "POST",
            f"/api/v1/solicitudes/{sol_c['id']}/enviar",
            {"version_esperada": sol_c["version"]},
        )
        if renv2.status_code != 200:
            raise SystemExit(f"Error enviando solicitud C: {renv2.status_code} {renv2.text}")
        sol_c_ver = cli.get(f"/api/v1/solicitudes/{sol_c['id']}").json()["version"]
        rof = _mut(
            mk,
            "POST",
            f"/api/v1/solicitudes/{sol_c['id']}/ofertas",
            {
                "solicitud_version": sol_c_ver,
                "precio_total": "14500.00",
                "moneda": "ARS",
                "plazo": {"cantidad": 3, "unidad": "dias_corridos"},
                "condiciones": "Entrega en punto público de Palermo, CABA.",
            },
        )
        if rof.status_code not in (200, 201):
            raise SystemExit(f"Error creando oferta C: {rof.status_code} {rof.text}")
        oferta = rof.json()
        racc = _mut(
            cli,
            "POST",
            f"/api/v1/ofertas/{oferta['id']}/aceptar",
            {"version_esperada": oferta["version"]},
        )
        if racc.status_code not in (200, 201):
            raise SystemExit(f"Error aceptando oferta C: {racc.status_code} {racc.text}")
        ped_id = str(racc.json()["id"])
        ped_det = mk.get(f"/api/v1/pedidos/{ped_id}").json()
        conv_id = str(ped_det.get("conversacion_id") or "")

        rt = _mut(
            mk,
            "POST",
            f"/api/v1/pedidos/{ped_id}/transiciones",
            {
                "version_esperada": ped_det["version"],
                "estado_destino": "en_produccion",
                "observacion": "Iniciamos la impresión en PETG gris.",
            },
        )
        if rt.status_code != 200:
            raise SystemExit(f"Error iniciando producción C: {rt.status_code} {rt.text}")
        ped_det = mk.get(f"/api/v1/pedidos/{ped_id}").json()
        ev_id = _subir_archivo(mk, "evidencia", "evidencia-carcasa.png", "image/png", img_evidencia)
        rev_res = _mut(
            mk,
            "POST",
            f"/api/v1/pedidos/{ped_id}/evidencias",
            {
                "version_esperada": ped_det["version"],
                "archivo_ids": [ev_id],
                "observacion": "Carcasa terminada y verificada.",
            },
        )
        if rev_res.status_code not in (200, 201):
            raise SystemExit(f"Error guardando evidencia C: {rev_res.status_code} {rev_res.text}")
        rev_data = rev_res.json()
        rpres = _mut(
            mk,
            "POST",
            f"/api/v1/revisiones/{rev_data['id']}/presentar",
            {"version_esperada": rev_data["version"]},
        )
        if rpres.status_code != 200:
            raise SystemExit(f"Error presentando revisión C: {rpres.status_code} {rpres.text}")
        if conv_id:
            _mut(
                cli,
                "POST",
                f"/api/v1/conversaciones/{conv_id}/mensajes",
                {"texto": "Hola, ¿cómo viene la impresión de la carcasa?", "archivo_ids": []},
            )
            _mut(
                mk,
                "POST",
                f"/api/v1/conversaciones/{conv_id}/mensajes",
                {
                    "texto": "Ya la terminé y subí la foto de evidencia para que la revises.",
                    "archivo_ids": [],
                },
            )
            resumen["conversacion_id"] = conv_id
        resumen["pedido_en_revision_id"] = ped_id
    else:
        resumen["pedido_en_revision_id"] = str(ped_rev["id"])
        if ped_rev.get("conversacion_id"):
            resumen["conversacion_id"] = str(ped_rev["conversacion_id"])

    # --- Escenario D: Pedido completado con entrega CABA y valoración 3 criterios ---
    rep = mk.get(f"/api/v1/makers/{maker_id}/reputacion").json()
    if int(rep.get("cantidad", 0)) < 1:
        rpd = _mut(
            cli,
            "POST",
            f"/api/v1/productos/{prod_pub['id']}/pedidos",
            {"version_esperada": prod_pub["version"], "cantidad": 1, "acepta_condiciones": True},
        )
        if rpd.status_code not in (200, 201):
            raise SystemExit(f"Error creando pedido directo D: {rpd.status_code} {rpd.text}")
        ped_d_id = str(rpd.json()["id"])
        ped_d = mk.get(f"/api/v1/pedidos/{ped_d_id}").json()
        _mut(
            mk,
            "POST",
            f"/api/v1/pedidos/{ped_d_id}/transiciones",
            {"version_esperada": ped_d["version"], "estado_destino": "en_produccion"},
        )
        ped_d = mk.get(f"/api/v1/pedidos/{ped_d_id}").json()
        ev_d_id = _subir_archivo(
            mk, "evidencia", "evidencia-organizador.png", "image/png", img_evidencia
        )
        rev_d = _mut(
            mk,
            "POST",
            f"/api/v1/pedidos/{ped_d_id}/evidencias",
            {
                "version_esperada": ped_d["version"],
                "archivo_ids": [ev_d_id],
                "observacion": "Organizador listo para retiro.",
            },
        ).json()
        rpres_d = _mut(
            mk,
            "POST",
            f"/api/v1/revisiones/{rev_d['id']}/presentar",
            {"version_esperada": rev_d["version"]},
        ).json()
        _mut(
            cli,
            "POST",
            f"/api/v1/revisiones/{rev_d['id']}/decisiones",
            {"version_esperada": rpres_d["version"], "decision": "aprobada"},
        )
        ped_d = mk.get(f"/api/v1/pedidos/{ped_d_id}").json()
        inicio_entrega = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        ent = _mut(
            mk,
            "POST",
            f"/api/v1/pedidos/{ped_d_id}/entrega",
            {
                "version_esperada": ped_d["version"],
                "punto_encuentro": {
                    "etiqueta": "Plaza Serrano, esquina Honduras",
                    "indicaciones": "Frente al banco principal.",
                    **UBICACION_PALERMO,
                },
                "inicio": inicio_entrega,
                "zona_horaria": "America/Argentina/Buenos_Aires",
            },
        )
        if ent.status_code not in (200, 201):
            raise SystemExit(f"Error proponiendo entrega D: {ent.status_code} {ent.text}")
        ent_data = ent.json()
        rac = _mut(
            cli,
            "POST",
            f"/api/v1/entregas/{ent_data['id']}/acuerdo",
            {"version_esperada": ent_data["version"], "acepta": True},
        )
        if rac.status_code != 200:
            raise SystemExit(f"Error acordando entrega D: {rac.status_code} {rac.text}")
        ent_acord = rac.json()
        rco = _mut(
            cli,
            "POST",
            f"/api/v1/entregas/{ent_data['id']}/completar",
            {
                "version_esperada": ent_acord["version"],
                "revision_id": rev_d["id"],
                "acuerdo_version": ent_acord["version"],
            },
        )
        if rco.status_code != 200:
            raise SystemExit(f"Error completando entrega D: {rco.status_code} {rco.text}")
        rv = _mut(
            cli,
            "POST",
            f"/api/v1/pedidos/{ped_d_id}/valoraciones",
            {
                "criterios_version_id": CRITERIOS_VALORACION,
                "criterios": [
                    {"criterio": "calidad", "puntaje": 5},
                    {"criterio": "puntualidad", "puntaje": 5},
                    {"criterio": "comunicacion", "puntaje": 5},
                ],
                "comentario": "Excelente terminación y entrega puntual en Palermo.",
            },
        )
        if rv.status_code not in (200, 201):
            raise SystemExit(f"Error creando valoración D: {rv.status_code} {rv.text}")
        resumen["pedido_completado_id"] = ped_d_id

    cli.close()
    mk.close()
    print("ESCENARIOS_LOCALES_OK")
    for k, v in resumen.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
