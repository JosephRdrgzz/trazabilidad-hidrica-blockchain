# Trazabilidad y cumplimiento hídrico con blockchain

Proyecto final de **Blockchain (SIS4413), Universidad Anáhuac México** — Dr. José de Jesús Ángel Ángel.
Equipo: Joseph Rodríguez (macOS), JP Vazquez (Windows), JP Pinto (Windows).

Una autoridad (CONAGUA simulada) asigna a una empresa una cuota de agua. Cada evento de la válvula y de sus sensores es una **transacción firmada** que entra a una blockchain propia, replicada en nuestras tres computadoras. Las reglas de la cadena descuentan el volumen y cambian el estado de la concesión: `EN_REGLA_CERRADA`, `EXTRAYENDO`, `CUOTA_AGOTADA`, `ALERTA_INTEGRIDAD`, `SUSPENDIDA`.

Todo está hecho en Python con lo visto en el curso. No hay nube, ni servidor central, ni base de datos.

| Qué | Cómo | Archivo |
|---|---|---|
| Hash y firmas | SHA-256, ECDSA secp256k1 | `agua/cripto.py` |
| Integridad de transacciones | Árbol de Merkle | `agua/cripto.py` |
| Clave privada protegida | PBKDF2 + AES-GCM | `agua/llaves.py` |
| Consenso | PoW, cadena con más trabajo acumulado | `agua/minado.py`, `agua/cadena.py` |
| Red de 3 nodos | Sockets TCP, JSON por líneas, saludo con reto firmado | `agua/red.py`, `agua/nodo.py` |
| «Contrato inteligente» | Reglas y máquina de estados | `agua/reglas.py` |
| Técnica adicional | Shamir 2-de-3 con verificación de Feldman | `agua/shamir.py` |
| Agregado particular | Reporte de cumplimiento verificable, sellado por el nodo | `agua/reporte.py` |
| Entradas | Simulador de válvula y 4 sensores | `agua/simulador.py` |

---

## 1. Instalación

Requisito: **Python 3.10 o posterior** (en Windows, instalarlo desde python.org marcando «Add python.exe to PATH»).

**macOS / Linux**

```bash
git clone https://github.com/JosephRdrgzz/trazabilidad-hidrica-blockchain.git agua-blockchain
```

```bash
cd agua-blockchain
```

```bash
sh scripts/instalar.sh
```

**Windows** (símbolo del sistema o PowerShell)

```bat
git clone https://github.com/JosephRdrgzz/trazabilidad-hidrica-blockchain.git agua-blockchain
cd agua-blockchain
scripts\instalar.bat
```

El instalador crea un entorno `.venv` e instala las dos únicas dependencias (`ecdsa` y `pycryptodome`).

Comprobar que todo funciona (71 pruebas, unos 30 segundos; abren sockets reales en `127.0.0.1`):

```bash
sh scripts/pruebas.sh
```

En Windows: `scripts\pruebas.bat`

> En los ejemplos se escribe `python -m agua ...`. Usa el Python del entorno: `.venv/bin/python` en macOS, `.venv\Scripts\python` en Windows, o los scripts de `scripts/`.

---

## 2. Probar todo en una sola computadora (modo respaldo)

Sirve para ensayar y como plan B si la red falla el día de la presentación.

macOS:

```bash
sh scripts/demo_local.sh
```

Windows: `scripts\demo_local.bat`

La primera vez pide una contraseña (mínimo 8 caracteres) y crea la carpeta `demo_local/` con 9 keystores cifrados, el génesis y la red en los puertos 6001–6003. Después abre tres nodos y el simulador; cada ventana pide esa contraseña.

Páginas de estado: <http://127.0.0.1:7001>, <http://127.0.0.1:7002>, <http://127.0.0.1:7003>.

1. En la consola de **joseph**: `asignar-cuota CONC-001 1000`
2. En la consola de **pinto**: `propuestas` y luego `cofirmar ID`
3. En el **simulador**: `escenario normal`
4. En cualquier nodo: `estado`

---

## 3. Red real: tres computadoras

Las tres deben estar en la **misma red local** (misma Wi-Fi o el hotspot de un celular). Muchas redes universitarias aíslan a los equipos entre sí; si no se ven, usen un hotspot.

### 3.1 Cada integrante crea sus llaves (una sola vez)

Las llaves privadas quedan cifradas en `llaves/` y **no se suben** al repositorio. Lo que sí se comparte es la llave pública, que se guarda en `config/publicas/`.

Joseph (Autoridad):

```bash
python -m agua llaves crear nodo-joseph --rol nodo
```

