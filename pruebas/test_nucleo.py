"""Pruebas del núcleo: criptografía, llaves, transacciones, reglas y cadena.

Cubren los criterios 2 (verificación), 3 (clave privada) y 4 (consenso).
Correr:  python -m unittest discover -s pruebas -v
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from agua import bloques, cripto, llaves, reglas
from agua.cadena import Cadena, revisar_archivo
from agua.config import cargar_json, guardar_json

from .ayudas import CONCESION, Reloj, crear_mundo, minar_bloque, tx, tx_cuota

llaves.ITERACIONES = 100_000        # las pruebas no necesitan el valor completo


class PruebasCripto(unittest.TestCase):
    def test_firma_valida_y_alterada(self):
        sk = cripto.generar_llave()
        publica = cripto.publica_hex(sk)
        firma = cripto.firmar(sk, b"abrir valvula")
        self.assertTrue(cripto.verificar_firma(publica, b"abrir valvula", firma))
        self.assertFalse(cripto.verificar_firma(publica, b"abrir valvulA", firma))
        otra = cripto.publica_hex(cripto.generar_llave())
        self.assertFalse(cripto.verificar_firma(otra, b"abrir valvula", firma))
        self.assertFalse(cripto.verificar_firma("zz", b"abrir valvula", "00"))

    def test_merkle_pruebas_de_inclusion(self):
        for n in range(1, 10):
            ids = [cripto.sha256_hex(bytes([i])) for i in range(n)]
            raiz = cripto.raiz_merkle(ids)
            for posicion, ident in enumerate(ids):
                camino = cripto.prueba_merkle(ids, posicion)
                self.assertTrue(cripto.verificar_prueba_merkle(ident, camino, raiz))
                ajeno = cripto.sha256_hex(b"ajeno")
                self.assertFalse(cripto.verificar_prueba_merkle(ajeno, camino, raiz))

    def test_merkle_no_duplica_la_ultima_hoja(self):
        # Fallo CVE-2012-2459 que señala el curso: [a,b,c] y [a,b,c,c] no deben coincidir.
        a, b, c = (cripto.sha256_hex(x) for x in (b"a", b"b", b"c"))
        self.assertNotEqual(cripto.raiz_merkle([a, b, c]), cripto.raiz_merkle([a, b, c, c]))

    def test_merkle_cambia_con_el_orden(self):
        a, b = cripto.sha256_hex(b"a"), cripto.sha256_hex(b"b")
        self.assertNotEqual(cripto.raiz_merkle([a, b]), cripto.raiz_merkle([b, a]))


class PruebasLlaves(unittest.TestCase):
    def test_keystore_cifrado(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "llaves" / "autoridad.keystore.json"
            sk = cripto.generar_llave()
            llaves.guardar_keystore(ruta, sk, "contraseña-larga", "autoridad", "autoridad")
            texto = ruta.read_text(encoding="utf-8")
            # La llave privada no aparece en claro en el archivo.
            self.assertNotIn(sk.to_string().hex(), texto)
            abierta = llaves.abrir_keystore(ruta, "contraseña-larga")
            self.assertEqual(abierta.to_string(), sk.to_string())
            with self.assertRaises(ValueError):
                llaves.abrir_keystore(ruta, "otra-contraseña")
            # Archivo alterado: AES-GCM lo detecta.
            contenido = cargar_json(ruta)
            contenido["datos"] = contenido["datos"][:-2] + ("00" if contenido["datos"][-2:] != "00" else "11")
            guardar_json(ruta, contenido)
            with self.assertRaises(ValueError):
                llaves.abrir_keystore(ruta, "contraseña-larga")

    def test_contrasena_corta_se_rechaza(self):
        with self.assertRaises(ValueError):
            llaves.cifrar(b"secreto", "corta", "x")


class PruebasTransacciones(unittest.TestCase):
    def setUp(self):
        self.ctx, self.ll = crear_mundo()
        self.reloj = Reloj()

    def test_transaccion_valida(self):
        t = tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 50}, "sensor_valvula")
        self.assertEqual(bloques.verificar_tx(t, self.ctx), "completa")

    def test_transaccion_alterada(self):
        t = tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado",
               {"litros": 5000, "lpm": 100}, "sensor_caudal")
        t["datos"]["litros"] = 5
        with self.assertRaisesRegex(ValueError, "Firma del emisor inválida"):
            bloques.verificar_tx(t, self.ctx)

    def test_emisor_no_autorizado(self):
        intrusa = cripto.generar_llave()
        t = bloques.crear_tx(self.ctx, "ValvulaCerrada", CONCESION, {}, intrusa)
        with self.assertRaisesRegex(ValueError, "no autorizado"):
            bloques.verificar_tx(t, self.ctx)

    def test_rol_sin_permiso(self):
        t = bloques.crear_tx(self.ctx, "AsignarCuota", CONCESION,
                             {"cuota_m3": 10, "periodo": "x"}, self.ll["sensor_caudal"])
        with self.assertRaisesRegex(ValueError, "no puede emitir"):
            bloques.verificar_tx(t, self.ctx, permitir_parcial=True)

    def test_otra_red(self):
        otro_ctx, _ = crear_mundo()
        t = bloques.crear_tx(otro_ctx, "ValvulaCerrada", CONCESION, {}, self.ll["sensor_valvula"])
        with self.assertRaisesRegex(ValueError, "otra red"):
            bloques.verificar_tx(t, self.ctx)

    def test_accion_critica_requiere_dos_firmas(self):
        propuesta = tx(self.ctx, self.ll, self.reloj, "AsignarCuota",
                       {"cuota_m3": 1000, "periodo": "2026-12"}, "autoridad")
        with self.assertRaisesRegex(ValueError, "Auditor"):
            bloques.verificar_tx(propuesta, self.ctx)
        self.assertEqual(bloques.verificar_tx(propuesta, self.ctx, permitir_parcial=True), "parcial")
        # Cofirmada por alguien que no es Auditor: no vale.
        falsa = bloques.cofirmar_tx(propuesta, self.ll["sensor_caudal"])
        with self.assertRaisesRegex(ValueError, "Auditor"):
            bloques.verificar_tx(falsa, self.ctx)
        buena = bloques.cofirmar_tx(propuesta, self.ll["auditor"])
        self.assertEqual(bloques.verificar_tx(buena, self.ctx), "completa")

    def test_formas_invalidas(self):
        t = tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 50}, "sensor_valvula")
        for cambio in ({"tipo": ["x"]}, {"nonce": True}, {"datos": {"apertura": 500}},
                       {"concesion": "con espacios"}, {"firmas": []}, {"t": -1}):
            mala = dict(t, **cambio)
            with self.assertRaises(ValueError):
                bloques.verificar_tx(mala, self.ctx)
        with self.assertRaises(ValueError):
            bloques.verificar_tx(dict(t, extra=1), self.ctx)
        with self.assertRaises(ValueError):
            bloques.verificar_tx("no soy un diccionario", self.ctx)


class PruebasReglas(unittest.TestCase):
    def setUp(self):
        self.ctx, self.ll = crear_mundo()
        self.reloj = Reloj()
        self.estado = reglas.estado_inicial()
        self.avisos = []

    def aplicar(self, tipo, datos, rol, t=None):
        if tipo == "AsignarCuota":
            t_ = tx_cuota(self.ctx, self.ll, self.reloj, datos["cuota_m3"])
        else:
            t_ = tx(self.ctx, self.ll, self.reloj, tipo, datos, rol, t)
        reglas.aplicar_tx(self.estado, t_, self.ctx, self.avisos, t_["t"])
        return t_

    def concesion(self):
        return self.estado["concesiones"][CONCESION]

    def nombre(self):
        return reglas.nombre_estado(self.concesion())

    def test_flujo_completo_hasta_agotar(self):
        self.aplicar("AsignarCuota", {"cuota_m3": 100}, "autoridad")
        self.assertEqual(self.nombre(), "EN_REGLA_CERRADA")
        self.aplicar("ValvulaAbierta", {"apertura": 80}, "sensor_valvula")
        self.assertEqual(self.nombre(), "EXTRAYENDO")
        self.aplicar("ConsumoRegistrado", {"litros": 60_000, "lpm": 100}, "sensor_caudal")
        self.assertEqual(self.concesion()["saldo_l"], 40_000)
        self.aplicar("ConsumoRegistrado", {"litros": 31_000, "lpm": 100}, "sensor_caudal")
        self.assertTrue(any("90 %" in a["texto"] for a in self.avisos))
        self.aplicar("ConsumoRegistrado", {"litros": 9_000, "lpm": 100}, "sensor_caudal")
        self.assertEqual(self.nombre(), "CUOTA_AGOTADA")
        self.assertEqual(self.concesion()["infracciones"], 0)
        # Seguir extrayendo con la cuota agotada es infracción.
        self.aplicar("ConsumoRegistrado", {"litros": 500, "lpm": 100}, "sensor_caudal")
        self.assertEqual(self.concesion()["infracciones"], 1)
        self.aplicar("ValvulaCerrada", {}, "sensor_valvula")
        self.aplicar("ValvulaAbierta", {"apertura": 10}, "sensor_valvula")
        self.assertEqual(self.concesion()["infracciones"], 2)
        self.assertEqual(self.nombre(), "CUOTA_AGOTADA")

    def test_caudal_con_valvula_cerrada_es_alerta(self):
        self.aplicar("AsignarCuota", {"cuota_m3": 100}, "autoridad")
        self.aplicar("ConsumoRegistrado", {"litros": 500, "lpm": 10}, "sensor_caudal")
        self.assertEqual(self.nombre(), "ALERTA_INTEGRIDAD")

    def test_sabotaje_suspension_y_reactivacion(self):
        self.aplicar("AsignarCuota", {"cuota_m3": 100}, "autoridad")
        self.aplicar("SabotajeDetectado", {"causa": "magnetico"}, "sensor_sabotaje")
        self.assertEqual(self.nombre(), "ALERTA_INTEGRIDAD")
        self.aplicar("ValvulaCerrada", {}, "sensor_valvula")
        self.assertEqual(self.nombre(), "ALERTA_INTEGRIDAD")     # no se quita sola
        suspender = bloques.cofirmar_tx(
            tx(self.ctx, self.ll, self.reloj, "Suspender", {"motivo": "revisión"}, "autoridad"),
            self.ll["auditor"])
        reglas.aplicar_tx(self.estado, suspender, self.ctx, self.avisos, suspender["t"])
        self.assertEqual(self.nombre(), "SUSPENDIDA")
        self.aplicar("ValvulaAbierta", {"apertura": 10}, "sensor_valvula")
        self.assertEqual(self.concesion()["infracciones"], 1)
        reactivar = bloques.cofirmar_tx(
            tx(self.ctx, self.ll, self.reloj, "Reactivar", {"motivo": "resuelto"}, "autoridad"),
            self.ll["auditor"])
        reglas.aplicar_tx(self.estado, reactivar, self.ctx, self.avisos, reactivar["t"])
        self.assertEqual(self.nombre(), "EXTRAYENDO")

    def test_desconexion_solo_si_falta_el_heartbeat(self):
        self.aplicar("AsignarCuota", {"cuota_m3": 100}, "autoridad")
        base = self.reloj.t
        self.aplicar("Heartbeat", {"energia": True}, "sensor_energia", t=base + 10)
        with self.assertRaisesRegex(ValueError, "heartbeat reciente"):
            self.aplicar("DesconexionSospechosa", {"ultimo_heartbeat": base + 10}, "auditor",
                         t=base + 20)
        self.aplicar("DesconexionSospechosa", {"ultimo_heartbeat": base + 10}, "auditor",
                     t=base + 100)
        self.assertEqual(self.nombre(), "ALERTA_INTEGRIDAD")
        with self.assertRaisesRegex(ValueError, "ya fue reportada"):
            self.aplicar("DesconexionSospechosa", {"ultimo_heartbeat": base + 10}, "auditor",
                         t=base + 200)

    def test_repeticion_y_concesion_sin_cuota(self):
        with self.assertRaisesRegex(ValueError, "no tiene cuota"):
            self.aplicar("ValvulaAbierta", {"apertura": 10}, "sensor_valvula")
        self.aplicar("AsignarCuota", {"cuota_m3": 100}, "autoridad")
        t_ = self.aplicar("ValvulaAbierta", {"apertura": 10}, "sensor_valvula")
        with self.assertRaisesRegex(ValueError, "repetida"):
            reglas.aplicar_tx(self.estado, t_, self.ctx, self.avisos, t_["t"])

    def test_propuesta_antigua_entra_despues_de_una_mas_nueva(self):
        # La Autoridad propone suspender (nonce menor) y, mientras espera la
        # cofirma, emite otra transacción (nonce mayor). Ambas deben valer.
        self.aplicar("AsignarCuota", {"cuota_m3": 100}, "autoridad")
        propuesta = tx(self.ctx, self.ll, self.reloj, "Suspender", {"motivo": "x"}, "autoridad")
        self.aplicar("AnclarDocumento", {"nombre": "a.pdf", "sha256": "ab" * 32}, "autoridad")
        cofirmada = bloques.cofirmar_tx(propuesta, self.ll["auditor"])
        reglas.aplicar_tx(self.estado, cofirmada, self.ctx, self.avisos, cofirmada["t"])
        self.assertEqual(self.nombre(), "SUSPENDIDA")
        with self.assertRaisesRegex(ValueError, "repetida"):
            reglas.aplicar_tx(self.estado, cofirmada, self.ctx, self.avisos, cofirmada["t"])

    def test_transaccion_vencida_o_del_futuro(self):
        self.aplicar("AsignarCuota", {"cuota_m3": 100}, "autoridad")
        vieja = tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 9}, "sensor_valvula")
        with self.assertRaisesRegex(ValueError, "vencida"):
            reglas.aplicar_tx(self.estado, vieja, self.ctx, self.avisos, vieja["t"] + 3601)
        with self.assertRaisesRegex(ValueError, "posterior"):
            reglas.aplicar_tx(self.estado, vieja, self.ctx, self.avisos, vieja["t"] - 500)
        reglas.aplicar_tx(self.estado, vieja, self.ctx, self.avisos, vieja["t"] + 3600)


class PruebasCadena(unittest.TestCase):
    def setUp(self):
        self.ctx, self.ll = crear_mundo()
        self.reloj = Reloj()
        self.cadena = Cadena(self.ctx)

    def bloque(self, txs, padre=None, nodo="nodo-joseph"):
        return minar_bloque(self.ctx, self.ll, padre or self.cadena.bloque_punta(), txs, nodo)

    def sembrar(self):
        b1 = self.bloque([tx_cuota(self.ctx, self.ll, self.reloj, 100)])
        self.assertEqual(self.cadena.agregar(b1), "punta")
        return b1

    def test_bloque_valido_y_estado_derivado(self):
        self.sembrar()
        b2 = self.bloque([
            tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 50}, "sensor_valvula"),
            tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado", {"litros": 30_000, "lpm": 5},
               "sensor_caudal")])
        self.assertEqual(self.cadena.agregar(b2), "punta")
        self.assertEqual(self.cadena.estado()["concesiones"][CONCESION]["saldo_l"], 70_000)
        self.assertEqual(self.cadena.agregar(b2), "duplicado")

    def test_bloques_alterados_se_rechazan(self):
        self.sembrar()
        bueno = self.bloque([tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado",
                                {"litros": 30_000, "lpm": 5}, "sensor_caudal")])
        casos = {}
        m = copy.deepcopy(bueno); m["txs"][0]["datos"]["litros"] = 1
        casos["Firma del emisor"] = m
        m = copy.deepcopy(bueno); m["t"] += 1
        casos["hash no corresponde"] = m
        m = copy.deepcopy(bueno); m["raiz_merkle"] = "00" * 32; m["hash"] = bloques.hash_bloque(m)
        casos["(Prueba de trabajo|raíz de Merkle|Firma del minero)"] = m
        m = copy.deepcopy(bueno); m["firma"] = "11" * 64
        casos["Firma del minero"] = m
        m = copy.deepcopy(bueno); m["txs"] = []
        casos["Número de transacciones"] = m
        for esperado, malo in casos.items():
            with self.assertRaisesRegex(ValueError, esperado):
                self.cadena.agregar(malo)
        self.assertEqual(self.cadena.agregar(bueno), "punta")

    def test_minero_no_autorizado(self):
        self.sembrar()
        self.ll["intruso"] = cripto.generar_llave()
        malo = self.bloque([tx(self.ctx, self.ll, self.reloj, "ValvulaCerrada", {}, "sensor_valvula")],
                           nodo="intruso")
        with self.assertRaisesRegex(ValueError, "no es un nodo autorizado"):
            self.cadena.agregar(malo)

    def test_bloque_con_transaccion_repetida_de_otro_bloque(self):
        self.sembrar()
        t_ = tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 5}, "sensor_valvula")
        self.cadena.agregar(self.bloque([t_]))
        with self.assertRaisesRegex(ValueError, "repetida"):
            self.cadena.agregar(self.bloque([t_]))

    def test_bifurcacion_gana_la_rama_con_mas_trabajo(self):
        comun = self.sembrar()
        # Dos nodos minan a la vez sobre el mismo bloque: dos ramas de igual altura.
        reloj_b = Reloj(); reloj_b.nonce = 1000
        a1 = self.bloque([tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 10},
                             "sensor_valvula")], padre=comun)
        b1 = self.bloque([tx(self.ctx, self.ll, reloj_b, "ConsumoRegistrado",
                             {"litros": 7_000, "lpm": 1}, "sensor_caudal")],
                         padre=comun, nodo="nodo-pinto")
        self.assertEqual(self.cadena.agregar(a1), "punta")
        self.cadena.agregar(b1)
        # Empate de trabajo: gana el hash menor, llegue en el orden que llegue.
        ganador = min(a1["hash"], b1["hash"])
        self.assertEqual(self.cadena.punta, ganador)
        al_reves = Cadena(self.ctx)
        for bloque in (comun, b1, a1):
            al_reves.agregar(bloque)
        self.assertEqual(al_reves.punta, ganador)
        # La rama perdedora crece: ahora tiene MÁS trabajo y se adopta.
        perdedor = b1 if ganador == a1["hash"] else a1
        reloj = reloj_b if perdedor is b1 else self.reloj
        extra = self.bloque([tx(self.ctx, self.ll, reloj, "Heartbeat", {"energia": True},
                                "sensor_energia")], padre=perdedor, nodo="nodo-vazquez")
        self.assertEqual(self.cadena.agregar(extra), "punta")
        self.assertEqual([b["hash"] for b in self.cadena.principal()[1:]],
                         [comun["hash"], perdedor["hash"], extra["hash"]])
        # El estado se recalculó: sólo cuenta lo que está en la rama adoptada.
        concesion = self.cadena.estado()["concesiones"][CONCESION]
        if perdedor is b1:
            self.assertEqual((concesion["valvula"], concesion["saldo_l"]), (0, 93_000))
        else:
            self.assertEqual((concesion["valvula"], concesion["saldo_l"]), (10, 100_000))

    def test_huerfano(self):
        comun = self.sembrar()
        otra = Cadena(self.ctx)
        hijo = self.bloque([tx(self.ctx, self.ll, self.reloj, "ValvulaCerrada", {}, "sensor_valvula")],
                           padre=comun)
        self.assertEqual(otra.agregar(hijo), "huerfano")

    def test_archivo_local_se_valida_al_cargar(self):
        self.sembrar()
        self.cadena.agregar(self.bloque([tx(self.ctx, self.ll, self.reloj, "ConsumoRegistrado",
                                            {"litros": 30_000, "lpm": 5}, "sensor_caudal")]))
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "cadena.json"
            self.cadena.guardar(ruta)
            self.assertEqual(revisar_archivo(ruta, self.ctx), ([], 2))
            copia = Cadena(self.ctx)
            self.assertEqual(copia.cargar(ruta), 2)
            self.assertEqual(copia.punta, self.cadena.punta)
            self.assertEqual(copia.estado(), self.cadena.estado())
            # Un atacante edita el archivo: 30 000 L -> 1 L.
            lista = json.loads(ruta.read_text(encoding="utf-8"))
            lista[1]["txs"][0]["datos"]["litros"] = 1
            guardar_json(ruta, lista)
            with self.assertRaisesRegex(ValueError, "Bloque 2 inválido"):
                Cadena(self.ctx).cargar(ruta)
            problemas, _ = revisar_archivo(ruta, self.ctx)
            self.assertTrue(any("raíz de Merkle" in p for p in problemas))
            self.assertTrue(any("Firma del emisor" in p for p in problemas))
            # También si se borra un bloque intermedio (cadena rota).
            guardar_json(ruta, [self.cadena.principal()[2]])
            self.assertTrue(any("cadena rota" in p for p in revisar_archivo(ruta, self.ctx)[0]))

    def test_localizador_y_sincronizacion(self):
        self.sembrar()
        for i in range(30):
            self.cadena.agregar(self.bloque([tx(self.ctx, self.ll, self.reloj, "Heartbeat",
                                                {"energia": True}, "sensor_energia")]))
        atrasada = Cadena(self.ctx)
        while atrasada.punta != self.cadena.punta:
            lote = self.cadena.despues_de(atrasada.localizador(), 7)
            self.assertTrue(lote)
            for bloque in lote:
                atrasada.agregar(bloque)
        self.assertEqual(atrasada.altura(), 31)

    def test_estado_viejo_se_recalcula_para_una_rama_profunda(self):
        from agua import cadena as modulo
        comun = self.sembrar()
        for i in range(modulo.ESTADOS_EN_MEMORIA + 5):
            self.cadena.agregar(self.bloque([tx(self.ctx, self.ll, self.reloj, "Heartbeat",
                                                {"energia": True}, "sensor_energia")]))
        self.assertNotIn(comun["hash"], self.cadena.estados)        # ya no está en memoria
        reloj_b = Reloj(); reloj_b.nonce = 5000
        rama = self.bloque([tx(self.ctx, self.ll, reloj_b, "ConsumoRegistrado",
                               {"litros": 1_000, "lpm": 1}, "sensor_caudal")], padre=comun)
        self.assertEqual(self.cadena.agregar(rama), "rama")
        self.assertEqual(self.cadena.estados[rama["hash"]]["concesiones"][CONCESION]["saldo_l"], 99_000)


if __name__ == "__main__":
    unittest.main()
