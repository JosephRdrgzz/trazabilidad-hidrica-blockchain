"""Pruebas de regresión de la auditoría con IA.

Cada prueba reproduce un hallazgo (H1, H2, ...) y comprueba que la corrección
lo impide.
"""

import copy
import json
import socket
import tempfile
import time
import unittest
from pathlib import Path

from ecdsa.util import sigdecode_string, sigencode_string

from agua import bloques, cripto, reglas, reporte
from agua.cadena import Cadena, revisar_archivo
from agua.config import crear_contexto, guardar_json
from agua.nodo import Nodo
from agua.red import Conexion

from .ayudas import CONCESION, Reloj, crear_mundo, esperar, minar_bloque, puertos_libres, tx, tx_cuota
from .test_red import RedDePrueba


class PruebasCriptoYReglas(unittest.TestCase):
    def setUp(self):
        self.ctx, self.ll = crear_mundo()
        self.reloj = Reloj()
        self.estado = reglas.estado_inicial()

    def aplicar(self, t_, t_bloque=None):
        reglas.aplicar_tx(self.estado, t_, self.ctx, [], t_["t"] if t_bloque is None else t_bloque)

    def concesion(self):
        return self.estado["concesiones"][CONCESION]

    def test_h13_firma_maleable_se_rechaza(self):
        sk = self.ll["autoridad"]
        publica = cripto.publica_hex(sk)
        firma = bytes.fromhex(cripto.firmar(sk, b"mensaje"))
        r, s = sigdecode_string(firma, cripto.ORDEN)
        self.assertLessEqual(s, cripto.ORDEN // 2)                    # siempre canónica
        gemela = sigencode_string(r, cripto.ORDEN - s, cripto.ORDEN).hex()
        self.assertTrue(cripto.verificar_firma(publica, b"mensaje", firma.hex()))
        self.assertFalse(cripto.verificar_firma(publica, b"mensaje", gemela))

    def test_h21_nonces_no_se_repiten(self):
        nonces = set()
        anterior = 0
        for _ in range(2000):
            anterior = bloques.nonce_nuevo(anterior)
            nonces.add(anterior)
        self.assertEqual(len(nonces), 2000)
        self.assertLess(max(nonces), bloques.ENTERO_MAXIMO)

    def test_h5_la_cofirma_tardia_no_provoca_desconexion_falsa(self):
        cuota = tx_cuota(self.ctx, self.ll, self.reloj, 100)
        t_bloque = cuota["t"] + 100            # el Auditor tardó 100 s en cofirmar
        self.aplicar(cuota, t_bloque)
        self.assertEqual(self.concesion()["ultimo_heartbeat"], t_bloque)
        falsa = tx(self.ctx, self.ll, self.reloj, "DesconexionSospechosa",
                   {"ultimo_heartbeat": t_bloque}, "auditor", t=t_bloque + 1)
        with self.assertRaisesRegex(ValueError, "heartbeat reciente"):
            self.aplicar(falsa)

    def test_h6_el_auditor_no_puede_posfechar_una_desconexion(self):
        self.aplicar(tx_cuota(self.ctx, self.ll, self.reloj, 100))
        base = self.concesion()["ultimo_heartbeat"]
        posfechada = tx(self.ctx, self.ll, self.reloj, "DesconexionSospechosa",
                        {"ultimo_heartbeat": base}, "auditor", t=base + 31)
        with self.assertRaisesRegex(ValueError, "heartbeat reciente"):
            self.aplicar(posfechada, t_bloque=base + 1)      # el bloque dice que pasó 1 s
        inventada = tx(self.ctx, self.ll, self.reloj, "DesconexionSospechosa",
                       {"ultimo_heartbeat": 123456}, "auditor", t=base + 500)
        with self.assertRaisesRegex(ValueError, "no es el que consta"):
            self.aplicar(inventada)

    def test_h9_reactivar_reinicia_la_vigilancia(self):
        self.aplicar(tx_cuota(self.ctx, self.ll, self.reloj, 100))
        base = self.concesion()["ultimo_heartbeat"]
        self.aplicar(tx(self.ctx, self.ll, self.reloj, "DesconexionSospechosa",
                        {"ultimo_heartbeat": base}, "auditor", t=base + 100))
        reactivar = bloques.cofirmar_tx(
            tx(self.ctx, self.ll, self.reloj, "Reactivar", {"motivo": "ok"}, "autoridad",
               t=base + 200), self.ll["auditor"])
        self.aplicar(reactivar)
        self.assertEqual(reglas.nombre_estado(self.concesion()), "EN_REGLA_CERRADA")
        # Si vuelve a faltar el latido, se puede reportar otra vez.
        self.aplicar(tx(self.ctx, self.ll, self.reloj, "DesconexionSospechosa",
                        {"ultimo_heartbeat": base + 200}, "auditor", t=base + 700))
        self.assertEqual(reglas.nombre_estado(self.concesion()), "ALERTA_INTEGRIDAD")

    def test_h17_genesis_mal_formado_se_rechaza(self):
        bueno = self.ctx["genesis"]
        for cambio in ({"publica": "NO-ES-HEX"}, {"nombre": ""}, {"concesion": "<b>x</b>"}):
            malo = copy.deepcopy(bueno)
            malo["autorizados"][-1].update(cambio)
            with self.assertRaises(ValueError):
                crear_contexto(malo)


class PruebasArchivoYReporte(unittest.TestCase):
    def setUp(self):
        self.ctx, self.ll = crear_mundo()
        self.reloj = Reloj()
        self.cadena = Cadena(self.ctx)
        self.cadena.agregar(minar_bloque(self.ctx, self.ll, self.cadena.bloque_punta(),
                                         [tx_cuota(self.ctx, self.ll, self.reloj, 100)]))
        # Un bloque donde el ORDEN importa: abrir, cerrar y luego caudal (alerta).
        self.cadena.agregar(minar_bloque(self.ctx, self.ll, self.cadena.bloque_punta(), [
            tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 50}, "sensor_valvula"),
            tx(self.ctx, self.ll, self.reloj, "ValvulaCerrada", {}, "sensor_valvula"),
            tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado", {"litros": 500, "lpm": 5},
               "sensor_caudal"),
            tx(self.ctx, self.ll, self.reloj, "AnclarDocumento",
               {"nombre": "titulo.pdf", "sha256": "ab" * 32}, "autoridad")]))
        self.sk = self.ll["nodo-joseph"]

    def resellar(self, informe):
        """Lo que haría un falsificador que NO tiene la llave del nodo."""
        informe["sha256"] = reporte._sello(informe)
        return informe

    def test_h3_reporte_bueno_verifica(self):
        informe = reporte.generar(self.cadena, CONCESION, self.sk)
        self.assertEqual(reporte.verificar(informe, self.ctx), [])
        self.assertEqual(reporte.verificar(informe, self.ctx, self.cadena), [])
        self.assertEqual(len(informe["resumen"]["alertas"]), 1)

    def test_h3_reporte_sin_sello_o_sellado_por_un_extrano(self):
        sin_sello = reporte.generar(self.cadena, CONCESION)
        self.assertTrue(any("sellado" in p for p in reporte.verificar(sin_sello, self.ctx)))
        extrano = reporte.generar(self.cadena, CONCESION, cripto.generar_llave())
        self.assertTrue(any("sellado" in p for p in reporte.verificar(extrano, self.ctx)))
        de_sensor = reporte.generar(self.cadena, CONCESION, self.ll["sensor_caudal"])
        self.assertTrue(any("sellado" in p for p in reporte.verificar(de_sensor, self.ctx)))

    def test_h3_reordenar_eventos_del_mismo_bloque_no_pasa(self):
        informe = reporte.generar(self.cadena, CONCESION, self.sk)
        eventos = informe["eventos"]
        eventos[2], eventos[3] = eventos[3], eventos[2]          # consumo antes del cierre
        informe["resumen"]["alertas"] = []                       # «desaparece» la alerta
        self.resellar(informe)
        problemas = reporte.verificar(informe, self.ctx)
        self.assertTrue(any("orden de la cadena" in p for p in problemas))
        self.assertTrue(any("firma del sello" in p for p in problemas))
        # Tampoco cambiando las posiciones declaradas.
        eventos[2]["posicion"], eventos[3]["posicion"] = 1, 2
        self.resellar(informe)
        self.assertTrue(any("no ocupa la posición" in p
                            for p in reporte.verificar(informe, self.ctx)))

    def test_h3_omitir_o_editar_se_detecta_contra_la_cadena(self):
        omitido = reporte.generar(self.cadena, CONCESION)
        del omitido["eventos"][3]                                # se «pierde» el caudal
        omitido["resumen"]["alertas"] = []
        omitido["resumen"]["saldo_m3"] = 100.0
        omitido["resumen"]["estado"] = "EN_REGLA_CERRADA"
        firmado = self.resellar(omitido)
        firmado["sellado_por"] = cripto.publica_hex(self.sk)     # un nodo deshonesto lo firma
        firmado["firma_sello"] = cripto.firmar(self.sk, bytes.fromhex(firmado["sha256"]))
        self.assertEqual(reporte.verificar(firmado, self.ctx), [])          # límite declarado
        self.assertTrue(any("NO coincide" in p
                            for p in reporte.verificar(firmado, self.ctx, self.cadena)))
        editado = reporte.generar(self.cadena, CONCESION, self.sk)
        editado["documentos"][0]["nombre"] = "otro.pdf"
        self.assertTrue(reporte.verificar(self.resellar(editado), self.ctx))

    def test_h3_reporte_de_una_altura_anterior(self):
        viejo = reporte.generar(self.cadena, CONCESION, self.sk, hasta_idx=1)
        self.assertEqual(len(viejo["eventos"]), 1)
        self.assertEqual(reporte.verificar(viejo, self.ctx, self.cadena), [])

    def test_h7_verificar_archivo_usa_la_misma_validacion_que_el_arranque(self):
        self.ll["intruso"] = cripto.generar_llave()
        pirata = minar_bloque(self.ctx, self.ll, self.cadena.bloque_punta(),
                              [tx(self.ctx, self.ll, self.reloj, "ValvulaCerrada", {},
                                  "sensor_valvula")], nodo="intruso")
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "cadena.json"
            guardar_json(ruta, self.cadena.principal()[1:] + [pirata])
            problemas, cuantos = revisar_archivo(ruta, self.ctx)
            self.assertEqual(cuantos, 3)
            self.assertTrue(any("rechazaría este archivo" in p for p in problemas))
            # Un archivo recortado es válido por sí mismo, pero se informa su tamaño real.
            guardar_json(ruta, self.cadena.principal()[1:2])
            self.assertEqual(revisar_archivo(ruta, self.ctx), ([], 1))

    def test_h15_archivo_con_json_patologico(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "cadena.json"
            ruta.write_text("[" * 200_000, encoding="utf-8")
            with self.assertRaises(ValueError):
                Cadena(self.ctx).cargar(ruta)
            self.assertEqual(revisar_archivo(ruta, self.ctx)[0], ["El archivo no es JSON válido"])


class PruebasRedAuditoria(RedDePrueba):
    def conectar(self):
        sock = socket.create_connection(("127.0.0.1", self.red["vazquez"][1]), timeout=5)
        self.addCleanup(sock.close)
        return sock

    def enviar(self, sock, mensaje):
        sock.sendall((json.dumps(mensaje) + "\n").encode())

    def test_h2_un_impostor_no_puede_registrarse_como_nodo(self):
        self.nodos.pop("joseph").detener()
        self.assertTrue(esperar(lambda: "joseph" not in self.nodos["vazquez"].red.nombres_conectados()))
        sock = self.conectar()
        self.enviar(sock, {"tipo": "hola", "red": self.ctx["id_red"], "nombre": "joseph",
                           "reto": "aa" * 16})
        # Firma hecha con una llave que no es la de nodo-joseph.
        falsa = cripto.firmar(self.ll["sensor_caudal"], b"cualquier cosa")
        self.enviar(sock, {"tipo": "prueba", "firma": falsa})
        self.assertTrue(esperar(lambda: "sin poder probarlo" in self.texto("vazquez")))
        self.assertNotIn("joseph", self.nodos["vazquez"].red.nombres_conectados())

    def test_h12_quien_no_se_presenta_no_puede_mandar_mensajes(self):
        sock = self.conectar()
        self.enviar(sock, {"tipo": "pedir_cadena", "localizador": []})
        sock.settimeout(5)
        self.assertEqual(sock.recv(100), b"")               # el nodo cierra sin responder

    def test_h1_un_par_que_no_lee_no_congela_al_nodo(self):
        aqui, alla = socket.socketpair()
        self.addCleanup(alla.close)
        conexion = Conexion(aqui, saliente=True)
        self.addCleanup(conexion.cerrar)
        relleno = {"tipo": "tx", "relleno": "x" * 2000}
        inicio = time.time()
        for _ in range(3000):                # ~6 MB: mucho más que el búfer del socket
            conexion.enviar(relleno)
        self.assertLess(time.time() - inicio, 5)             # enviar() nunca se bloqueó
        # Y el nodo sigue atendiendo mientras un cliente no lee sus respuestas.
        sock = self.conectar()
        self.enviar(sock, {"tipo": "hola", "red": self.ctx["id_red"], "nombre": "mudo",
                           "cliente": True})
        for _ in range(300):
            self.enviar(sock, {"tipo": "pedir_estado"})
        self.asignar_cuota()
        self.assertEqual(self.nodos["vazquez"].resumen()["altura"], 1)

    def test_h11_transaccion_con_emisor_raro_se_rechaza_sin_cerrar(self):
        from agua.red import Cliente
        cliente = Cliente("127.0.0.1", self.red["vazquez"][1], self.ctx["id_red"], "prueba")
        self.addCleanup(cliente.cerrar)
        for basura in ({"emisor": []}, {"emisor": 5}, None, "texto", {"tipo": ["x"]}):
            respuesta = cliente.pedir({"tipo": "tx", "tx": basura})
            self.assertFalse(respuesta["aceptada"])
        self.assertIn("concesiones", cliente.pedir({"tipo": "pedir_estado"})["estado"])

    def test_h14_propuesta_vencida_no_se_acepta(self):
        vieja = tx(self.ctx, self.ll, self.reloj, "Suspender", {"motivo": "x"}, "autoridad",
                   t=int(time.time()) - 5 * 3600)
        aceptada, motivo = self.nodos["joseph"].recibir_tx(vieja)
        self.assertFalse(aceptada)
        self.assertIn("vencida", motivo)

    def test_h18_minar_ahora_sin_transacciones_no_queda_armado(self):
        nodo = self.nodos["joseph"]
        nodo.minar_auto = False
        nodo.minar_una_vez = True
        nodo.hay_trabajo.set()
        self.assertTrue(esperar(lambda: not nodo.minar_una_vez))

    def test_h8_un_error_de_disco_no_detiene_el_minado(self):
        self.asignar_cuota()
        nodo = self.nodos["joseph"]
        for otro in ("vazquez", "pinto"):
            self.nodos[otro].minar_auto = False
        original = nodo.cadena.guardar
        fallos = []

        def guardar_que_falla(ruta):
            fallos.append(1)
            raise PermissionError("disco bloqueado")

        nodo.cadena.guardar = guardar_que_falla
        nodo.recibir_tx(tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 9},
                           "sensor_valvula"))
        self.assertTrue(esperar(lambda: fallos and nodo.cadena.altura() == 2))
        self.assertIn("no se pudo guardar", self.texto("joseph"))
        nodo.cadena.guardar = original
        nodo.recibir_tx(tx(self.ctx, self.ll, self.reloj, "ValvulaCerrada", {}, "sensor_valvula"))
        self.assertTrue(esperar(lambda: nodo.cadena.altura() == 3))       # siguió minando
        self.assertTrue(esperar(lambda: self.misma_punta(3)))


