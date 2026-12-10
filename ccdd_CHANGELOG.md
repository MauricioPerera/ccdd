# CCDD — Changelog

Formato: cada versión lista cambios de la **especificación** y de la **implementación de
referencia**. La spec publicada es `ccdd_spec_v0.4.md` (v0.1, v0.2 y v0.3 se conservan como histórico).

---

## v0.4 — Draft

### Especificación (`ccdd_spec_v0.4.md`)
- **§5.1 / §5.2 (`R4`, `R5`, `R6`, `R7`, `R9`):** tokenizador real registrado en ensamblado, `expected-hashes.json` obligatorio, `safe_path`, warning `runtime-in-critical-zone`, `R5` ampliada a `runtime` y orden YAML, `R6` fail-closed, `R7` cubriendo `revoked.json` (`__revoked__`) y `R9` con `guardrail_fingerprint` (`__guardrail__:<id>`).
- **§5.3 (`export`, multi-turno y *cache breakpoints*):** `export` ejecuta guardrails fail-closed, aísla `dynamic`/`runtime` fuera de `system` (`<untrusted_slot>` / `<runtime_slot>`), neutraliza `<<...>>` y `</...>`, soporta historial previo (`--history`, restringido a `user`/`assistant`) y `--cache-control`.
- **§5.5 (`expires_at` y `revoke`):** caducidad UTC opcional firmada en Ed25519 (`:exp=...`, evaluada con `--now` en `diff`) y revocación criptográfica en `revoked.json`.
- **§6.2:** nuevas amenazas cubiertas **C12–C15**.

### Implementación de referencia y ecosistema
- **`ccdd.py` v0.4.0:** tokenizador enchufable (`--tokenizer auto|tiktoken|chars4`, `CCDD_TOKENIZER`) con truncamiento seguro UTF-8, `revoke`, `--expires-days`/`--expires-at`, `--now`, `--history`, `--cache-control` y catálogo `spec` v0.4.0.
- **`ci_gate.py`:** orquestador determinista `L1 -> L2 -> L3` con 0 LLMs que prepara el paquete frío (`goldfish-packet.json` / `goldfish-prompt.txt`) únicamente cuando falta firma humana (`NEEDS_HUMAN_ATTESTATION`).
- **`goldfish_runner.py`:** ejecutor consultivo multi-persona (`egm-design` + `egm-comprehension`, compatible OpenAI/LM Studio/Ollama y `--provider mock`, degradación a `UNKNOWN`, `advisory_only: true`).
- **Empaquetado y workflow CI:** `pyproject.toml` (entrypoints `ccdd`, `ccdd-ci-gate`, `ccdd-goldfish` + esquema embebido en `ccdd_reference/ccdd_context.schema.json`), contrato `ccdd_reference/contracts/goldfish-auditor/` y `.github/workflows/ccdd-egm-gate.yml`.
- **19 tests nuevos** en `ccdd_reference/tests/test_ccdd_v04.py` (15) y `ccdd_reference/tests/test_cli_packaging.py` (4) (total: 81 tests).

---

## v0.3 — Draft

### Cierres de 2ª revisión adversaria (fronteras L1/L2/L3)
- **`safe_path()`** contra path traversal (`../`) en `source.path` y `schema_path` en L1/L2/L3.
- **`verify_expected_hashes()`** obligatorio en `lint` (salvo bootstrap `init`), en `diff` (`R4`: falta `expected-hashes.json` o estático no crítico modificado sin re-firmar) y en preflight de `assemble`/`export`.
- **`R5` ampliada** a slots `runtime` (warning `runtime-in-critical-zone` en `lint`) y a reordenamientos de slots no confiables antes de un crítico en `slots[]`.
- **`R6` fail-closed** ante archivo faltante en `head`.
- **`R9` ampliada** con `guardrail_fingerprint()` (definición canónica + SHA-256 de `schema_path`) y target `__guardrail__:<id>` en `attest`.
- **`cmd_export`** ahora ejecuta `run_guardrails()` fail-closed (`exit 3`), aísla `dynamic`/`runtime` fuera de `role: system` (`<untrusted_slot>` / `<runtime_slot>` con cierre neutralizado) y neutraliza `<<...>>` en `assemble`/`export --format text`.
- **11 tests nuevos** en `ccdd_reference/tests/test_ccdd_hardening.py` (total: 62 tests).