```bash
python -m agua llaves crear autoridad --rol autoridad
```

JP Vazquez (Empresa y sensores):

```bat
python -m agua llaves crear nodo-vazquez --rol nodo
python -m agua llaves crear sensor-valvula --rol sensor_valvula --concesion CONC-001
python -m agua llaves crear sensor-caudal --rol sensor_caudal --concesion CONC-001
python -m agua llaves crear sensor-sabotaje --rol sensor_sabotaje --concesion CONC-001
python -m agua llaves crear sensor-energia --rol sensor_energia --concesion CONC-001
```

(Las cuatro llaves de sensor deben llamarse así y usar la misma contraseña: el simulador las abre juntas.)

JP Pinto (Auditor):

```bat
python -m agua llaves crear nodo-pinto --rol nodo
python -m agua llaves crear auditor --rol auditor
```

Cada quien sube **sólo** sus archivos de `config/publicas/`:

```bash
git add config/publicas && git commit -m "Llaves públicas de NOMBRE" && git push
```

### 3.2 Uno solo arma el génesis

Cuando estén las 9 llaves públicas en el repositorio, Joseph ejecuta:

```bash
python -m agua genesis
```

y sube `config/genesis.json`. Los otros dos hacen `git pull`. **Los tres deben tener exactamente el mismo génesis**: es lo que define qué llaves están autorizadas. Si alguien lo regenera, es otra cadena y los nodos se rechazan entre sí.

### 3.3 Cada quien configura las IP

Copiar `config/red.ejemplo.json` a `config/red.json` y poner las IP reales:

```json
{
 "nodos": {
  "joseph": {"host": "192.168.1.10", "puerto": 6001},
  "vazquez": {"host": "192.168.1.11", "puerto": 6001},
  "pinto": {"host": "192.168.1.12", "puerto": 6001}
 }
}
```

Cómo ver la IP propia: en Windows `ipconfig` (línea «Dirección IPv4»); en macOS `ipconfig getifaddr en0`. Las IP cambian al cambiar de red, así que este archivo se revisa el día de la presentación. No se sube al repositorio.

### 3.4 Abrir el puerto en el Firewall de Windows

En **PowerShell como administrador** (clic derecho → «Ejecutar como administrador»):

```powershell
netsh advfirewall firewall add rule name="Agua blockchain" dir=in action=allow protocol=TCP localport=6001
```

Para quitar la regla después: `netsh advfirewall firewall delete rule name="Agua blockchain"`.

Además, la primera vez que arranque el nodo, Windows puede preguntar si permite a Python en redes **privadas y públicas**: marcar ambas. En macOS aparece «¿Permitir que Python acepte conexiones entrantes?»: Permitir.

### 3.5 Verificar que las máquinas se ven

Con el nodo del otro ya encendido:

- Desde Windows (PowerShell): `Test-NetConnection 192.168.1.10 -Port 6001` → debe decir `TcpTestSucceeded : True`.
- Desde macOS: `nc -vz 192.168.1.11 6001` → debe decir `succeeded`.

Si falla: confirmar que están en la misma red, que el nodo destino está encendido, la regla del firewall y que la IP de `red.json` es la actual.

### 3.6 Arrancar

Cada quien en su computadora:

```bash
sh scripts/arrancar_nodo.sh joseph
```

```bat
scripts\arrancar_nodo.bat vazquez
scripts\arrancar_nodo.bat pinto
```

Deben aparecer líneas `[red] conectado con ...`. El comando `pares` lista a los otros dos, y `estado` muestra la misma punta en los tres.

En la computadora de JP Vazquez, en otra ventana, el simulador:

```bat
scripts\arrancar_simulador.bat vazquez
```

Página de estado de cada quien: <http://127.0.0.1:7001>.

---

## 4. Uso

### Consola del nodo (`ayuda` dentro del nodo)

| Comando | Qué hace |
|---|---|
| `estado` | Concesiones, saldo, alertas, pares |
| `cadena [N]`, `bloque N` | Últimos bloques; contenido de un bloque |
| `espera`, `pares` | Transacciones en espera; nodos conectados |
| `asignar-cuota CONC M3 [PERIODO]` | La Autoridad propone una cuota |
| `suspender CONC MOTIVO`, `reactivar CONC MOTIVO` | La Autoridad propone suspender o reactivar |
| `anclar CONC ARCHIVO` | Registra en la cadena el SHA-256 de un documento (el archivo no sale de la computadora) |
| `propuestas`, `cofirmar ID` | El Auditor ve y firma las acciones críticas |
| `vigilar` | El nodo del Auditor reporta la falta de heartbeat |
| `verificar` | Revisa el archivo local de la cadena, bloque por bloque |
| `alterar-bloque N` | Altera un bloque del archivo local (para demostrar el rechazo) |
| `verificar-documento ARCHIVO` | Compara un archivo con los hashes anclados |
| `reporte CONC ARCHIVO`, `verificar-reporte ARCHIVO` | Exporta y verifica el reporte de cumplimiento |
| `minar si\|no\|ahora`, `aislar`, `reconectar` | Controles para demostrar bifurcaciones |

