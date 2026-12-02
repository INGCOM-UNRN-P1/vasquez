# Changelog

Todos los cambios notables de este proyecto se documentan en este archivo.
Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/);
versiones según [SemVer](https://semver.org/lang/es/).

## [2027-A.0] - 2026-12-02

### Agregado

- **plan**: `vasquez plan` genera la matriz de escenarios de fallo (Ola 22, QoL #1000) (`4addd6f`)
- **fallos**: plan en YAML, lecturas parciales y errno elegido por escenario (QoL #991, #994, #1000) (`73728ba`)

### Cambiado

- **cli**: tomar el contrato de línea de comandos y los textos en español de yutani (N-ECO-14) (`a91375f`)

### Corregido

- **mensajes**: unificar términos con el apunte (lazo, tiempo límite, falla) (`23d9479`)
- **enlace**: un .h no se informa como binario ya compilado (N-VASQUEZ-03) (`7a2bb41`)
- **errores**: reconocer el WinMain de MinGW como «falta el archivo con main» (N-VASQUEZ-03) (`d507c26`)
- **cli**: --cflags conserva las barras invertidas de las rutas de Windows (N-VASQUEZ-03) (`93b8391`)

### Documentación

- **readme**: actualizar información de contacto (`1d42e85`)
- **readme**: regenerar la referencia de comandos (plan) (`d54170e`)
- **readme**: códigos de salida y salida JSON en la referencia generada (N-ECO-09) (`c24dd09`)
- **manual**: instalar desde git y no desde la ruta local del docente (N-ECO-21) (`4bc5fbf`)
- **readme**: referencia generada de requisitos por sistema y comandos (N-ECO-09) (`36094d7`)

### Mantenimiento

- **workflows**: actualizar actions a versiones con Node.js 24 (`92b8896`)
- **deps**: actualizar pin de yutani a 6e42d7ab (`59ebe20`)
- **deps**: apuntar yutani a INGCOM-UNRN (`d2a75e8`)
- **mypy**: tipos del paquete sin errores y exigidos en el CI (`c0e2784`)
- **ruff**: reglas B (bugbear, sin B008) corregidas y exigidas en el CI (`4f91c27`)
- **deps**: sube yutani a cf49348 (problemas de YAML en español) y alinea fijaciones (`709dd05`)
- **deps**: subir yutani a 31f79c9 (taxonomía común de hallazgos) (`cf81554`)
- **deps**: subir yutani a 4b99a42 (N-ECO-14) (`6cce7d6`)
- **cli**: comparar el error de --cflags sin los códigos ANSI que agrega Typer en el CI (`99fde7e`)

## [0.2.0] - 2026-09-28

Primera versión con registro de cambios; lo anterior está en el historial de git.

### Agregado

- **check**: evaluar proyectos de varios archivos y explicar los errores de compilación (N-VASQUEZ-02, N-ECO-05) (`c6058a0`)
- **cli**: cumplir el contrato de línea de comandos de LINEAMIENTOS §3.2 (N-ECO-04) (`888309f`)
- **core**: soportar Windows nativo mediante interceptación en enlace (`b3290e8`)

### Corregido

- **check**: rechazar con un mensaje los archivos que no son fuente ni ejecutable (N-ECO-05) (`27731ec`)
- **cli**: forzar UTF-8 en la salida redirigida bajo Windows (`061d0c9`)

### Documentación

- agregar el texto de la licencia GPL-3.0-or-later que declara pyproject (N-ECO-06) (`d85d248`)
- incorporar manual de uso integral y referencia tecnica (vasquez) (`ad8ef5c`)

### Mantenimiento

- **calidad**: verificar errores de Python y dependencias vulnerables (N-ECO-08, N-ECO-13) (`e111b2a`)
- **deps**: mover las dependencias de desarrollo a dependency-groups (N-ECO-07) (`b73fce6`)
- actualizar uv.lock con extra dev (`a145e31`)
- omitir en Windows el escenario de posix_memalign (`4adf46d`)
- **core**: corregir comentario duplicado en crash_classifier (`91b9256`)
- agregar job Windows con GCC UCRT64 de MSYS2 para la vía de enlace (vasquez) (`3df9f2a`)