class PruebasSincronizacionLarga(unittest.TestCase):
    def test_h4_particion_larga_converge(self):
        """Dos nodos con más de 50 bloques propios cada uno tras la bifurcación."""
        ctx, ll = crear_mundo(bits=6)
        reloj = Reloj()
        comun = minar_bloque(ctx, ll, bloques.bloque_genesis(ctx), [tx_cuota(ctx, ll, reloj, 100)])

        def rama(cuantos, nodo, primer_nonce):
            cadena = Cadena(ctx)
            cadena.agregar(comun)
            reloj_rama = Reloj()
            reloj_rama.nonce = primer_nonce
            for _ in range(cuantos):
                cadena.agregar(minar_bloque(ctx, ll, cadena.bloque_punta(), [
                    tx(ctx, ll, reloj_rama, "Heartbeat", {"energia": True}, "sensor_energia")],
                    nodo))
            return cadena

        corta, larga = rama(52, "nodo-joseph", 10_000), rama(60, "nodo-pinto", 20_000)
        with tempfile.TemporaryDirectory() as carpeta:
            base = Path(carpeta)
            corta.guardar(base / "datos" / "joseph" / "cadena.json")
            larga.guardar(base / "datos" / "pinto" / "cadena.json")
            puertos = puertos_libres(3)
            red = dict(zip(("joseph", "vazquez", "pinto"), (("127.0.0.1", p) for p in puertos)))
            a = Nodo(base, "joseph", ll["nodo-joseph"], ctx, red, avisar=lambda _: None,
                     escuchar_en="127.0.0.1")
            b = Nodo(base, "pinto", ll["nodo-pinto"], ctx, red, avisar=lambda _: None,
                     escuchar_en="127.0.0.1")
            for nodo in (a, b):
                nodo.minar_auto = False
            self.assertEqual((a.cadena.altura(), b.cadena.altura()), (53, 61))
            a.iniciar()
            b.iniciar()
            try:
                self.assertTrue(esperar(lambda: a.cadena.punta == larga.punta, segundos=30),
                                "el nodo con la cadena corta no adoptó la de más trabajo")
                self.assertEqual(b.cadena.punta, larga.punta)
            finally:
                a.detener()
                b.detener()


