"""Agregado particular: reporte de cumplimiento verificable por un tercero.

Qué responde: ¿cómo demuestra la empresa (o la autoridad) el historial de una
concesión a alguien que NO tiene la cadena?

El reporte lleva, por cada evento: la transacción firmada, el encabezado del
bloque donde quedó, la lista de identificadores de ese bloque, su posición y
su prueba de Merkle. Además va SELLADO: el nodo que lo emite firma su SHA-256.

Quien lo recibe sólo necesita el archivo génesis para comprobar que:
  1. lo selló un nodo autorizado y nadie lo editó después;
  2. cada evento está firmado por un sensor o actor autorizado;
  3. cada evento ocupa la posición que dice dentro de su bloque (Merkle);
  4. cada bloque tiene prueba de trabajo y firma de un nodo autorizado;
  5. los eventos van en el orden de la cadena;
  6. el saldo, el estado y los documentos declarados salen de aplicar las
     reglas a esos eventos.

Límite honesto: sin la cadena no se puede saber si el nodo emisor OMITIÓ
eventos (el sello sólo dice quién responde por el reporte). Con un nodo a la
mano (`contra_cadena`) sí: el reporte debe ser idéntico al que ese nodo
generaría para la misma altura.

Base del curso: time_stamping.pdf §4 (Merkle + anclaje) y
aplicaciones_compromiso.pdf §4 (pruebas de inclusión).
"""

from . import bloques, cripto, reglas

CAMPOS_FIRMA = ("sha256", "sellado_por", "firma_sello")


def _sello(reporte):
    return cripto.sha256_hex(cripto.json_canonico(
        {k: v for k, v in reporte.items() if k not in CAMPOS_FIRMA}))


def _documentos(estado, concesion):
    return [d for d in estado["documentos"] if d["concesion"] == concesion]


def generar(cadena, concesion, sk_nodo=None, hasta_idx=None):
    """Arma el reporte de una concesión a partir de la cadena principal.

    `hasta_idx` permite generarlo tal como era a cierta altura. Si se da
    `sk_nodo`, el reporte queda sellado con la firma de ese nodo.
    """
    principal = cadena.principal()
    if hasta_idx is not None:
        principal = principal[:hasta_idx + 1]
    ultimo = principal[-1]
    eventos = []
    for bloque in principal[1:]:
        ids = [bloques.id_tx(tx) for tx in bloque["txs"]]
        for posicion, tx in enumerate(bloque["txs"]):
            if tx["concesion"] == concesion:
                eventos.append({
                    "tx": tx,
                    "encabezado": bloques.encabezado_de(bloque),
                    "ids_bloque": ids,
                    "posicion": posicion,
                    "prueba": cripto.prueba_merkle(ids, posicion),
                })
    estado = cadena.estado_tras(ultimo["hash"])
    datos = estado["concesiones"].get(concesion)
    reporte = {
        "titulo": "Reporte de cumplimiento hídrico",
        "red": cadena.contexto["id_red"],
        "concesion": concesion,
        "hasta_bloque": {"idx": ultimo["idx"], "hash": ultimo["hash"]},
        "resumen": reglas.resumen_concesion(datos) if datos else None,
        "documentos": _documentos(estado, concesion),
        "eventos": eventos,
    }
    reporte["sha256"] = _sello(reporte)
    if sk_nodo is not None:
        reporte["sellado_por"] = cripto.publica_hex(sk_nodo)
        reporte["firma_sello"] = cripto.firmar(sk_nodo, bytes.fromhex(reporte["sha256"]))
    return reporte