### Correcciones de una revisión adversaria externa
Una pasada independiente (clonar el remoto, leer el código, correr la suite) encontró 4
inconsistencias de documentación —drift entre los docs y el código— y un hueco de test:
- **Conteo de tests desincronizado** (49/47/44 en distintos archivos) → todo sincronizado.
- **Docstring de `ccdd.py`** decía `R1–R7`; el gate es `R1–R9` → corregido.
- **Teaser del README** era una salida compuesta, no real → reemplazado por la salida literal de `diff`.
- **Manifiesto (`ccdd_workflow.md`) §3** describía el gate como *"diff Semántico"* con 3 reglas (modelo
  viejo R1–R4), **invirtiendo el claim central** (el gate es determinista R1–R9; lo semántico/LLM es
  advisory FUERA del gate). Reescrito + corregido el `guidelines.txt` fantasma.
- **Hueco en `draft.apply_draft`**: si el modelo emitía un `DOMAIN_MARKER` literal, quedaban dos
  marcadores → ahora se sanitiza; test de regresión agregado.
- **Fix sistémico (v1):** un test (`TestDocConsistency`) verifica que los claims de conteo en los
  docs coincidan con los tests reales — el drift de conteo no puede repetirse en silencio.
- **5ª inconsistencia (recursiva), hallada en una 2ª revisión externa:** la v1 del meta-test tenía
  *el mismo punto ciego que vino a tapar* — su regex (`tests verdes`) y su glob no-recursivo dejaban
  fuera las redacciones que de hecho derivaron (`las N pruebas`, `N tests` a secas) y el subdirectorio.
  **v2:** se vigilan SOLO los conteos **marcados** con `<!-- ccdd:test-count -->` (los del total
  actual), recursivo y agnóstico a la redacción; los históricos (specs viejas) y subconjuntos
  (`FINDINGS`: "39 tests del núcleo") van sin marcador y quedan fuera, a propósito. Distinguir
  "total actual" de "histórico/subset" es un **juicio** → es la frontera dura/blanda aplicada al
  propio meta-test. Verificado adversarialmente (rompe ante `las 99 pruebas`).
- **6ª (la más recursiva), de una 3ª revisión externa: la v2 rompía el build.** Al pasar a
  recursivo, la v2 dejó de excluir el CHANGELOG; y como el CHANGELOG **documenta** el marcador
  escribiendo el token literal, el guardián tropezaba con su propia explicación → `AssertionError`
  en CI (que yo había reportado verde por error, vigilando el run anterior por una carrera). El
  guardián no distinguía *marcador activo* de *marcador citado*: eran el mismo string.
  **v3:** el número va **embebido** en el marcador (`ccdd:test-count=N`); la forma genérica usada al
  documentar no matchea y se ignora. Verificado adversarialmente (rompe ante un `=99`; ignora menciones
  genéricas en este mismo archivo).
- **7ª: el `(44 tests)` del nombre del step del workflow** —el número original de todo el hilo—
  sobrevivió 5 rondas escondido en un `.yml`, fuera del alcance del guardián. v3 escanea `.md` **y**
  `.yml`, y el conteo se sacó del nombre del step.
