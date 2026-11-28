"""Reglas de la concesión: el «contrato inteligente» del proyecto.

Qué responde: dado el historial de transacciones, ¿cuánta agua queda y en qué
estado está la concesión?

No hay Solidity: es una función que TODOS los nodos aplican igual al recorrer
la cadena. El saldo y el estado nunca se guardan aparte; se calculan desde la
cadena.

Cómo leerlo:
  - `aplicar_tx` LANZA ValueError cuando la transacción no puede entrar a la
    cadena (repetida, sin concesión, desconexión falsa).
  - Los incumplimientos (abrir con cuota agotada, sabotaje...) NO se rechazan:
    se registran, porque justamente deben quedar escritos.
"""

TOLERANCIA_RELOJ = 120          # segundos que un reloj puede ir adelantado

def estado_inicial():
    return {"concesiones": {}, "nonces": {}, "documentos": []}


def nombre_estado(concesion):
    """El estado se deduce de los datos; el orden marca la prioridad."""
    if concesion["suspendida"]:
        return "SUSPENDIDA"
    if concesion["alertas"]:
        return "ALERTA_INTEGRIDAD"
    if concesion["saldo_l"] == 0:
        return "CUOTA_AGOTADA"
    if concesion["valvula"] > 0:
        return "EXTRAYENDO"
    return "EN_REGLA_CERRADA"


def _aviso(avisos, tx, nivel, texto):
    avisos.append({"t": tx["t"], "concesion": tx["concesion"], "nivel": nivel,
                   "texto": texto})


def _infraccion(concesion, avisos, tx, texto):
    concesion["infracciones"] += 1
    _aviso(avisos, tx, "INFRACCION", texto)


def _alerta(concesion, avisos, tx, texto):
    concesion["alertas"].append(texto)
    _aviso(avisos, tx, "ALERTA", texto)


