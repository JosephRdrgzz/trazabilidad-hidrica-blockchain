"""Consola del nodo: comandos para operar y para la demostración.

Qué responde: ¿cómo usa cada integrante su nodo? Escribe «ayuda» dentro.

Las llaves de Autoridad y Auditor se abren sólo cuando un comando las
necesita, pidiendo la contraseña en ese momento.
"""

import json
import time
from pathlib import Path

from . import bloques, cadena as modulo_cadena, cripto, llaves, reporte
from .config import cargar_json, guardar_json, nombre_de

AYUDA = """Consulta
  estado                      concesiones, saldo, alertas y red
  cadena [N]                  últimos N bloques (10 si se omite)
  bloque N                    contenido del bloque N
  espera                      transacciones en espera y propuestas
  pares                       nodos conectados
Autoridad (pide la contraseña del keystore «autoridad»)
  asignar-cuota CONC M3 [PERIODO]   propone una cuota (falta la cofirma)
  suspender CONC MOTIVO...          propone suspender
  reactivar CONC MOTIVO...          propone reactivar (limpia alertas)
  anclar CONC ARCHIVO               registra el SHA-256 de un documento
Auditor (pide la contraseña del keystore «auditor»)
  propuestas                  acciones críticas que esperan su firma
  cofirmar ID                 agrega la firma del Auditor (bastan los primeros caracteres)
  vigilar                     reporta automáticamente la falta de heartbeat
Verificación y demostración
  verificar                   revisa el archivo local de la cadena, bloque por bloque
  alterar-bloque N            ALTERA el bloque N en el archivo local (para la demo)
  verificar-documento ARCHIVO compara un archivo contra los hashes anclados
  reporte CONC ARCHIVO        exporta el reporte de cumplimiento verificable
  verificar-reporte ARCHIVO   verifica un reporte (también contra esta cadena)
  minar si|no                 activa o detiene el minado automático
  minar ahora                 mina un solo bloque
  aislar / reconectar         corta o restablece la red de este nodo (bifurcación)
  reiniciar-cadena            (sólo red de demostración) todos los nodos vuelven al génesis
  ayuda, salir"""