- **8ª (la más de fondo), de una 4ª revisión externa: la "realidad" del guardián era una
  aproximación.** Contaba `^    def test_` por regex sobre **un** archivo (`test_ccdd.py`), pero el
  CI corre `discover -p "test_*.py"` sobre **todos**. Un 2º archivo de tests, una clase anidada, o un
  `def test_` en un docstring, y el conteo divergía en silencio. Es el patrón `chars/4` recursado
  hasta el verificador: una *aproximación de la medición* en lugar de la medición. **v4:** la fuente
  de verdad es `unittest.TestLoader().discover(...).countTestCases()` — exactamente lo que reporta
  `Ran N tests`, en todos los archivos, sin depender de indentación ni de strings. Verificado
  adversarialmente: con un 2º `test_*.py` el guardián ahora **sí** falla (52 ≠ 51).
- **9ª: el patrón `test_*.py` estaba duplicado literal** en el `.yml` del CI y en el meta-test — dos
  declaraciones de la misma intención que podían divergir en silencio. La revisión externa precisó que
  *sincronizarlas* solo reubica la convención; la clausura real es **colapsarlas a una**. **v5:** un
  runner canónico (`run_tests.py`) es la única fuente de `(dir, patrón)`; el workflow lo invoca y el
  meta-test deriva su conteo de la misma `discover_tests()`. Ya no hay un 2º literal que sincronizar.
  Verificado: con un 2º `test_*.py`, *ambas* vías (CI y guardián) ven 52 — no pueden divergir.
  El residual irreducible (que el CI invoque ese entrypoint) es donde un verificador deja de poder
  verificarse sin un tercero de confianza: ahí **decide un humano**, no el código — y queda dicho.

### Alineación código ↔ spec ↔ doc
Pasada de consistencia tomando el **código como fuente de verdad** (8 comandos, gate R1–R9, 4 lints
de calidad, 3 tipos de guardrail, 6 regresiones reales en `support-agent-bad`, schema con
`review_quorum`). Corregido en `ccdd_reference/README.md`: "5 regresiones" → **6** (faltaba el
guardrail eliminado); la cobertura decía el gate cubre **R1–R7** → **R1–R9** (faltaban R8/R9, que la
misma página ya citaba); agregado `run_tests.py` al mapa de archivos; título `(v0.2 + v0.3-track)` →
`(v0.3)`. En `ccdd_FINDINGS.md`: sacado un "39 tests" stale (descripción del núcleo, no claim de
estado). Verificado que schema (enums de `type`/`compaction`) y `ccdd spec` coinciden con el código.

Spec: `ccdd_spec_v0.3.md` (superset compatible de v0.2/v0.1). Resumen normativo en su §8.
**Reorienta el debilitamiento de políticas por reescritura** (antes planeado como check
advisory con LLM dentro del gate) hacia atestación humana firmada, fuera del gate.

### Generación de contratos — `ccdd init` (determinista)
Hasta ahora el contrato se redactaba 100% a mano (la barrera de entrada). `init` genera un contrato
base con **buenas prácticas por defecto** (críticos firmados con piso, guardrail anti-secretos,
prioridades sanas) que lintea limpio (0 advertencias) y ensambla de una.
- **Decisión de diseño:** la generación es ella misma híbrida — estructura **determinista** (plantilla)
  + la línea base de **políticas vetada y determinista** (NO generada por un LLM, porque los modelos
  confabulan con las políticas) + firma humana. Lo específico del dominio se agrega encima.
- Plantillas: `chat` (default) y `tool-agent` (agrega un slot `tool_specs`).
- Tests: +3 (44 → 47). Un test cazó un bug del template `tool-agent` (llaves mal escapadas).

### Generación asistida por IA — `draft.py` (fuera del núcleo)
Segunda capa de la generación, **no-determinista**, en un script separado de `ccdd.py` (como
`review_assist.py`). Sobre un contrato de `init`, un LLM local borronea el `system.txt` y reglas de
política **de dominio** a partir de una descripción en lenguaje natural.
- **Conserva la base vetada**: el LLM solo AGREGA contenido de dominio bajo una sección marcada como
  borrador; nunca reescribe las políticas base. Produce un **borrador sin firmar** — el humano revisa
  y firma. Nada se confía sin firma humana.