def aplicar_tx(estado, tx, contexto, avisos, t_bloque):
    """Aplica una transacción YA verificada (firmas y permisos) al estado.

    Modifica `estado` y agrega a `avisos` lo que deba mostrarse.
    `t_bloque` es el sello de tiempo del bloque que la contiene.

    Anti-repetición: cada emisor no puede usar dos veces el mismo nonce. No se
    exige orden (una propuesta puede esperar la firma del Auditor mientras la
    Autoridad hace otras cosas), pero una transacción sólo vale durante
    `vigencia_tx` segundos: nadie puede guardarla y soltarla mucho después.
    """
    emisor = tx["emisor"]
    if tx["nonce"] in estado["nonces"].get(emisor, ()):
        raise ValueError("Nonce ya usado: transacción repetida")
    if tx["t"] > t_bloque + TOLERANCIA_RELOJ:
        raise ValueError("Transacción con fecha posterior a la del bloque")
    if t_bloque - tx["t"] > contexto["vigencia_tx"]:
        raise ValueError("Transacción vencida (pasó su vigencia sin entrar a un bloque)")
    tipo, datos, ident = tx["tipo"], tx["datos"], tx["concesion"]
    concesiones = estado["concesiones"]

    if tipo == "AnclarDocumento":
        estado["documentos"].append({"concesion": ident, "nombre": datos["nombre"],
                                     "sha256": datos["sha256"], "t": tx["t"]})
        _aviso(avisos, tx, "INFO", f"Documento anclado: {datos['nombre']}")

    elif tipo == "AsignarCuota":
        anterior = concesiones.get(ident)
        litros = datos["cuota_m3"] * 1000
        concesiones[ident] = {
            "cuota_l": litros,
            "saldo_l": litros,
            "periodo": datos["periodo"],
            "valvula": anterior["valvula"] if anterior else 0,
            "suspendida": anterior["suspendida"] if anterior else False,
            "alertas": anterior["alertas"] if anterior else [],
            "infracciones": anterior["infracciones"] if anterior else 0,
            # El «reloj» del heartbeat arranca cuando la cuota ENTRA a la cadena,
            # no cuando se propuso (la cofirma puede tardar).
            "ultimo_heartbeat": anterior["ultimo_heartbeat"] if anterior else t_bloque,
            "desconexion_reportada": anterior["desconexion_reportada"] if anterior else False,
            "aviso_90": False,
        }
        _aviso(avisos, tx, "INFO",
               f"Cuota asignada: {datos['cuota_m3']} m³ para {datos['periodo']}")

    else:
        concesion = concesiones.get(ident)
        if concesion is None:
            raise ValueError("La concesión no tiene cuota asignada")

        if tipo == "ValvulaAbierta":
            concesion["valvula"] = datos["apertura"]
            if concesion["suspendida"]:
                _infraccion(concesion, avisos, tx, "Apertura con la concesión suspendida")
            elif concesion["saldo_l"] == 0:
                _infraccion(concesion, avisos, tx, "Apertura con la cuota agotada")

        elif tipo == "ValvulaCerrada":
            concesion["valvula"] = 0

        elif tipo == "ConsumoRegistrado":
            litros = datos["litros"]
            if concesion["valvula"] == 0:
                _alerta(concesion, avisos, tx,
                        f"Caudal de {litros} L con la válvula cerrada")
            if concesion["suspendida"]:
                _infraccion(concesion, avisos, tx,
                            f"Extracción de {litros} L con la concesión suspendida")
            saldo_previo = concesion["saldo_l"]
            exceso = max(0, litros - saldo_previo)
            concesion["saldo_l"] = max(0, saldo_previo - litros)
            if exceso > 0:
                _infraccion(concesion, avisos, tx,
                            f"Extracción de {exceso} L por encima de la cuota")
            if saldo_previo > 0 and concesion["saldo_l"] == 0:
                concesion["aviso_90"] = True
                _aviso(avisos, tx, "AVISO", "Cuota agotada: saldo en 0 m³")
            elif (saldo_previo > 0 and not concesion["aviso_90"]
                    and concesion["saldo_l"] * 10 <= concesion["cuota_l"]):
                concesion["aviso_90"] = True
                _aviso(avisos, tx, "AVISO", "Aviso preventivo: se consumió el 90 % de la cuota")

        elif tipo == "SabotajeDetectado":
            _alerta(concesion, avisos, tx, f"Sabotaje detectado ({datos['causa']})")

        elif tipo == "Heartbeat":
            concesion["ultimo_heartbeat"] = max(concesion["ultimo_heartbeat"], tx["t"])
            concesion["desconexion_reportada"] = False

        elif tipo == "DesconexionSospechosa":
            # La cadena comprueba que de verdad falta el latido. El silencio se
            # mide con la hora del BLOQUE cuando es menor que la que declara el
            # Auditor: así no puede inventar una desconexión posfechando su
            # transacción. Además debe citar el último latido que consta.
            if datos["ultimo_heartbeat"] != concesion["ultimo_heartbeat"]:
                raise ValueError("El último heartbeat citado no es el que consta en la cadena")
            silencio = min(tx["t"], t_bloque) - concesion["ultimo_heartbeat"]
            if silencio <= contexto["intervalo_heartbeat"]:
                raise ValueError("Hay un heartbeat reciente: no hay desconexión")
            if concesion["desconexion_reportada"]:
                raise ValueError("Esa desconexión ya fue reportada")
            concesion["desconexion_reportada"] = True
            _alerta(concesion, avisos, tx,
                    f"Desconexión sospechosa: {silencio} s sin heartbeat")

        elif tipo == "Suspender":
            concesion["suspendida"] = True
            _aviso(avisos, tx, "AVISO", f"Concesión SUSPENDIDA: {datos['motivo']}")

        elif tipo == "Reactivar":
            concesion["suspendida"] = False
            concesion["alertas"] = []
            # Borrón y cuenta nueva también para la vigilancia del heartbeat.
            concesion["desconexion_reportada"] = False
            concesion["ultimo_heartbeat"] = max(concesion["ultimo_heartbeat"], t_bloque)
            _aviso(avisos, tx, "INFO", f"Concesión reactivada: {datos['motivo']}")

        else:
            raise ValueError(f"Tipo de transacción sin regla: {tipo}")

    estado["nonces"].setdefault(emisor, set()).add(tx["nonce"])


def resumen_concesion(concesion):
    """Datos de una concesión listos para mostrarse."""
    return {
        "estado": nombre_estado(concesion),
        "periodo": concesion["periodo"],
        "cuota_m3": concesion["cuota_l"] / 1000,
        "saldo_m3": concesion["saldo_l"] / 1000,
        "valvula": concesion["valvula"],
        "infracciones": concesion["infracciones"],
        "alertas": list(concesion["alertas"]),
        "ultimo_heartbeat": concesion["ultimo_heartbeat"],
        "desconexion_reportada": concesion["desconexion_reportada"],
    }