class Consola:
    def __init__(self, nodo, base):
        self.nodo = nodo
        self.base = Path(base)
        self.abiertas = {}          # nombre del keystore -> llave ya abierta

    def _llave(self, nombre):
        if nombre not in self.abiertas:
            ruta = llaves.ruta_keystore(self.base, nombre)
            contrasena = llaves.pedir_contrasena(f"Contraseña del keystore «{nombre}»: ")
            self.abiertas[nombre] = llaves.abrir_keystore(ruta, contrasena)
        return self.abiertas[nombre]

    def _enviar(self, tipo, concesion, datos, llave):
        tx = bloques.crear_tx(self.nodo.contexto, tipo, concesion, datos, self._llave(llave),
                              nonce=self.nodo.nonce())
        aceptada, motivo = self.nodo.recibir_tx(tx)
        print(f"  {'ok' if aceptada else 'RECHAZADA'}: {motivo} (id {bloques.id_tx(tx)[:10]})")

    # ------------------------------------------------------------ comandos

    def ejecutar(self, linea):
        """Ejecuta un comando. Devuelve False cuando hay que salir."""
        partes = linea.split()
        if not partes:
            return True
        orden, a = partes[0].lower(), partes[1:]
        nodo = self.nodo
        if orden == "salir":
            return False
        if orden == "ayuda":
            print(AYUDA)
        elif orden == "estado":
            self._estado()
        elif orden == "cadena":
            cuantos = max(1, int(a[0])) if a else 10
            with nodo.candado:
                principal = nodo.cadena.principal()
            for b in principal[-cuantos:]:
                print(f"  {b['idx']:>4}  {b['hash'][:16]}…  <- {b['hash_anterior'][:10]}…  "
                      f"{nombre_de(nodo.contexto, b['minero']):<14} {len(b['txs'])} tx")
            print(f"  Punta: {nodo.cadena.punta}")
        elif orden == "bloque":
            with nodo.candado:
                principal = nodo.cadena.principal()
            n = int(a[0])
            if not 0 <= n < len(principal):
                raise ValueError("No existe ese bloque")
            print(json.dumps(principal[n], indent=1, ensure_ascii=False))
        elif orden == "espera":
            with nodo.candado:
                for ident, tx in nodo.espera.items():
                    print(f"  en espera  {ident[:10]}  {tx['tipo']} {tx['concesion']}")
                for ident, tx in nodo.propuestas.items():
                    print(f"  propuesta  {ident[:10]}  {tx['tipo']} {tx['concesion']} {tx['datos']}")
                if not nodo.espera and not nodo.propuestas:
                    print("  (nada en espera)")
        elif orden == "pares":
            print("  Conectados:", ", ".join(nodo.red.nombres_conectados()) or "(ninguno)")
        elif orden == "asignar-cuota":
            periodo = a[2] if len(a) > 2 else time.strftime("%Y-%m")
            self._enviar("AsignarCuota", a[0], {"cuota_m3": int(a[1]), "periodo": periodo},
                         "autoridad")
        elif orden in ("suspender", "reactivar"):
            if len(a) < 2:
                raise ValueError("Falta el motivo")
            tipo = "Suspender" if orden == "suspender" else "Reactivar"
            self._enviar(tipo, a[0], {"motivo": " ".join(a[1:])}, "autoridad")
        elif orden == "anclar":
            ruta = Path(" ".join(a[1:]))
            resumen = cripto.sha256_hex(ruta.read_bytes())
            print(f"  SHA-256 de {ruta.name}: {resumen}")
            self._enviar("AnclarDocumento", a[0], {"nombre": ruta.name, "sha256": resumen},
                         "autoridad")
        elif orden == "propuestas":
            with nodo.candado:
                for ident, tx in nodo.propuestas.items():
                    print(f"  {ident[:10]}  {tx['tipo']} {tx['concesion']} {tx['datos']} "
                          f"(propone {nombre_de(nodo.contexto, tx['emisor'])})")
                if not nodo.propuestas:
                    print("  (no hay propuestas pendientes)")
        elif orden == "cofirmar":
            aceptada, motivo = nodo.cofirmar(a[0], self._llave("auditor"))
            print(f"  {'ok' if aceptada else 'RECHAZADA'}: {motivo}")
        elif orden == "vigilar":
            nodo.activar_vigilancia(self._llave("auditor"))
            print("  Vigilancia de heartbeat activada.")
        elif orden == "verificar":
            self._verificar()
        elif orden == "alterar-bloque":
            self._alterar(int(a[0]))
        elif orden == "verificar-documento":
            self._verificar_documento(Path(" ".join(a)))
        elif orden == "reporte":
            with nodo.candado:
                contenido = reporte.generar(nodo.cadena, a[0], nodo.sk)
            guardar_json(Path(a[1]), contenido)
            print(f"  Reporte con {len(contenido['eventos'])} eventos guardado en {a[1]}")
            print(f"  SHA-256 del reporte: {contenido['sha256']} (sellado con la firma de este nodo)")
        elif orden == "verificar-reporte":
            with nodo.candado:
                problemas = reporte.verificar(cargar_json(Path(a[0])), nodo.contexto, nodo.cadena)
            imprimir_problemas(problemas, REPORTE_BIEN + " Además coincide con la cadena "
                               "de este nodo.")
        elif orden == "minar":
            if a[0] == "ahora":
                with nodo.candado:
                    hay = bool(nodo.espera)
                    nodo.minar_una_vez = hay
                if not hay:
                    print("  No hay transacciones en espera: no se mina nada.")
                nodo.hay_trabajo.set()
            else:
                nodo.minar_auto = a[0] == "si"
                nodo.hay_trabajo.set()
            print(f"  Minado automático: {'sí' if nodo.minar_auto else 'no'}")
        elif orden == "reiniciar-cadena":
            nodo.reiniciar_cadena()
            print("  Cadena reiniciada: todos los nodos conectados vuelven al bloque génesis.")
        elif orden == "aislar":
            nodo.red.aislar(True)
            print("  Nodo AISLADO: no envía ni recibe nada de los pares.")
        elif orden == "reconectar":
            nodo.red.aislar(False)
            print("  Reconectando con los pares...")
        else:
            print("Comando desconocido. Escribe «ayuda».")
        return True

    def _estado(self):
        r = self.nodo.resumen()
        print(f"  Nodo {r['nodo']} | altura {r['altura']} | punta {r['punta'][:16]}… | "
              f"pares: {', '.join(r['pares']) or 'ninguno'}"
              f"{' | AISLADO' if r['aislado'] else ''} | en espera: {r['en_espera']}")
        if not r["concesiones"]:
            print("  (todavía no hay concesiones con cuota)")
        for ident, c in r["concesiones"].items():
            print(f"  {ident}: {c['estado']} | saldo {c['saldo_m3']:.1f} de {c['cuota_m3']:.0f} m³ "
                  f"({c['periodo']}) | válvula {c['valvula']} % | infracciones {c['infracciones']}")
            for alerta in c["alertas"]:
                print(f"      ALERTA: {alerta}")
        for d in r["documentos"]:
            print(f"  Documento anclado ({d['concesion']}): {d['nombre']} {d['sha256'][:16]}…")
        for p in r["propuestas"]:
            print(f"  Propuesta pendiente {p['id'][:10]}: {p['tipo']} {p['concesion']} {p['datos']}")

    def _verificar(self):
        with self.nodo.candado:
            problemas, en_archivo = modulo_cadena.revisar_archivo(self.nodo.ruta_cadena,
                                                                  self.nodo.contexto)
            altura = self.nodo.cadena.altura()
        if not problemas and en_archivo != altura:
            problemas.append(f"El archivo tiene {en_archivo} bloques y el nodo tiene {altura} "
                             "en memoria (archivo recortado o desactualizado)")
        imprimir_problemas(problemas, f"Archivo local íntegro: {en_archivo} bloques con hash, "
                           "raíz de Merkle, firmas, prueba de trabajo, enlaces y reglas correctos.")

    def _alterar(self, n):
        """Edita el archivo local SIN recalcular nada, como haría un atacante."""
        with self.nodo.candado:
            lista = cargar_json(self.nodo.ruta_cadena)
            if not 1 <= n <= len(lista):
                raise ValueError("No existe ese bloque en el archivo")
            tx = lista[n - 1]["txs"][0]
            if tx["tipo"] == "ConsumoRegistrado":
                antes = tx["datos"]["litros"]
                tx["datos"]["litros"] = 1
                cambio = f"litros {antes} -> 1"
            else:
                tx["t"] += 1
                cambio = "sello de tiempo +1 s"
            guardar_json(self.nodo.ruta_cadena, lista)
        print(f"  Bloque {n} alterado en el archivo local ({tx['tipo']}: {cambio}).")
        print("  Ejecuta «verificar» ahora (el siguiente bloque que llegue reescribe el archivo "
              "con la copia buena). Al reiniciar, el nodo rechazará este archivo.")

    def _verificar_documento(self, ruta):
        resumen = cripto.sha256_hex(ruta.read_bytes())
        print(f"  SHA-256 de {ruta.name}: {resumen}")
        with self.nodo.candado:
            anclados = [d for d in self.nodo.cadena.estado()["documentos"]
                        if d["sha256"] == resumen]
        if anclados:
            for d in anclados:
                fecha = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d["t"]))
                print(f"  COINCIDE con «{d['nombre']}» anclado para {d['concesion']} el {fecha}")
        else:
            print("  NO coincide con ningún documento anclado (fue modificado o nunca se ancló)")


REPORTE_BIEN = ("El reporte verifica: sello, firmas, posiciones de Merkle, bloques y "
                "resumen son correctos.")


def imprimir_problemas(problemas, mensaje_bien):
    if problemas:
        print(f"  SE ENCONTRARON {len(problemas)} PROBLEMA(S):")
        for problema in problemas:
            print(f"   - {problema}")
    else:
        print(f"  {mensaje_bien}")


def ciclo(nodo, base):
    consola = Consola(nodo, base)
    print("Escribe «ayuda» para ver los comandos.")
    while True:
        try:
            linea = input()
        except (EOFError, KeyboardInterrupt):
            break
        try:
            if not consola.ejecutar(linea):
                break
        except IndexError:
            print("  No se pudo: falta un argumento (escribe «ayuda»)")
        except (ValueError, OSError) as error:
            print(f"  No se pudo: {error}")
        except (EOFError, KeyboardInterrupt):
            print("\n  Comando cancelado.")
        except Exception as error:      # un comando con datos raros no debe apagar el nodo
            print(f"  No se pudo ({type(error).__name__}): {error}")