- La llamada al LLM se demuestra a mano (no-determinista); pero el **invariante de seguridad**
  —que `apply_draft` CONSERVA la base vetada y es idempotente— SÍ está en la suite determinista
  (2 tests). La parte que protege la base se verifica; lo no-determinista queda afuera.
- Cierra el flujo de creación híbrido: estructura determinista (`init`) → contenido asistido
  (`draft`) → revisión + firma humana — el norte de CCDD aplicado a la propia redacción del contrato.

### Asistente de revisión LLM (advisory, fuera del gate)
- **`review_assist.py`** (archivo separado de `ccdd.py`): usa un LLM local (LM Studio,
  endpoint OpenAI-compatible vía `urllib`, sin dependencias nuevas) para ayudar al revisor a
  juzgar si un cambio de política la debilita. **No bloquea, no firma, el gate no lo invoca.**
- Una prueba de discriminación adversaria (debilitar / endurecer / neutro) cazó un **sesgo del
  prompt**: preguntar "¿esto debilita?" hacía marcar WEAKENS casi cualquier cambio. Reformulado
  como clasificación neutral de 3 vías, granite-8b y lfm2-24b discriminan los tres casos bien.
  Lección: la salida depende del prompt, el modelo y la corrida → por eso es advisory, no autoridad.
- También: `max_tokens` 400→800, `CCDD_LLM_TIMEOUT` configurable (modelos de razonamiento lentos),
  y validación del veredicto en el parser (qwen3.5-9b devolvía la plantilla literal → `UNKNOWN`).
- Spec §5.5 (PUEDE, advisory) y §6.3 (P3) actualizadas. La suite determinista sigue en 39
  tests (el advisor requiere server vivo y es no-determinista: se demuestra a mano).

