"""La cadena de bloques de un nodo: validación, bifurcaciones y archivo local.

Qué responde: ¿acepto este bloque?, ¿cuál es la cadena principal?, ¿mi copia
en disco está intacta?

Consenso (consenso_blockchain.pdf §2.1): se sigue la cadena con MAYOR TRABAJO
ACUMULADO. A igual trabajo gana el bloque de hash menor (desempate que todos
los nodos resuelven igual).

Persistencia: un archivo JSON con la cadena principal. No hay base de datos,
y el saldo/estado no se guardan: se recalculan recorriendo los bloques.
"""

import copy
import time
from pathlib import Path

from . import bloques, cripto, reglas
from .config import cargar_json, guardar_json


ESTADOS_EN_MEMORIA = 30      # bloques recientes cuyo estado se conserva calculado


class Cadena:
    def __init__(self, contexto):
        self.contexto = contexto
        genesis = bloques.bloque_genesis(contexto)
        self.genesis = genesis
        self.bloques = {genesis["hash"]: genesis}        # hash -> bloque (todas las ramas)
        self.trabajo = {genesis["hash"]: 0}              # hash -> trabajo acumulado
        self.estados = {genesis["hash"]: reglas.estado_inicial()}
        self.avisos = {genesis["hash"]: []}              # hash -> avisos de ese bloque
        self.punta = genesis["hash"]
        self.desde = 0      # (modo demo) hora del último reinicio: no valen bloques anteriores

    # ------------------------------------------------------------ consultas

    def bloque_punta(self):
        return self.bloques[self.punta]

    def altura(self):
        return self.bloque_punta()["idx"]

    def estado(self):
        """Estado de las concesiones según la cadena principal."""
        return self.estados[self.punta]

    def principal(self):
        """Lista de bloques de la cadena principal, del génesis a la punta."""
        lista = []
        actual = self.bloque_punta()
        while True:
            lista.append(actual)
            if actual["idx"] == 0:
                break
            actual = self.bloques[actual["hash_anterior"]]
        lista.reverse()
        return lista

    def estado_tras(self, hash_bloque):
        """Estado de las concesiones justo después del bloque dado."""
        return self._estado_de(hash_bloque)

    def avisos_recientes(self, cuantos=15, principal=None):
        resultado = []
        for bloque in reversed(principal or self.principal()):
            for aviso in reversed(self.avisos[bloque["hash"]]):
                resultado.append(dict(aviso, bloque=bloque["idx"]))
                if len(resultado) >= cuantos:
                    return resultado
        return resultado

    # ------------------------------------------------------------ agregar

    def agregar(self, bloque):
        """Valida un bloque y lo incorpora.

        Devuelve:
          "duplicado"  ya lo tenía
          "huerfano"   no conozco a su padre (hay que pedir los que faltan)
          "rama"       válido, pero quedó en una rama con menos trabajo
          "punta"      válido y ahora es la punta de la cadena principal
        Lanza ValueError si el bloque es inválido.
        """
        if not isinstance(bloque, dict) or not isinstance(bloque.get("hash"), str):
            raise ValueError("Bloque mal formado")
        if bloque["hash"] in self.bloques:
            return "duplicado"
        bloques.validar_bloque(bloque, self.contexto)

        padre = self.bloques.get(bloque["hash_anterior"])
        if padre is None:
            return "huerfano"
        if bloque["idx"] != padre["idx"] + 1:
            raise ValueError("El número de bloque no sigue al de su padre")
        if bloque["t"] < padre["t"]:
            raise ValueError("El bloque es más antiguo que su padre")
        if bloque["t"] > time.time() + reglas.TOLERANCIA_RELOJ:
            raise ValueError("El bloque viene del futuro")
        if bloque["t"] < self.desde:
            raise ValueError("El bloque es anterior al último reinicio de la demo")

        # Reglas del caso de uso sobre una COPIA del estado del padre.
        estado = self._estado_de(padre["hash"])
        avisos = []
        for tx in bloque["txs"]:
            reglas.aplicar_tx(estado, tx, self.contexto, avisos, bloque["t"])

        self.bloques[bloque["hash"]] = bloque
        self.trabajo[bloque["hash"]] = self.trabajo[padre["hash"]] + bloques.trabajo(bloque)
        self.estados[bloque["hash"]] = estado
        self.avisos[bloque["hash"]] = avisos

        # Regla de elección: gana la cadena con MÁS TRABAJO ACUMULADO.
        # Empate (dos nodos minaron a la vez la misma altura): gana el hash
        # menor. El curso menciona «conservar la primera recibida», pero eso
        # supone que siguen llegando bloques que desempatan; aquí sólo se mina
        # cuando hay eventos, así que hace falta un desempate que los tres
        # nodos resuelvan igual de inmediato.
        nuevo, actual = self.trabajo[bloque["hash"]], self.trabajo[self.punta]
        if nuevo > actual or (nuevo == actual and bloque["hash"] < self.punta):
            self.punta = bloque["hash"]
            self._olvidar_estados_viejos()
            return "punta"
        return "rama"

    def _estado_de(self, hash_bloque):
        """Copia del estado tras el bloque dado.

        Sólo se guardan en memoria los estados recientes; uno más viejo se
        recalcula recorriendo los bloques desde el último estado guardado
        (el del génesis nunca se borra).
        """
        camino = []
        actual = hash_bloque
        while actual not in self.estados:
            camino.append(self.bloques[actual])
            actual = self.bloques[actual]["hash_anterior"]
        estado = copy.deepcopy(self.estados[actual])
        for bloque in reversed(camino):
            for tx in bloque["txs"]:
                reglas.aplicar_tx(estado, tx, self.contexto, [], bloque["t"])
        return estado

    def _olvidar_estados_viejos(self):
        limite = self.altura() - ESTADOS_EN_MEMORIA
        for h in [h for h in self.estados if 0 < self.bloques[h]["idx"] < limite]:
            del self.estados[h]

    # ------------------------------------------------------------ sincronización

    def localizador(self):
        """Hashes de mi cadena principal, de la punta hacia atrás.

        Sirve para que otro nodo encuentre el último bloque que tenemos en
        común, aunque estemos en ramas distintas.
        """
        principal = self.principal()
        hashes = []
        indice = len(principal) - 1
        paso = 1
        while indice > 0:
            hashes.append(principal[indice]["hash"])
            if len(hashes) >= 10:
                paso *= 2
            indice -= paso
        hashes.append(principal[0]["hash"])
        return hashes

    def despues_de(self, localizador, limite=100):
        """Bloques de mi cadena principal posteriores al primer hash común."""
        principal = self.principal()
        posiciones = {bloque["hash"]: i for i, bloque in enumerate(principal)}
        comun = 0
        if isinstance(localizador, list):
            for h in localizador:
                if isinstance(h, str) and h in posiciones:
                    comun = posiciones[h]
                    break
        return principal[comun + 1: comun + 1 + limite]

    # ------------------------------------------------------------ archivo

    def guardar(self, ruta):
        guardar_json(ruta, self.principal()[1:])

    def cargar(self, ruta):
        """Lee la cadena del archivo y la VALIDA COMPLETA antes de usarla.

        Devuelve el número de bloques cargados. Lanza ValueError si el archivo
        está alterado; en ese caso el nodo no lo usa.
        """
        ruta = Path(ruta)
        if not ruta.exists():
            return 0
        try:
            lista = cargar_json(ruta)
        except ValueError:
            raise ValueError("El archivo de la cadena no es JSON válido") from None
        if not isinstance(lista, list):
            raise ValueError("El archivo de la cadena no es una lista de bloques")
        for numero, bloque in enumerate(lista, start=1):
            try:
                resultado = self.agregar(bloque)
            except ValueError as error:
                raise ValueError(f"Bloque {numero} inválido: {error}") from None
            if resultado != "punta":
                raise ValueError(f"Bloque {numero} no continúa la cadena ({resultado})")
        return len(lista)


