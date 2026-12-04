"""Pruebas de red con tres nodos reales en 127.0.0.1 (sockets TCP de verdad).

Cubren los criterios 4 (consenso y bifurcaciones), 5 (distribución y
sincronización) y 7 (caso de uso de principio a fin con el simulador).
"""

import copy
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from agua import bloques, reglas, reporte
from agua.config import guardar_json
from agua.nodo import Nodo
from agua.red import Cliente
from agua.simulador import Simulador

from .ayudas import (CONCESION, NODOS, SENSORES, Reloj, crear_mundo, esperar, minar_bloque,
                     puertos_libres, tx, tx_cuota)


class RedDePrueba(unittest.TestCase):
    bits = 10
    intervalo_heartbeat = 30
    demo = False

    def setUp(self):
        self.ctx, self.ll = crear_mundo(self.bits, self.intervalo_heartbeat, self.demo)
        self.reloj = Reloj()
        self.carpeta = Path(tempfile.mkdtemp(prefix="agua-pruebas-"))
        puertos = puertos_libres(3)
        self.red = {nombre: ("127.0.0.1", puerto) for nombre, puerto in zip(NODOS, puertos)}
        self.bitacoras = {nombre: [] for nombre in NODOS}
        self.nodos = {}
        for nombre in NODOS:
            self.arrancar(nombre)
        self.assertTrue(esperar(self.todos_conectados), "los nodos no se conectaron")

    def tearDown(self):
        for nodo in self.nodos.values():
            nodo.detener()
        shutil.rmtree(self.carpeta, ignore_errors=True)

    def arrancar(self, nombre):
        nodo = Nodo(self.carpeta, nombre, self.ll[f"nodo-{nombre}"], self.ctx, self.red,
                    avisar=self.bitacoras[nombre].append, escuchar_en="127.0.0.1")
        nodo.iniciar()
        self.nodos[nombre] = nodo
        return nodo

    def todos_conectados(self):
        return all(len(n.red.nombres_conectados()) == len(self.nodos) - 1
                   for n in self.nodos.values())

    def misma_punta(self, altura_minima=1):
        puntas = {n.cadena.punta for n in self.nodos.values()}
        return len(puntas) == 1 and all(n.cadena.altura() >= altura_minima
                                        for n in self.nodos.values())

    def sin_pendientes(self):
        return self.misma_punta() and all(not n.espera for n in self.nodos.values())

    def asignar_cuota(self, m3=1000):
        """Flujo real: la Autoridad propone en su nodo y el Auditor cofirma en el suyo."""
        propuesta = tx(self.ctx, self.ll, self.reloj, "AsignarCuota",
                       {"cuota_m3": m3, "periodo": "2026-12"}, "autoridad")
        aceptada, motivo = self.nodos["joseph"].recibir_tx(propuesta)
        self.assertTrue(aceptada, motivo)
        ident = bloques.id_tx(propuesta)
        self.assertTrue(esperar(lambda: ident in self.nodos["pinto"].propuestas),
                        "la propuesta no llegó al nodo del Auditor")
        aceptada, motivo = self.nodos["pinto"].cofirmar(ident[:12], self.ll["auditor"])
        self.assertTrue(aceptada, motivo)
        self.assertTrue(esperar(lambda: all(CONCESION in n.cadena.estado()["concesiones"]
                                            for n in self.nodos.values())),
                        "la cuota no quedó en la cadena de los tres nodos")

    def texto(self, nombre):
        return "\n".join(self.bitacoras[nombre])