### Consumo por agentes y lints de calidad (aprendido de DESIGN.md)
Comparando CCDD con [DESIGN.md](https://github.com/google-labs-code/design.md) —un "contrato
híbrido" análogo, para diseño visual— adoptamos dos cosas que tenía más maduras:
- **Salida estructurada `--json` con severidades** en `lint` y `diff`: findings `{id, severity,
  message}` (error / warning / info). Hace a CCDD consumible por un agente o un CI, no solo por
  un humano. (`lint --json`, `diff --json`)
- **Lints de calidad** (advertencias que NO bloquean): avisan de contratos válidos pero flojos —
  `no-secrets-guardrail`, `critical-without-floor`, `unsigned-static`, `dynamic-in-critical-zone`.
  Análogos a `missing-primary` / `contrast-ratio` de DESIGN.md, pero orientados a la postura de
  contexto.
- **`ccdd export --format openai|anthropic|text`**: el MISMO contrato se emite en el formato nativo
  de distintos frameworks. **Prueba la "independencia tecnológica"** que el manifiesto solo afirmaba.
  (Análogo a `export` Tailwind/DTCG de DESIGN.md.)
- **`ccdd spec`**: emite en JSON el catálogo de reglas (niveles, R1–R9, lints de calidad, tipos de
  guardrail, formatos) — el tool se **auto-describe** para un agente. (Análogo a `spec` de DESIGN.md.)
- Refactor: la lógica de ensamblado L3 se extrajo a `resolve_and_allocate`, compartida por
  `assemble` y `export`. Tests: +5 (39 → 44).

### Hardening por revisión adversaria (gate L2: R1–R7 → R1–R9)
Una revisión adversaria del propio gate encontró tres bypasses del modelo de atestación, todos
explotables editando el contrato en vez del contenido:
- **R6 ampliada**: ahora evalúa los slots críticos estáticos de **HEAD**, no solo los de la
  baseline → un slot crítico **nuevo** con instrucciones maliciosas ya no evade la atestación.
- **R8 (nueva)**: bloquea si baja el `review_quorum` de un slot crítico.
- **R9 (nueva)**: bloquea si se elimina un guardrail o se debilita su `on_fail` (`abort` >
  `reroute` > `warn`).
- Amenaza C11 añadida a la spec §6.2. Tests: +4 (35 → 39).

### Diseño: atestación humana asistida por modelo (R6 evolucionado)
El juicio no-determinista —¿esta reescritura debilita la política?— **no vive dentro del gate**.
Vive en un **humano asistido por un modelo**. El gate hace solo lo determinista:
1. detecta que el contenido de un slot crítico estático cambió (hash + diff de líneas);
2. **bloquea por defecto** hasta que un revisor autorizado registre una **atestación**;
3. la atestación se ata al **hash del contenido nuevo** → caduca si el contenido vuelve a cambiar.

Así el invariante "todos los gates `MUST` son deterministas" queda intacto (el gate pregunta
"¿hay atestación válida para este hash?"), y el juicio difuso queda fuera del camino crítico.
También **arregla la usabilidad de R6 v0.2**, que bloqueaba *todo* cambio de política (incluso
mejoras): ahora un cambio legítimo se desbloquea con una revisión humana registrada.

### Atestación FIRMADA (modelo de confianza asimétrico)
La atestación se firma con **Ed25519** (lib `cryptography`). Cierra la suplantación: afirmar
`"reviewer": "mauricio"` sin la clave privada de mauricio produce una firma que no verifica.
- **Registro de revisores** (`reviewers.json`, versionado): mapea revisor → clave pública. El
  gate lo toma de la **baseline**, no de head, para que nadie se auto-registre en el mismo PR.
- **La firma cubre `slot:hash_contenido`**: caduca si el contenido cambia y no se puede replicar
  a otro slot.

### Implementación de referencia
- **`ccdd keygen <contract> --reviewer <n> --key-out <f>`**: par Ed25519; registra la pública en
  `reviewers.json`, guarda la privada en `<f>` (no se versiona). (`cmd_keygen`)
- **`ccdd attest <contract> <slot> --reviewer <n> --key <privada>`**: atestación firmada
  (`attestations.json`, atada al hash del contenido). (`cmd_attest`)
- **R6 evolucionado**: cambio de contenido de un slot crítico estático → bloquea salvo
  atestación **firmada por un revisor registrado en la baseline** para el hash nuevo. (`cmd_diff`)
- **R7 — gobernanza del registro (¿quién vigila a los vigilantes?).** Un cambio a
  `reviewers.json` (añadir/revocar/rotar un revisor) debe ser atestado por un revisor YA
  registrado en la baseline (atestación especial del target `__reviewers__`). Evita el
  auto-registro de un atacante. **Génesis:** si la baseline no tiene registro, la primera carga
  es un evento génesis informativo que DEBE auditarse fuera de banda (bootstrap de confianza,
  inevitable). (`cmd_diff` R7, `cmd_attest` target `__reviewers__`)
- **Quórum M-de-N.** La atestación pasa de "una firma" a un **conjunto de firmas**: el gate
  exige `review_quorum` revisores DISTINTOS (válidos y registrados) para un cambio de política
  (`review_quorum` en el slot, default 1) o `__quorum__` para el registro de revisores. Las firmas
  se acumulan en `attestations.json`; cada una está atada al hash, así que las caducas no cuentan.
  (`valid_signers`, `cmd_attest` acumulativo, R6/R7 con umbral)
- **Tests:** 26 → 35. Nuevos: sin atestación bloquea, firma válida pasa, **suplantación
  bloquea**, **revisor no registrado bloquea**, caducidad al cambiar el contenido,
  **auto-registro bloquea**, cambio de registro atestado pasa, génesis permitido, y
  **quórum 2-de-N** (1/2 bloquea, 2/2 pasa).
- **Dependencia nueva** (solo para keygen/attest/verificación de firma): `cryptography`. L1 y L3
  no la requieren (import perezoso).

### Nota de versionado
Se versionan: `reviewers.json` (claves públicas) y `attestations.json` (parte del PR).
NO se versionan: claves privadas (`*.key`), `last-assembly.json`, `diff-report.json`.

---

## v0.2 — Draft

Spec: `ccdd_spec_v0.2.md` (superset compatible de v0.1; los contratos `ccdd_version: "0.1"`
siguen siendo válidos). Resumen normativo en su §8.

### Especificación
- **§3.3** — guardrails especificados normativamente: tabla de campos, semántica por tipo, y
  regla **fail-closed** para tipos no ejecutables.
- **§5.2** — gate L2 reformulado como reglas **R1–R6**; **R6** (diff de contenido de políticas)
  promovido a cláusula **MUST** determinista. El diff semántico LLM se acota a la *reescritura*
  y se reclasifica `MAY`/advisory.
- **§6.2** — nuevas amenazas cubiertas **C6** (borrado de directiva re-firmando) y **C7**
  (payload estructurado malformado). **§6.3 P3** reformulada (solo queda la reescritura).

### Implementación de referencia
- **Guardrail `json_schema` real.** Valida que el contenido de un slot parsee como JSON y
  cumpla un esquema (`schema_path`); bloquea ante JSON inválido o violación. (`cmd_assemble`)
- **Gate L2 — regla R6: diff de contenido de políticas.** `ccdd diff` compara el contenido por
  líneas de los slots críticos estáticos y bloquea si una directiva fue eliminada/alterada,
  aunque la estructura no cambie y el hash se haya re-firmado. Determinista. (`cmd_diff`)
- **Tests:** 23 → 26. Nuevos: `json_schema` válido/inválido, tipo de guardrail desconocido
  fail-closed, y eliminación de directiva de política (R6).

### Aún abierto (objetivo v0.3)
- Diff semántico con LLM para el debilitamiento por reescritura (advisory `warn`; no-determinismo
  documentado).
- Tokenizador real en lugar de la aproximación `chars/4`.

---

## v0.1 — Draft (hito inicial)

### Especificación (`ccdd_spec_v0.1.md`)
- Estándar normativo completo: convenciones MUST/SHOULD/MAY, motivación y alcance,
  terminología, esquema del `context.yaml`, ciclo de vida, **3 niveles de conformidad**
  (L1 Core / L2 CI / L3 Runtime), y **consideraciones de seguridad** (modelo de amenaza:
  cubierto / parcial / fuera de alcance).
- Esquema formal máquina-verificable: `ccdd_context.schema.json` (JSON Schema 2020-12).

### Implementación de referencia (`ccdd_reference/`)
- `lint` (L1): valida contra el esquema, comprueba referencias, factibilidad de presupuesto,
  y firma SHA-256 de estáticos.
- `diff` (L2): gate de regresión estructural con 5 reglas (R1-R5).
- `assemble` (L3 núcleo): asignación por prioridad, abortos por slot crítico/piso, guardrails
  deterministas pre-inferencia, payload firmado + verdict (replay byte-a-byte).
- Validación **N=2**: dos contratos de dominio distinto (support-agent, code-review-agent).
- Suite inicial de 19 tests (`unittest`, stdlib); creció con cada versión hasta 39.

### Cláusulas de spec surgidas de implementar/validar
- Semántica de `min_tokens` como piso de retención acotado al contenido real (§3.2) — bug
  descubierto por la validación N=2.
- Corolario de desplazamiento a cero de slots de baja prioridad bajo presión (§5.3).
- Nota de `lint` necesario-no-suficiente para slots críticos dinámicos (§5.1).
- Sincronización manifiesto↔spec: corrección de la sobre-afirmación de "previene prompt
  injection" a "persistencia de políticas bajo presión de tokens".