class PruebasSegundaAuditoria(unittest.TestCase):
    """A1: un solo minero no puede reescribir historia que ya es firme."""

    def setUp(self):
        self.ctx, self.ll = crear_mundo(bits=6)
        self.reloj = Reloj()
        self.genesis = bloques.bloque_genesis(self.ctx)

    def cadena_honesta(self):
        """Tres bloques: cuota de 10 m³, apertura y un consumo de 50 000 L (exceso)."""
        self.cuota = tx_cuota(self.ctx, self.ll, self.reloj, 10)
        self.apertura = tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 100},
                           "sensor_valvula")
        exceso = tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado",
                    {"litros": 50_000, "lpm": 3000}, "sensor_caudal")
        cadena = Cadena(self.ctx)
        for una in (self.cuota, self.apertura, exceso):
            self.assertEqual(cadena.agregar(minar_bloque(self.ctx, self.ll, cadena.bloque_punta(),
                                                         [una])), "punta")
        self.assertEqual(cadena.estado()["concesiones"][CONCESION]["infracciones"], 1)
        return cadena

    def rama_tramposa(self, cuantos_latidos=4):
        """Lo que minaría la Empresa sola: las mismas transacciones, SIN el exceso."""
        lista, padre = [], self.genesis
        latidos = [tx(self.ctx, self.ll, self.reloj, "Heartbeat", {"energia": True}, "sensor_energia")
                   for _ in range(cuantos_latidos)]
        for una in [self.cuota, self.apertura] + latidos:
            padre = minar_bloque(self.ctx, self.ll, padre, [una], "nodo-vazquez")
            lista.append(padre)
        return lista

    def envejecer(self, cadena, segundos):
        for h in cadena.recibido:
            cadena.recibido[h] -= segundos

    def test_a1_reescritura_de_historia_firme_se_rechaza(self):
        cadena = self.cadena_honesta()
        punta = cadena.punta
        self.envejecer(cadena, 3600)                      # la infracción ocurrió hace una hora
        resultados = [cadena.agregar(b) for b in self.rama_tramposa()]
        # Los dos primeros no alcanzan el trabajo de la cadena honesta. El
        # tercero empata (gana o pierde según su hash) y del cuarto en adelante
        # la superan: ninguno se adopta.
        self.assertEqual(resultados[:2], ["rama", "rama"])
        self.assertIn(resultados[2], ("rama", "reescritura"))
        self.assertEqual(resultados[3:], ["reescritura"] * 3)
        self.assertEqual(cadena.punta, punta)
        concesion = cadena.estado()["concesiones"][CONCESION]
        self.assertEqual((concesion["infracciones"], concesion["saldo_l"]), (1, 0))
        self.assertEqual((cadena.reescritura["bloques"], cadena.reescritura["desde"]), (3, 1))
        # La cadena honesta sigue creciendo con normalidad sobre su punta.
        cierre = tx(self.ctx, self.ll, self.reloj, "ValvulaCerrada", {}, "sensor_valvula")
        self.assertEqual(cadena.agregar(minar_bloque(self.ctx, self.ll, cadena.bloque_punta(),
                                                     [cierre])), "punta")

    def test_a1_una_bifurcacion_reciente_si_se_reorganiza(self):
        # La finalidad no rompe el consenso normal: lo reciente se sigue
        # resolviendo por trabajo acumulado, sin importar cuántos bloques sean.
        cadena = self.cadena_honesta()
        resultados = [cadena.agregar(b) for b in self.rama_tramposa()]
        self.assertEqual(resultados[3:], ["punta", "punta", "punta"])
        self.assertEqual(cadena.altura(), 6)

    def test_a1_basta_un_bloque_firme_para_rechazar(self):
        cadena = self.cadena_honesta()
        rama = self.rama_tramposa()
        # Sólo el bloque de la cuota es viejo; los otros dos son recientes.
        primero = cadena.principal()[1]["hash"]
        cadena.recibido[primero] -= cadena.segundos_firme + 5
        for bloque in rama:
            cadena.agregar(bloque)
        self.assertEqual(cadena.altura(), 3)
        # Una rama que respeta ese bloque (nace después de él) sí puede ganar.
        padre, respetuosa = cadena.principal()[1], []
        for _ in range(3):
            padre = minar_bloque(self.ctx, self.ll, padre, [tx(
                self.ctx, self.ll, self.reloj, "Heartbeat", {"energia": True}, "sensor_energia")],
                "nodo-pinto")
            respetuosa.append(cadena.agregar(padre))
        # El primero queda corto, el segundo empata y el tercero ya supera.
        self.assertEqual((respetuosa[0], respetuosa[-1]), ("rama", "punta"))
        self.assertEqual(cadena.altura(), 4)

    def test_a1_el_plazo_es_menor_que_la_vigencia_de_las_transacciones(self):
        # Así lo omitido en una reorganización permitida todavía puede minarse.
        cadena = Cadena(self.ctx)
        self.assertLess(cadena.segundos_firme, self.ctx["vigencia_tx"])
        corta = Cadena(dict(self.ctx, vigencia_tx=100))
        self.assertEqual(corta.segundos_firme, 50)

    def test_a1_lo_cargado_del_archivo_cuenta_desde_su_sello_de_tiempo(self):
        cadena = self.cadena_honesta()
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "cadena.json"
            cadena.guardar(ruta)
            otra = Cadena(self.ctx)
            self.assertEqual(otra.cargar(ruta), 3)
        for bloque in otra.principal()[1:]:
            self.assertEqual(otra.recibido[bloque["hash"]], bloque["t"])