class PruebasAvisosDeRed(unittest.TestCase):
    def test_un_nodo_solo_dice_con_quien_no_pudo_conectar_y_por_que(self):
        ctx, ll = crear_mundo(10)
        carpeta = Path(tempfile.mkdtemp(prefix="agua-pruebas-"))
        self.addCleanup(shutil.rmtree, carpeta, True)
        red = {nombre: ("127.0.0.1", puerto) for nombre, puerto in zip(NODOS, puertos_libres(3))}
        bitacora = []
        nodo = Nodo(carpeta, "pinto", ll["nodo-pinto"], ctx, red, avisar=bitacora.append,
                    escuchar_en="127.0.0.1")
        nodo.iniciar()
        self.addCleanup(nodo.detener)
        self.assertTrue(esperar(lambda: sum("sin conexión con" in l for l in bitacora) == 2))
        texto = "\n".join(bitacora)
        # Al arrancar dice a qué direcciones va a llamar.
        self.assertIn(f"joseph en 127.0.0.1:{red['joseph'][1]}", texto)
        self.assertIn(f"sin conexión con vazquez (127.0.0.1:{red['vazquez'][1]})", texto)
        # El motivo depende del sistema: Linux y macOS rechazan al instante un
        # puerto cerrado; Windows tarda y puede verse como falta de respuesta.
        self.assertTrue("su nodo no está escuchando" in texto or "no responde" in texto, texto)
        time.sleep(8)                      # más reintentos: no repite el aviso
        self.assertEqual(sum("sin conexión con" in l for l in bitacora), 2)

    def test_b5_al_detener_un_nodo_su_puerto_queda_libre(self):
        # En Linux, cerrar el socket que escucha no bastaba: el hilo en
        # accept() lo mantenía vivo y volver a arrancar daba «Address in use».
        ctx, ll = crear_mundo(10)
        carpeta = Path(tempfile.mkdtemp(prefix="agua-pruebas-"))
        self.addCleanup(shutil.rmtree, carpeta, True)
        red = {nombre: ("127.0.0.1", puerto) for nombre, puerto in zip(NODOS, puertos_libres(3))}
        for _ in range(3):
            nodo = Nodo(carpeta, "pinto", ll["nodo-pinto"], ctx, red, avisar=lambda _: None,
                        escuchar_en="127.0.0.1")
            nodo.iniciar()                 # la segunda y la tercera vez, en el mismo puerto
            time.sleep(0.3)
            nodo.detener()

    def test_motivos_de_conexion(self):
        from agua.red import motivo_de_conexion
        import socket
        self.assertIn("no responde", motivo_de_conexion(socket.timeout()))
        self.assertIn("no responde", motivo_de_conexion(TimeoutError()))
        self.assertIn("no está escuchando", motivo_de_conexion(ConnectionRefusedError()))
        self.assertIn("no es válida", motivo_de_conexion(socket.gaierror()))
        self.assertIn("inalcanzable", motivo_de_conexion(OSError("red inalcanzable")))