def revisar_archivo(ruta, contexto):
    """Auditoría de un archivo de cadena: lista TODOS los problemas que tenga.

    Devuelve (problemas, número de bloques del archivo). A diferencia de
    `Cadena.cargar` (que se detiene en el primer error), aquí cada
    comprobación es independiente, para poder mostrar qué se rompe cuando
    alguien altera un bloque: su hash, su raíz de Merkle, alguna firma y el
    enlace del bloque siguiente.
    """
    ruta = Path(ruta)
    if not ruta.exists():
        return ["No existe el archivo de la cadena"], 0
    try:
        lista = cargar_json(ruta)
    except ValueError:
        return ["El archivo no es JSON válido"], 0
    if not isinstance(lista, list):
        return ["El archivo no es una lista de bloques"], 0
    problemas = []
    anterior = bloques.bloque_genesis(contexto)
    for bloque in lista:
        if not isinstance(bloque, dict) or set(bloque) != bloques.CAMPOS_BLOQUE:
            problemas.append("Hay un bloque sin los campos esperados")
            break
        n = bloque["idx"]
        try:
            if bloque["hash"] != bloques.hash_bloque(bloque):
                problemas.append(f"Bloque {n}: el hash no corresponde al encabezado")
            ids = []
            for tx in bloque["txs"]:
                ids.append(bloques.id_tx(tx))
                try:
                    bloques.verificar_tx(tx, contexto)
                except ValueError as error:
                    problemas.append(f"Bloque {n}: transacción {ids[-1][:10]}…: {error}")
            if bloque["raiz_merkle"] != cripto.raiz_merkle(ids):
                problemas.append(f"Bloque {n}: la raíz de Merkle no corresponde a sus transacciones")
            if not cripto.verificar_firma(bloque["minero"], bytes.fromhex(bloque["hash"]),
                                          bloque["firma"]):
                problemas.append(f"Bloque {n}: firma del minero inválida")
            if int(bloque["hash"], 16) > contexto["objetivo"]:
                problemas.append(f"Bloque {n}: prueba de trabajo insuficiente")
            if bloque["hash_anterior"] != anterior["hash"]:
                problemas.append(f"Bloque {n}: no enlaza con el bloque anterior (cadena rota)")
        except (KeyError, TypeError, ValueError, AttributeError):
            problemas.append(f"Bloque {n}: contenido mal formado")
        anterior = bloque
    # Además, la misma validación completa que hace el nodo al arrancar
    # (minero autorizado, números consecutivos, fechas, reglas de la concesión).
    try:
        Cadena(contexto).cargar(ruta)
    except ValueError as error:
        problemas.append(f"El nodo rechazaría este archivo al arrancar: {error}")
    return problemas, len(lista)