class PruebasSegundaAuditoriaEnRed(RedDePrueba):
    def test_a1_el_nodo_avisa_y_conserva_su_cadena(self):
        self.asignar_cuota()
        self.assertTrue(esperar(self.sin_pendientes))
        nodo = self.nodos["pinto"]
        punta, altura = nodo.cadena.punta, nodo.cadena.altura()
        with nodo.candado:
            for h in nodo.cadena.recibido:
                nodo.cadena.recibido[h] -= 3600
        # Otro minero autorizado propone una historia distinta desde el génesis.
        padre = bloques.bloque_genesis(self.ctx)
        for _ in range(altura + 2):
            padre = minar_bloque(self.ctx, self.ll, padre, [tx(
                self.ctx, self.ll, self.reloj, "AnclarDocumento",
                {"nombre": "otro.pdf", "sha256": "ab" * 32}, "autoridad")], "nodo-vazquez")
            ultimo = nodo._aceptar_bloque(padre, de="vazquez")
        self.assertEqual(ultimo, "reescritura")
        self.assertEqual(nodo.cadena.punta, punta)
        registro = self.texto("pinto")
        self.assertEqual(registro.count("[REESCRITURA RECHAZADA]"), 1)      # sin repetirse
        self.assertIn("borra su carpeta de datos", registro)
        self.assertIn(CONCESION, nodo.cadena.estado()["concesiones"])       # la cuota sigue


if __name__ == "__main__":
    unittest.main()