class PruebasRed(RedDePrueba):
    def test_replicacion_en_tres_nodos(self):
        self.asignar_cuota()
        # Sin la cofirma no habría entrado: mientras fue propuesta no estaba en espera.
        self.nodos["vazquez"].recibir_tx(
            tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 60}, "sensor_valvula"))
        self.nodos["vazquez"].recibir_tx(
            tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado", {"litros": 250_000, "lpm": 9},
               "sensor_caudal"))
        self.assertTrue(esperar(lambda: self.sin_pendientes() and all(
            n.cadena.estado()["concesiones"][CONCESION]["saldo_l"] == 750_000
            for n in self.nodos.values())))
        estados = [n.cadena.estado() for n in self.nodos.values()]
        self.assertEqual(estados[0], estados[1])
        self.assertEqual(estados[1], estados[2])
        # Cada nodo guardó su propia copia en su archivo JSON.
        for nombre in NODOS:
            self.assertTrue((self.carpeta / "datos" / nombre / "cadena.json").exists())

    def test_transaccion_invalida_no_se_propaga(self):
        self.asignar_cuota()
        mala = tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado", {"litros": 9_000, "lpm": 9},
                  "sensor_caudal")
        mala["datos"]["litros"] = 1
        aceptada, motivo = self.nodos["vazquez"].recibir_tx(mala)
        self.assertFalse(aceptada)
        self.assertIn("Firma del emisor inválida", motivo)
        time.sleep(0.5)
        self.assertTrue(all(not n.espera for n in self.nodos.values()))
        self.assertIn("[RECHAZADA]", self.texto("vazquez"))

    def test_nodo_apagado_se_pone_al_dia(self):
        self.asignar_cuota()
        self.nodos.pop("pinto").detener()
        for litros in (10_000, 20_000, 30_000):
            self.nodos["joseph"].recibir_tx(
                tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado", {"litros": litros, "lpm": 9},
                   "sensor_caudal"))
            esperar(lambda: not self.nodos["joseph"].espera)
        self.assertTrue(esperar(self.sin_pendientes))
        altura = self.nodos["joseph"].cadena.altura()
        # Vuelve a encenderse con su archivo local (atrasado) y se sincroniza.
        regresa = self.arrancar("pinto")
        self.assertIn("bloques cargados y verificados", self.texto("pinto"))
        self.assertTrue(esperar(lambda: regresa.cadena.punta == self.nodos["joseph"].cadena.punta))
        self.assertEqual(regresa.cadena.altura(), altura)
        self.assertEqual(regresa.cadena.estado(), self.nodos["joseph"].cadena.estado())

    def test_archivo_local_alterado_se_descarta_y_se_recupera_de_los_pares(self):
        self.asignar_cuota()
        self.nodos["joseph"].recibir_tx(
            tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado", {"litros": 400_000, "lpm": 9},
               "sensor_caudal"))
        self.assertTrue(esperar(lambda: self.sin_pendientes() and self.misma_punta(2)))
        punta = self.nodos["joseph"].cadena.punta
        self.nodos.pop("vazquez").detener()
        ruta = self.carpeta / "datos" / "vazquez" / "cadena.json"
        lista = copy.deepcopy(self.nodos["joseph"].cadena.principal()[1:])
        lista[-1]["txs"][0]["datos"]["litros"] = 1          # la empresa «se descuenta» menos agua
        guardar_json(ruta, lista)
        regresa = self.arrancar("vazquez")
        self.assertIn("ARCHIVO LOCAL RECHAZADO", self.texto("vazquez"))
        self.assertTrue(esperar(lambda: regresa.cadena.punta == punta))
        self.assertEqual(regresa.cadena.estado()["concesiones"][CONCESION]["saldo_l"], 600_000)

    def test_bloque_alterado_de_un_par_se_rechaza(self):
        self.asignar_cuota()
        joseph = self.nodos["joseph"]
        bueno = minar_bloque(self.ctx, self.ll, joseph.cadena.bloque_punta(),
                             [tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado",
                                 {"litros": 500_000, "lpm": 9}, "sensor_caudal")], "nodo-pinto")
        malo = copy.deepcopy(bueno)
        malo["txs"][0]["datos"]["litros"] = 1
        self.nodos["pinto"].red.difundir({"tipo": "bloque", "bloque": malo})
        self.assertTrue(esperar(lambda: "[BLOQUE RECHAZADO] de pinto" in self.texto("joseph")))
        self.assertEqual(joseph.cadena.estado()["concesiones"][CONCESION]["saldo_l"], 1_000_000)

    def test_bifurcacion_y_resolucion(self):
        self.asignar_cuota()
        self.assertTrue(esperar(self.sin_pendientes))
        base = self.nodos["joseph"].cadena.altura()
        aislado, resto = self.nodos["pinto"], [self.nodos["joseph"], self.nodos["vazquez"]]
        aislado.red.aislar(True)
        self.assertTrue(esperar(lambda: not aislado.red.nombres_conectados()
                                and all(len(n.red.nombres_conectados()) == 1 for n in resto)))
        # Lado aislado: un bloque. Lado mayoritario: dos bloques (más trabajo).
        en_aislado = tx(self.ctx, self.ll, self.reloj, "SabotajeDetectado", {"causa": "carcasa"},
                        "sensor_sabotaje")
        aislado.recibir_tx(en_aislado)
        self.assertTrue(esperar(lambda: aislado.cadena.altura() == base + 1))
        for apertura in (40, 70):
            resto[0].recibir_tx(tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta",
                                   {"apertura": apertura}, "sensor_valvula"))
            self.assertTrue(esperar(lambda: not resto[0].espera and not resto[1].espera))
        self.assertTrue(esperar(lambda: resto[0].cadena.altura() == base + 2
                                and resto[0].cadena.punta == resto[1].cadena.punta))
        self.assertNotEqual(aislado.cadena.punta, resto[0].cadena.punta)      # hay bifurcación
        # Al reconectar, el aislado adopta la cadena con más trabajo...
        aislado.red.aislar(False)
        self.assertTrue(esperar(lambda: aislado.cadena.bloques.get(resto[0].cadena.punta)
                                is not None and "[REORGANIZACIÓN]" in self.texto("pinto")))
        # ...y su transacción huérfana vuelve a la espera y termina en un bloque nuevo.
        self.assertTrue(esperar(lambda: self.sin_pendientes()
                                and self.nodos["joseph"].cadena.altura() == base + 3))
        concesion = self.nodos["joseph"].cadena.estado()["concesiones"][CONCESION]
        self.assertEqual(concesion["valvula"], 70)
        self.assertEqual(len(concesion["alertas"]), 1)
        estados = [n.cadena.estado() for n in self.nodos.values()]
        self.assertTrue(estados[0] == estados[1] == estados[2])

    def test_red_sigue_con_dos_nodos(self):
        self.asignar_cuota()
        self.nodos.pop("joseph").detener()
        self.nodos["vazquez"].recibir_tx(
            tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 30}, "sensor_valvula"))
        self.assertTrue(esperar(lambda: all(
            n.cadena.estado()["concesiones"][CONCESION]["valvula"] == 30
            for n in self.nodos.values())))

    def test_nodo_de_otra_red_no_se_conecta(self):
        otro_ctx, otras = crear_mundo(self.bits)
        with self.assertRaises(ValueError):
            Nodo(self.carpeta / "x", "joseph", otras["nodo-joseph"], self.ctx, self.red)
        cliente = Cliente("127.0.0.1", self.red["joseph"][1], otro_ctx["id_red"], "intruso")
        with self.assertRaises(ConnectionError):
            cliente.pedir({"tipo": "pedir_estado"})
        cliente.cerrar()


