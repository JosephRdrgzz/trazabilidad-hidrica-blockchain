"""Agregado particular: reporte de cumplimiento verificable por un tercero.

Qué responde: ¿cómo demuestra la empresa (o la autoridad) el historial de una
concesión a alguien que NO tiene la cadena?

El reporte lleva, por cada evento, la transacción firmada, el encabezado del
bloque donde quedó y su prueba de Merkle. Quien lo recibe sólo necesita el
archivo génesis para comprobar que:
  1. cada evento está firmado por un sensor o actor autorizado;
  2. cada evento pertenece al bloque que dice (prueba de Merkle);
  3. cada bloque tiene prueba de trabajo y firma de un nodo autorizado;
  4. el saldo y el estado declarados salen de aplicar las reglas a los eventos;
  5. el archivo no fue editado (su SHA-256 coincide).

Límite honesto: un reporte prueba que lo incluido es auténtico, pero no que
esté completo. Para eso hay que compararlo con un nodo (`contra_cadena`).

Base del curso: time_stamping.pdf §4 (Merkle + anclaje) y
aplicaciones_compromiso.pdf §4 (pruebas de inclusión).
"""

from . import bloques, cripto, reglas


def _sello(reporte):
    return cripto.sha256_hex(cripto.json_canonico(
        {k: v for k, v in reporte.items() if k != "sha256"}))


def generar(cadena, concesion):
    """Arma el reporte de una concesión a partir de la cadena principal."""
    eventos = []
    for bloque in cadena.principal()[1:]:
        ids = [bloques.id_tx(tx) for tx in bloque["txs"]]
        for posicion, tx in enumerate(bloque["txs"]):
            if tx["concesion"] == concesion:
                eventos.append({
                    "tx": tx,
                    "encabezado": bloques.encabezado_de(bloque),
                    "prueba": cripto.prueba_merkle(ids, posicion),
                })
    datos = cadena.estado()["concesiones"].get(concesion)
    reporte = {
        "titulo": "Reporte de cumplimiento hídrico",
        "red": cadena.contexto["id_red"],
        "concesion": concesion,
        "hasta_bloque": {"idx": cadena.altura(), "hash": cadena.punta},
        "resumen": reglas.resumen_concesion(datos) if datos else None,
        "documentos": [d for d in cadena.estado()["documentos"] if d["concesion"] == concesion],
        "eventos": eventos,
    }
    reporte["sha256"] = _sello(reporte)
    return reporte


def verificar(reporte, contexto, contra_cadena=None):
    """Devuelve la lista de problemas del reporte (vacía si todo verifica)."""
    problemas = []
    try:
        if reporte.get("sha256") != _sello(reporte):
            problemas.append("El SHA-256 del reporte no coincide: el archivo fue modificado")
        if reporte["red"] != contexto["id_red"]:
            problemas.append("El reporte es de otra red (génesis distinto)")
        concesion = reporte["concesion"]
        estado = reglas.estado_inicial()
        documentos = []
        idx_previo = 0
        for numero, evento in enumerate(reporte["eventos"], start=1):
            tx, encabezado = evento["tx"], evento["encabezado"]
            try:
                bloques.verificar_tx(tx, contexto)
                if tx["concesion"] != concesion:
                    raise ValueError("pertenece a otra concesión")
                bloques.validar_encabezado(encabezado, contexto)
                if not cripto.verificar_prueba_merkle(bloques.id_tx(tx), evento["prueba"],
                                                      encabezado["raiz_merkle"]):
                    raise ValueError("la prueba de Merkle no lleva a la raíz del bloque")
                if encabezado["idx"] < idx_previo:
                    raise ValueError("los eventos no están en orden de bloque")
                idx_previo = encabezado["idx"]
                if contra_cadena is not None:
                    local = contra_cadena.bloques.get(encabezado["hash"])
                    if local is None or local not in contra_cadena.principal():
                        raise ValueError("su bloque no está en la cadena principal de este nodo")
                reglas.aplicar_tx(estado, tx, contexto, [], encabezado["t"])
                if tx["tipo"] == "AnclarDocumento":
                    documentos.append(tx["datos"]["sha256"])
            except ValueError as error:
                problemas.append(f"Evento {numero} ({tx.get('tipo', '?') if isinstance(tx, dict) else '?'}): {error}")
        datos = estado["concesiones"].get(concesion)
        calculado = reglas.resumen_concesion(datos) if datos else None
        if calculado != reporte["resumen"]:
            problemas.append("El resumen (saldo/estado) no sale de aplicar las reglas a los eventos")
        if [d["sha256"] for d in reporte["documentos"]] != documentos:
            problemas.append("La lista de documentos anclados no corresponde a los eventos")
        if contra_cadena is not None:
            completo = generar(contra_cadena, concesion)
            if len(completo["eventos"]) != len(reporte["eventos"]):
                problemas.append("El reporte no tiene los mismos eventos que la cadena de este nodo "
                                 "(está incompleto o es de otro momento)")
    except (KeyError, TypeError, AttributeError):
        problemas.append("El reporte está mal formado")
    return problemas