Las acciones críticas (`asignar-cuota`, `suspender`, `reactivar`) necesitan **dos firmas**: la Autoridad propone y el Auditor cofirma. Sin la segunda firma no entran a ningún bloque.

### Simulador

Modo manual: `abrir N`, `cerrar`, `sabotaje [carcasa|magnetico]`, `cortar`, `restaurar`, `fuga LITROS`, `estado`.

Modo automático, reproducible con la misma semilla:

```bash
python -m agua simulador --nodo vazquez --escenario agotar-cuota --semilla 2026
```

Escenarios: `normal`, `agotar-cuota`, `sabotaje`, `desconexion`, `tx-alterada`.

### Shamir: repartir y recuperar la llave de la Autoridad

```bash
python -m agua shamir repartir --llave autoridad
```

Crea 3 archivos en `llaves/partes/`, cada uno cifrado con la contraseña de su custodio (cada custodio teclea la suya). Con 2 se recupera:

```bash
python -m agua shamir recuperar --llave autoridad llaves/partes/autoridad.parte-1.json llaves/partes/autoridad.parte-3.json
```

`python -m agua shamir verificar ARCHIVO` comprueba una parte (Feldman) sin reconstruir nada.

### Verificar un reporte sin tener la cadena

```bash
python -m agua verificar-reporte reporte.json
```

Sólo necesita `config/genesis.json`.

---

## 5. Estructura

```
agua/        código (14 módulos, comentados en español)
pruebas/     71 pruebas con unittest (21 son de regresión de la auditoría)
config/      genesis.json, publicas/, red.ejemplo.json
scripts/     instalar, arrancar_nodo, arrancar_simulador, demo_local, pruebas (.sh y .bat)
llaves/      keystores cifrados            (no se sube)
datos/       copia local de la cadena      (no se sube)
```

Cada nodo guarda su cadena en `datos/NOMBRE/cadena.json`. Al arrancar la valida completa; si alguien la editó, la aparta y pide la cadena a los pares. El saldo y el estado **no se guardan**: se recalculan recorriendo los bloques.

---

## 6. Problemas frecuentes

| Síntoma | Causa y arreglo |
|---|---|
| `se rechazó a alguien que decía ser «X» sin poder probarlo` | La llave `nodo-X` de esa computadora no es la del génesis (se regeneraron llaves). Hay que rehacer el génesis con las llaves actuales, los tres. |
| `se rechazó una conexión de otra red` | Los génesis no son iguales. Todos hagan `git pull`; nadie debe volver a ejecutar `genesis`. |
| No aparece `conectado con ...` | Firewall o IP. Ver 3.4 y 3.5. En redes de campus, usar hotspot. |
| `Contraseña incorrecta o archivo alterado` | Contraseña equivocada (no hay forma de recuperarla; para la Autoridad existe Shamir). |
| `Address already in use` | Ya hay un nodo en ese puerto; ciérralo con `salir`. |
| El simulador dice que la concesión no tiene cuota | Falta `asignar-cuota` (Autoridad) y `cofirmar` (Auditor). |
| Los bloques tardan mucho o salen muchas bifurcaciones | Ajustar la dificultad al crear el génesis: `python -m agua genesis --bits 23` (más rápido) o `25` (más lento). |
| Los relojes de las computadoras difieren más de 2 minutos | Sincronizar la hora del sistema; los bloques «del futuro» se rechazan. |

## 7. Límites que conviene decir en la presentación

- **Oráculo:** la cadena garantiza que una lectura no cambió después de firmarse, no que el sensor dijera la verdad. Aquí los sensores son simulados; en la realidad haría falta hardware sellado y auditoría.
- **Red pequeña:** con tres nodos, uno solo puede reunir la mayoría del cómputo. Lo acota que sólo minan nodos listados en el génesis, pero entonces parte de la confianza es organizacional.
- **Código didáctico:** no es de tiempo constante ni está auditado profesionalmente (sólo con IA); el tráfico entre nodos va firmado pero no cifrado.
- **Reporte:** sin un nodo a la mano no se puede saber si quien lo emitió omitió eventos.