class PruebasSimulador(RedDePrueba):
    def simulador(self, **opciones):
        cliente = Cliente("127.0.0.1", self.red["vazquez"][1], self.ctx["id_red"], "simulador")
        self.addCleanup(cliente.cerrar)
        self.salida = []
        return Simulador(self.ctx, cliente, {rol: self.ll[rol] for rol in SENSORES}, CONCESION,
                         semilla=7, segundos_por_tick=0.3, avisar=self.salida.append, **opciones)

    def concesion(self, nombre="pinto"):
        return self.nodos[nombre].cadena.estado()["concesiones"][CONCESION]

    def test_escenario_agotar_cuota_de_principio_a_fin(self):
        self.asignar_cuota(200)
        sim = self.simulador(caudal_maximo_lpm=1000, minutos_por_tick=10)   # 10 m³ por paso
        sim.escenario("agotar-cuota")
        self.assertTrue(esperar(self.sin_pendientes))
        concesion = self.concesion()
        self.assertEqual(concesion["saldo_l"], 0)
        self.assertGreaterEqual(concesion["infracciones"], 2)     # extraer de más y reabrir
        avisos = " ".join(a["texto"] for a in self.nodos["joseph"].cadena.avisos_recientes(100))
        self.assertIn("90 %", avisos)
        self.assertIn("Cuota agotada", avisos)
        # La lista va del más nuevo al más viejo: el aviso del 90 % ocurrió antes.
        self.assertLess(avisos.index("Cuota agotada"), avisos.index("90 %"))
        self.assertIn("Apertura con la cuota agotada", avisos)
        # Agregado particular: el reporte verifica y detecta alteraciones.
        informe = reporte.generar(self.nodos["joseph"].cadena, CONCESION, self.ll["nodo-joseph"])
        self.assertEqual(reporte.verificar(informe, self.ctx), [])
        self.assertEqual(reporte.verificar(informe, self.ctx, self.nodos["pinto"].cadena), [])
        trucado = copy.deepcopy(informe)
        trucado["resumen"]["infracciones"] = 0
        self.assertTrue(reporte.verificar(trucado, self.ctx))
        trucado = copy.deepcopy(informe)
        consumo = next(e for e in trucado["eventos"] if e["tx"]["tipo"] == "ConsumoRegistrado")
        consumo["tx"]["datos"]["litros"] = 1
        trucado["sha256"] = reporte._sello(trucado)             # hasta recalculando el sello
        self.assertTrue(any("Firma del emisor" in p for p in reporte.verificar(trucado, self.ctx)))
        recortado = copy.deepcopy(informe)
        recortado["eventos"] = [e for e in recortado["eventos"]
                                if "cuota agotada" not in str(e)][:-3]
        recortado["sha256"] = reporte._sello(recortado)
        self.assertTrue(reporte.verificar(recortado, self.ctx, self.nodos["pinto"].cadena))

    def test_escenario_sabotaje(self):
        self.asignar_cuota()
        self.simulador().escenario("sabotaje")
        self.assertTrue(esperar(self.sin_pendientes))
        self.assertEqual(len(self.concesion()["alertas"]), 2)

    def sabotajes_en_cadena(self, nombre="pinto"):
        """Los SabotajeDetectado que constan en la cadena principal de un nodo."""
        return [x for bloque in self.nodos[nombre].cadena.principal() for x in bloque["txs"]
                if x["tipo"] == "SabotajeDetectado"]

    def test_quitar_el_iman_no_borra_el_sabotaje_de_la_cadena(self):
        """La trampa: poner el imán y quitarlo antes de la inspección."""
        self.asignar_cuota()
        sim = self.simulador()
        # 1) Operación normal.
        sim.abrir(40)
        sim.tick()
        self.assertTrue(esperar(lambda: self.sin_pendientes()
                                and self.concesion()["saldo_l"] < 1_000_000))
        self.assertEqual(reglas.nombre_estado(self.concesion()), "EXTRAYENDO")
        self.assertEqual(self.sabotajes_en_cadena(), [])
        # 2) Se coloca el imán y se espera a que quede minado en los tres nodos.
        sim.sabotaje("magnetico")
        self.assertTrue(sim.iman_cerca)
        self.assertTrue(esperar(lambda: self.sin_pendientes() and all(
            len(self.sabotajes_en_cadena(n)) == 1 for n in NODOS)))
        self.assertEqual(reglas.nombre_estado(self.concesion()), "ALERTA_INTEGRIDAD")
        altura = self.nodos["pinto"].cadena.altura()
        # 3) Se quita el imán: el equipo físico queda libre y NO se envía nada.
        sim.quitar_sabotaje("magnetico")
        self.assertFalse(sim.iman_cerca or sim.carcasa_abierta)
        self.assertTrue(all(not n.espera for n in self.nodos.values()))
        self.assertEqual(self.nodos["pinto"].cadena.altura(), altura)
        # 4) La operación sigue, pero la cadena no olvida.
        sim.tick()
        sim.cerrar()
        self.assertTrue(esperar(lambda: self.sin_pendientes()
                                and self.concesion()["valvula"] == 0))
        for nombre in NODOS:
            concesion = self.concesion(nombre)
            self.assertEqual(reglas.nombre_estado(concesion), "ALERTA_INTEGRIDAD")
            self.assertEqual(concesion["alertas"], ["Sabotaje detectado (magnetico)"])
            self.assertEqual(len(self.sabotajes_en_cadena(nombre)), 1)
        # El reporte de cumplimiento también lo conserva, y verifica.
        informe = reporte.generar(self.nodos["joseph"].cadena, CONCESION, self.ll["nodo-joseph"])
        self.assertEqual(reporte.verificar(informe, self.ctx, self.nodos["pinto"].cadena), [])
        self.assertIn("SabotajeDetectado", [e["tx"]["tipo"] for e in informe["eventos"]])
        # 5) Sólo Autoridad + Auditor limpian la alerta (Reactivar con dos firmas).
        sola = tx(self.ctx, self.ll, self.reloj, "Reactivar", {"motivo": "inspección"}, "autoridad")
        self.nodos["joseph"].recibir_tx(sola)
        time.sleep(1.5)                       # sin cofirma es sólo una propuesta
        self.assertEqual(reglas.nombre_estado(self.concesion()), "ALERTA_INTEGRIDAD")
        ident = bloques.id_tx(sola)
        self.assertTrue(esperar(lambda: ident in self.nodos["pinto"].propuestas))
        aceptada, motivo = self.nodos["pinto"].cofirmar(ident[:12], self.ll["auditor"])
        self.assertTrue(aceptada, motivo)
        self.assertTrue(esperar(lambda: self.concesion()["alertas"] == []))
        self.assertEqual(reglas.nombre_estado(self.concesion()), "EN_REGLA_CERRADA")
        self.assertEqual(len(self.sabotajes_en_cadena()), 1)     # el historial sigue ahí
        with self.assertRaises(ValueError):
            sim.quitar_sabotaje("otra-cosa")

    def test_escenario_iman_oculto(self):
        self.asignar_cuota()
        sim = self.simulador()
        sim.escenario("iman-oculto")
        self.assertTrue(esperar(self.sin_pendientes))
        self.assertFalse(sim.iman_cerca)
        self.assertEqual(reglas.nombre_estado(self.concesion()), "ALERTA_INTEGRIDAD")
        self.assertEqual(len(self.sabotajes_en_cadena()), 1)
        self.assertIn("ALERTA_INTEGRIDAD", self.salida[-1])
        self.assertIn("caja sellada y sin imán", self.salida[-1])

    def test_mismas_lecturas_con_la_misma_semilla(self):
        self.asignar_cuota()
        sim = self.simulador()
        sim.escenario("normal")
        primera = sim.acumulado_l
        otro = self.simulador()
        otro.abrir(50)
        for _ in range(5):
            otro.tick()
        self.assertEqual(otro.acumulado_l, primera)

    def test_escenario_transacciones_alteradas(self):
        self.asignar_cuota()
        self.simulador().escenario("tx-alterada")
        salida = "\n".join(self.salida)
        self.assertIn("Firma del emisor inválida", salida)
        self.assertIn("Emisor no autorizado", salida)
        self.assertIn("no puede emitir AsignarCuota", salida)
        self.assertIn("repetida", salida)
        self.assertEqual(salida.count("RECHAZO"), 4)
        self.assertTrue(esperar(self.sin_pendientes))
        self.assertEqual(self.concesion()["saldo_l"], 1_000_000)

    def test_fuga_con_valvula_cerrada(self):
        self.asignar_cuota()
        self.simulador().fuga(5_000)
        self.assertTrue(esperar(lambda: self.concesion()["alertas"]))