def _verificar_evento(evento, concesion, contexto, estado, previo):
    """Comprueba un evento y lo aplica al estado. Devuelve su (idx, posición)."""
    tx, encabezado = evento["tx"], evento["encabezado"]
    ids, posicion = evento["ids_bloque"], evento["posicion"]
    bloques.verificar_tx(tx, contexto)
    if tx["concesion"] != concesion:
        raise ValueError("pertenece a otra concesión")
    bloques.validar_encabezado(encabezado, contexto)
    ident = bloques.id_tx(tx)
    if (not isinstance(ids, list) or type(posicion) is not int
            or not 0 <= posicion < len(ids) or ids[posicion] != ident):
        raise ValueError("no ocupa la posición que declara dentro de su bloque")
    if not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("la lista de transacciones del bloque es inválida")
    if cripto.raiz_merkle(ids) != encabezado["raiz_merkle"]:
        raise ValueError("la lista de transacciones no da la raíz de Merkle del bloque")
    if not cripto.verificar_prueba_merkle(ident, evento["prueba"], encabezado["raiz_merkle"]):
        raise ValueError("la prueba de Merkle no lleva a la raíz del bloque")
    lugar = (encabezado["idx"], posicion)
    if lugar <= previo:
        raise ValueError("los eventos no están en el orden de la cadena")
    reglas.aplicar_tx(estado, tx, contexto, [], encabezado["t"])
    return lugar


def verificar(reporte, contexto, contra_cadena=None):
    """Devuelve la lista de problemas del reporte (vacía si todo verifica)."""
    problemas = []
    try:
        if reporte.get("sha256") != _sello(reporte):
            problemas.append("El SHA-256 del reporte no coincide: el archivo fue modificado")
        ficha = contexto["autorizados"].get(reporte.get("sellado_por"))
        if ficha is None or ficha["rol"] != "nodo":
            problemas.append("El reporte no está sellado por un nodo autorizado")
        elif not cripto.verificar_firma(reporte["sellado_por"],
                                        bytes.fromhex(reporte["sha256"]),
                                        reporte.get("firma_sello")):
            problemas.append("La firma del sello no es válida: el reporte fue modificado "
                             "después de emitirse")
        if reporte["red"] != contexto["id_red"]:
            problemas.append("El reporte es de otra red (génesis distinto)")
        concesion = reporte["concesion"]
        estado = reglas.estado_inicial()
        previo = (0, -1)
        for numero, evento in enumerate(reporte["eventos"], start=1):
            try:
                previo = _verificar_evento(evento, concesion, contexto, estado, previo)
            except ValueError as error:
                tx = evento.get("tx") if isinstance(evento, dict) else None
                tipo = tx.get("tipo", "?") if isinstance(tx, dict) else "?"
                problemas.append(f"Evento {numero} ({tipo}): {error}")
        datos = estado["concesiones"].get(concesion)
        if (reglas.resumen_concesion(datos) if datos else None) != reporte["resumen"]:
            problemas.append("El resumen (saldo/estado) no sale de aplicar las reglas a los eventos")
        if _documentos(estado, concesion) != reporte["documentos"]:
            problemas.append("La lista de documentos anclados no corresponde a los eventos")
        if previo[0] > reporte["hasta_bloque"]["idx"]:
            problemas.append("Hay eventos posteriores al bloque que el reporte dice cubrir")
        if contra_cadena is not None:
            problemas.extend(_comparar_con_cadena(reporte, contra_cadena, concesion))
    except (KeyError, TypeError, AttributeError, ValueError):
        problemas.append("El reporte está mal formado")
    return problemas


def _comparar_con_cadena(reporte, cadena, concesion):
    """El reporte debe ser idéntico al que este nodo generaría a esa altura."""
    hasta = reporte["hasta_bloque"]
    principal = cadena.principal()
    idx = hasta["idx"]
    if type(idx) is not int or not 0 <= idx < len(principal) or principal[idx]["hash"] != hasta["hash"]:
        return ["El bloque final del reporte no está en la cadena principal de este nodo"]
    propio = generar(cadena, concesion, hasta_idx=idx)
    ajeno = {k: v for k, v in reporte.items() if k not in ("sellado_por", "firma_sello")}
    if propio != ajeno:
        return ["El reporte NO coincide con la cadena de este nodo: omite, reordena o cambia "
                "eventos o datos"]
    return []