class PruebasDesconexion(RedDePrueba):
    intervalo_heartbeat = 2

    def test_auditor_reporta_la_falta_de_heartbeat(self):
        import agua.nodo
        original = agua.nodo.SEGUNDOS_ANUNCIO
        agua.nodo.SEGUNDOS_ANUNCIO = 1
        self.addCleanup(setattr, agua.nodo, "SEGUNDOS_ANUNCIO", original)
        for nodo in list(self.nodos.values()):
            nodo.detener()
        self.nodos = {}
        for nombre in NODOS:
            self.arrancar(nombre)
        self.assertTrue(esperar(self.todos_conectados))
        self.asignar_cuota()
        with self.assertRaises(ValueError):
            self.nodos["joseph"].activar_vigilancia(self.ll["autoridad"])
        self.nodos["pinto"].activar_vigilancia(self.ll["auditor"])
        self.assertTrue(esperar(lambda: any(
            "Desconexión sospechosa" in a
            for a in self.nodos["joseph"].cadena.estado()["concesiones"][CONCESION]["alertas"]),
            segundos=30))
        time.sleep(2.5)       # no se reporta dos veces la misma desconexión
        alertas = self.nodos["joseph"].cadena.estado()["concesiones"][CONCESION]["alertas"]
        self.assertEqual(len(alertas), 1)


if __name__ == "__main__":
    unittest.main()
