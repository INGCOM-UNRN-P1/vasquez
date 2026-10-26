"""CLI principal de VASQUEZ."""

from __future__ import annotations
import os
import sys
import json
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional
import typer
from yutani.cli import crear_app
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from vasquez import __version__
from vasquez.core.models import RobustnessReport, FaultConfig, FaultType, FaultRunResult
from vasquez.core.fault_runner import evaluate_robustness, run_single_fault_scenario
from vasquez.core.doctor import ejecutar_diagnostico_doctor
from vasquez.core.errores import ErrorDeCompilacion, ErrorVasquez, pista_de_compilacion


def _forzar_utf8(stream) -> None:
    """En Windows, pasa a UTF-8 un flujo redirigido (archivo, pipe, CI) que usa la página de códigos ANSI.

    La consola de Windows ya escribe en UTF-16 sin importar la codificación; pero al redirigir,
    Python usa cp1252 y no puede codificar símbolos como '✓' o '❌', abortando con UnicodeEncodeError.
    """
    if sys.platform != "win32" or stream is None:
        return
    encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
    if encoding != "utf8" and hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")


_forzar_utf8(sys.stdout)
_forzar_utf8(sys.stderr)

# Contrato de línea de comandos del ecosistema (-h/--help, --version/-v, errores de datos como
# mensajes) y textos de Typer en español, desde yutani (N-ECO-14).
app = crear_app(
    "vasquez",
    __version__,
    "Motor de inyección de fallos de entorno y hardware en C vía LD_PRELOAD",
    add_completion=True,
    no_args_is_help=False,
)
console = Console()
err_console = Console(stderr=True)

# Códigos de salida de inject/check, stress y report.
SALIDA_ROBUSTO, SALIDA_NO_ROBUSTO, SALIDA_NO_EVALUABLE = 0, 1, 2

AYUDA_FUENTES = "Fuente(s) .c del programa (el que tiene main y sus módulos) o un binario ya compilado."
AYUDA_INCLUDE = "Carpeta de headers para gcc (como -I); se puede repetir."
AYUDA_CFLAGS = "Flags adicionales para gcc, entre comillas (por ejemplo: \"-std=c11 -DDEBUG\")."


def _dividir_cflags(cflags: str, windows: bool = os.name == "nt") -> List[str]:
    """Divide --cflags como lo haría un shell.

    En Windows la barra invertida separa carpetas (`-IC:\\tp1\\include`) y shlex la tomaba
    como escape: la ruta llegaba a gcc sin separadores. Se duplica antes de dividir.
    """
    return shlex.split(cflags.replace("\\", "\\\\") if windows else cflags)


def _flags_de_compilacion(incluir: Optional[List[Path]], cflags: str) -> List[str]:
    try:
        extra = _dividir_cflags(cflags or "")
    except ValueError as error:
        raise typer.BadParameter(f"--cflags mal formado: {error}.", param_hint="--cflags") from None
    return [f"-I{d}" for d in incluir or []] + extra


def _evaluar(
    fuentes: List[Path],
    scenarios: Optional[List[FaultConfig]],
    input_data: str = "",
    incluir: Optional[List[Path]] = None,
    cflags: str = "",
) -> RobustnessReport:
    """Compila y evalúa; si el programa no se puede evaluar, lo explica y sale con 2 (N-VASQUEZ-02)."""
    flags = _flags_de_compilacion(incluir, cflags)
    try:
        return evaluate_robustness(fuentes[0], scenarios=scenarios, input_data=input_data,
                                   fuentes_extra=fuentes[1:], cflags=flags)
    except ErrorDeCompilacion as error:
        nombres = ", ".join(f.name for f in error.fuentes)
        err_console.print(f"[bold red]Error:[/bold red] {escape(nombres)} no compila; VASQUEZ necesita un programa que compile.")
        err_console.print(escape(error.salida), highlight=False)
        pista = pista_de_compilacion(error.salida)
        if pista:
            err_console.print(f"[yellow]Pista:[/yellow] {escape(pista)}")
    except ErrorVasquez as error:
        err_console.print(f"[bold red]Error:[/bold red] {escape(str(error))}")
    raise typer.Exit(code=SALIDA_NO_EVALUABLE)


def generar_seccion_markdown(report: RobustnessReport) -> str:
    """Genera sección de inyección de fallos y programación defensiva para Dredd."""
    status = "ok" if report.passed else "fail"
    lines = [
        f"<!-- dredd-section: vasquez, tool=vasquez, version=1.0.0, status={status} -->\n",
        "## Inyección de Fallos y Programación Defensiva (Vasquez)\n",
    ]
    lines.append(f"- **Archivo analizado:** `{Path(report.target_binary).name}`")
    lines.append(f"- **Escenarios inyectados:** {report.total_scenarios_tested}")
    lines.append(f"- **Crashes / Fallos de control:** {report.crashed_scenarios_count}\n")
    if report.passed:
        lines.append("> [!TIP]\n> **Manejo Defensivo Verificado:** El código manejó correctamente los retornos `NULL` de malloc/fopen sin crashear ni corromper memoria.\n")
    else:
        lines.append("> [!WARNING]\n> **Vulnerabilidad de Robustez:** Se detectaron accesos desprotegidos ante fallas del sistema operativo o falta de memoria.\n")
        lines.append("| Fallo Inyectado | Invocación # | Categoría | Estado | Retorno / Señal | Diagnóstico |")
        lines.append("| :--- | :---: | :--- | :---: | :---: | :--- |")
        for r in report.results:
            st = "✓ MANEJADO" if r.handled_gracefully else "❌ CRASH"
            ret_s = f"`Signal: {r.signal_name}`" if r.signal_name else f"`Exit: {r.exit_code}`"
            cat_s = (r.crash_category or "N/A").replace("|", "&#124;")
            diag_limpio = r.diagnosis.replace("|", "&#124;")
            lines.append(f"| `{r.fault_config.fault_type.value}` | {r.fault_config.fail_at_invocation} | `{cat_s}` | **{st}** | {ret_s} | {diag_limpio} |")
        lines.append("")
    return "\n".join(lines)


from vasquez.core.constants import ERRNO_MAP  # noqa: E402 — antes vivía acá; lo usa también core/plan.py


def parse_fault_spec(
    faults_str: str,
    cascade: bool = False,
    garbage_memory: bool = False,
    poison_byte: int = 0xA5,
    audit_free_null: bool = False,
    trace: bool = False,
    check_leaks: bool = False,
) -> List[FaultConfig]:
    """Parsea una especificación de fallos separada por comas (ej. 'malloc:1,write:ENOSPC').

    Lanza typer.BadParameter ante tokens no reconocidos o valores inválidos.
    """
    scenarios: List[FaultConfig] = []
    base_kwargs: Dict[str, Any] = {
        "cascade_failures": cascade,
        "garbage_memory": garbage_memory,
        "poison_byte": poison_byte,
        "audit_free_null": audit_free_null,
        "enable_trace": trace or audit_free_null,
        "check_leaks": check_leaks,
    }

    tipos_validos = {
        "malloc", "calloc", "realloc", "strdup", "posix_memalign",
        "fopen", "fwrite", "write", "fread", "fclose", "fread_corto", "short_read",
        "cascade", "cascada", "garbage", "poison", "basura",
        "free_null", "free_null_audit"
    }

    for raw_item in faults_str.split(","):
        item = raw_item.strip()
        if not item:
            continue
        parts = item.split(":")
        f_type_str = parts[0].lower()
        val_str = parts[1].strip() if len(parts) > 1 else ""

        if f_type_str not in tipos_validos:
            raise typer.BadParameter(
                f"Tipo de fallo desconocido en --faults: '{f_type_str}'. "
                f"Opciones válidas: {', '.join(sorted(tipos_validos))}."
            )

        f_num = 1
        errno_val = 12
        # `tipo:N:ERRNO`: en qué llamada falla y con qué errno (QoL #994).
        if len(parts) > 2:
            nombre_errno = parts[2].strip().upper()
            if nombre_errno not in ERRNO_MAP:
                raise typer.BadParameter(f"errno desconocido '{parts[2]}' en '{item}'. Válidos: {', '.join(sorted(ERRNO_MAP))}.")
            errno_val = ERRNO_MAP[nombre_errno]
        if val_str:
            if val_str.isdigit():
                f_num = int(val_str)
            elif val_str.upper() in ERRNO_MAP:
                errno_val = ERRNO_MAP[val_str.upper()]
                f_num = 0 if f_type_str in ("fwrite", "write") else 1
            else:
                raise typer.BadParameter(
                    f"Valor inválido '{val_str}' para fallo '{f_type_str}'. Debe ser número entero o código errno (ej. ENOSPC)."
                )

        if f_type_str == "malloc":
            scenarios.append(FaultConfig(fault_type=FaultType.MALLOC_FAIL, fail_at_invocation=f_num, **base_kwargs))
        elif f_type_str == "calloc":
            scenarios.append(FaultConfig(fault_type=FaultType.CALLOC_FAIL, fail_at_invocation=f_num, fail_calloc_at=f_num, **base_kwargs))
        elif f_type_str == "realloc":
            scenarios.append(FaultConfig(fault_type=FaultType.REALLOC_FAIL, fail_at_invocation=f_num, fail_realloc_at=f_num, **base_kwargs))
        elif f_type_str == "strdup":
            scenarios.append(FaultConfig(fault_type=FaultType.STRDUP_FAIL, fail_at_invocation=f_num, **base_kwargs))
        elif f_type_str == "posix_memalign":
            scenarios.append(FaultConfig(fault_type=FaultType.POSIX_MEMALIGN_FAIL, fail_at_invocation=f_num, fail_posix_memalign_at=f_num, **base_kwargs))
        elif f_type_str in ("cascade", "cascada"):
            scenarios.append(FaultConfig(fault_type=FaultType.CASCADE, fail_at_invocation=f_num, **{**base_kwargs, "cascade_failures": True}))
        elif f_type_str in ("garbage", "poison", "basura"):
            scenarios.append(FaultConfig(fault_type=FaultType.GARBAGE_MEMORY, fail_at_invocation=-1, **{**base_kwargs, "garbage_memory": True}))
        elif f_type_str in ("free_null", "free_null_audit"):
            scenarios.append(FaultConfig(fault_type=FaultType.AUDIT_FREE_NULL, fail_at_invocation=f_num, **{**base_kwargs, "audit_free_null": True, "enable_trace": True}))
        elif f_type_str == "fopen":
            scenarios.append(FaultConfig(fault_type=FaultType.FOPEN_FAIL, fail_at_invocation=f_num, errno_value=errno_val if (val_str.upper() in ERRNO_MAP or len(parts) > 2) else 13, cascade_failures=cascade, enable_trace=trace or audit_free_null))
        elif f_type_str in ("fwrite", "write"):
            fail_bytes = 0 if val_str.upper() == "ENOSPC" else f_num
            scenarios.append(FaultConfig(fault_type=FaultType.FWRITE_FAIL, fail_after_bytes=fail_bytes, errno_value=errno_val, cascade_failures=cascade, enable_trace=trace or audit_free_null))
        elif f_type_str == "fread":
            scenarios.append(FaultConfig(fault_type=FaultType.FREAD_FAIL, fail_at_invocation=f_num, errno_value=errno_val, cascade_failures=cascade, enable_trace=trace or audit_free_null))
        elif f_type_str == "fclose":
            scenarios.append(FaultConfig(fault_type=FaultType.FCLOSE_FAIL, fail_at_invocation=f_num, errno_value=errno_val, cascade_failures=cascade, enable_trace=trace or audit_free_null))
        elif f_type_str in ("fread_corto", "short_read"):
            scenarios.append(FaultConfig(fault_type=FaultType.FREAD_SHORT, fail_at_invocation=-1, short_read_items=f_num, enable_trace=trace or audit_free_null))

    return scenarios


def build_cli_scenarios(
    faults_str: Optional[str] = None,
    fail_malloc_at: Optional[int] = None,
    fail_malloc_prob: Optional[float] = None,
    fail_realloc_at: Optional[int] = None,
    fail_calloc_at: Optional[int] = None,
    fail_posix_memalign_at: Optional[int] = None,
    cascade: bool = False,
    audit_free_null: bool = False,
    garbage_memory: bool = False,
    poison_byte: int = 0xA5,
    fail_write_after: Optional[int] = None,
    trace: bool = False,
    check_leaks: bool = False,
) -> List[FaultConfig]:
    """Construye la lista unificada de escenarios a partir de las opciones CLI."""
    base_kwargs: Dict[str, Any] = {
        "cascade_failures": cascade,
        "audit_free_null": audit_free_null,
        "garbage_memory": garbage_memory,
        "poison_byte": poison_byte,
        "enable_trace": trace or audit_free_null,
        "check_leaks": check_leaks,
    }
    scenarios: List[FaultConfig] = []

    if fail_malloc_at is not None:
        scenarios.append(FaultConfig(fault_type=FaultType.MALLOC_FAIL, fail_at_invocation=fail_malloc_at, **base_kwargs))
    if fail_realloc_at is not None:
        scenarios.append(FaultConfig(fault_type=FaultType.REALLOC_FAIL, fail_at_invocation=fail_realloc_at, fail_realloc_at=fail_realloc_at, **base_kwargs))
    if fail_calloc_at is not None:
        scenarios.append(FaultConfig(fault_type=FaultType.CALLOC_FAIL, fail_at_invocation=fail_calloc_at, fail_calloc_at=fail_calloc_at, **base_kwargs))
    if fail_posix_memalign_at is not None:
        scenarios.append(FaultConfig(fault_type=FaultType.POSIX_MEMALIGN_FAIL, fail_at_invocation=fail_posix_memalign_at, fail_posix_memalign_at=fail_posix_memalign_at, **base_kwargs))
    if fail_malloc_prob is not None:
        scenarios.append(FaultConfig(fault_type=FaultType.PROBABILISTIC, fail_probability=fail_malloc_prob, **base_kwargs))
    if cascade and not scenarios:
        scenarios.append(FaultConfig(fault_type=FaultType.CASCADE, fail_at_invocation=1, **{**base_kwargs, "cascade_failures": True}))
    if garbage_memory and not scenarios:
        scenarios.append(FaultConfig(fault_type=FaultType.GARBAGE_MEMORY, fail_at_invocation=-1, **{**base_kwargs, "garbage_memory": True}))
    if audit_free_null and not scenarios:
        scenarios.append(FaultConfig(fault_type=FaultType.AUDIT_FREE_NULL, fail_at_invocation=1, **{**base_kwargs, "audit_free_null": True, "enable_trace": True}))
    if fail_write_after is not None:
        scenarios.append(FaultConfig(fault_type=FaultType.FWRITE_FAIL, fail_after_bytes=fail_write_after, **base_kwargs))

    if faults_str:
        scenarios.extend(parse_fault_spec(
            faults_str,
            cascade=cascade,
            garbage_memory=garbage_memory,
            poison_byte=poison_byte,
            audit_free_null=audit_free_null,
            trace=trace,
            check_leaks=check_leaks,
        ))

    return scenarios


@app.command("inject")
@app.command("check")
def inject(
    fuentes: List[Path] = typer.Argument(..., help=AYUDA_FUENTES, exists=True, dir_okay=False),
    incluir: Optional[List[Path]] = typer.Option(None, "-I", "--include", help=AYUDA_INCLUDE),
    cflags: str = typer.Option("", "--cflags", help=AYUDA_CFLAGS),
    faults_str: Optional[str] = typer.Option(None, "--faults", "-f", help="Especificación: 'malloc:1,malloc:2,fopen:1,fwrite:1024,write:ENOSPC'"),
    fail_malloc_at: Optional[int] = typer.Option(None, "--fail-malloc-at", help="Fallar en la llamada N a malloc."),
    fail_malloc_prob: Optional[float] = typer.Option(None, "--fail-malloc-prob", help="Probabilidad de fallo en malloc (0.0 a 1.0)."),
    fail_realloc_at: Optional[int] = typer.Option(None, "--fail-realloc-at", help="Fallar en la llamada N a realloc devolviendo NULL (Mejora 11)."),
    fail_calloc_at: Optional[int] = typer.Option(None, "--fail-calloc-at", help="Fallar en la llamada N a calloc devolviendo NULL (Mejora 16)."),
    fail_posix_memalign_at: Optional[int] = typer.Option(None, "--fail-posix-memalign-at", help="Fallar en la llamada N a posix_memalign con ENOMEM (Mejora 16)."),
    cascade: bool = typer.Option(False, "--cascade", "--cascade-failures", help="Habilitar modo fallo en cascada (tras el primer error, todas las llamadas fallan) (Mejora 17)."),
    audit_free_null: bool = typer.Option(False, "--audit-free-null", help="Auditar invocaciones inocuas a free(NULL) en ramas de limpieza (Mejora 20)."),
    garbage_memory: bool = typer.Option(False, "--garbage-memory", "--poison-memory", help="Rellenar bloques con patrón de memoria basura (0xA5) para detectar lecturas sin inicializar (Mejora 25)."),
    poison_byte: int = typer.Option(0xA5, "--poison-byte", help="Valor byte para envenenamiento de memoria (por defecto 0xA5 / 165)."),
    fail_write_after: Optional[int] = typer.Option(None, "--fail-write-after", help="Simular disco lleno tras N bytes escritos."),
    trace: bool = typer.Option(False, "--trace", help="Habilitar registro detallado de funciones interceptadas."),
    check_leaks: bool = typer.Option(False, "--check-leaks", help="Verificar que no haya fugas de memoria en caminos de error."),
    input_data: str = typer.Option("", "--input", "-i", help="Entrada estándar (stdin)"),
    json_output: bool = typer.Option(False, "--json", help="Emitir salida en formato JSON estructurado"),
    output_md: Optional[Path] = typer.Option(None, "--md", "--output-md", help="Generar sección de reporte en formato Markdown para fusión en Dredd."),
    plan: Optional[Path] = typer.Option(None, "--plan", help="Plan de fallos en YAML (vasquez.scenario.yaml). Sin --plan ni otros escenarios, se usa el que esté junto al primer fuente.", exists=True, dir_okay=False),
):
    """Inyecta fallos controlados (malloc/calloc/realloc NULL, cascada, memoria basura) evaluando la resiliencia del código C.

    Sale con 0 si el programa resiste todos los fallos, 1 si alguno lo hace caer y 2 si no se pudo
    evaluar (por ejemplo, porque no compila).
    """
    scenarios = build_cli_scenarios(
        faults_str=faults_str,
        fail_malloc_at=fail_malloc_at,
        fail_malloc_prob=fail_malloc_prob,
        fail_realloc_at=fail_realloc_at,
        fail_calloc_at=fail_calloc_at,
        fail_posix_memalign_at=fail_posix_memalign_at,
        cascade=cascade,
        audit_free_null=audit_free_null,
        garbage_memory=garbage_memory,
        poison_byte=poison_byte,
        fail_write_after=fail_write_after,
        trace=trace,
        check_leaks=check_leaks,
    )

    from vasquez.core.plan import PlanInvalido, cargar_plan, plan_junto_a

    plan = plan or (None if scenarios else plan_junto_a(fuentes[0]))
    if plan is not None:
        try:
            scenarios = scenarios + cargar_plan(plan)
        except PlanInvalido as exc:
            err_console.print(f"[bold red]Plan de fallos inválido:[/bold red] {exc}")
            raise typer.Exit(code=2) from exc
        if not json_output:
            err_console.print(f"[dim]Plan de fallos: {plan} ({len(scenarios)} escenarios).[/dim]")

    report = _evaluar(fuentes, scenarios if scenarios else None, input_data, incluir, cflags)
    target = fuentes[0]

    if output_md:
        md_text = generar_seccion_markdown(report)
        output_md.parent.mkdir(parents=True, exist_ok=True)
        output_md.write_text(md_text, encoding="utf-8")
        console.print(f"[bold green]✓ Sección Markdown generada en:[/bold green] {output_md}")
        raise typer.Exit(code=0 if report.passed else 1)

    if json_output:
        print(json.dumps(report.model_dump(), indent=2, ensure_ascii=False))
        if not report.passed:
            raise typer.Exit(code=1)
        return

    table = Table(title=f"Evaluación de Robustez ante Inyección de Fallos ({target.name})", show_header=True, header_style="bold red")
    table.add_column("Escenario de Fallo", style="cyan")
    table.add_column("Llamada # / Config", style="dim", justify="right")
    table.add_column("Categoría", style="magenta")
    table.add_column("Estado", style="bold")
    table.add_column("Código / Señal", style="yellow")
    table.add_column("Diagnóstico de Robustez", style="white")

    for r in report.results:
        status_str = "[green]MANEJADO ✓[/green]" if r.handled_gracefully else "[red]CRASH ✗[/red]"
        exit_str = f"Signal: {r.signal_name}" if r.signal_name else f"Exit: {r.exit_code}"
        call_info = str(r.fault_config.fail_at_invocation) if r.fault_config.fail_at_invocation > 0 else f"prob={r.fault_config.fail_probability}"
        cat_info = r.crash_category or "N/A"
        table.add_row(
            r.fault_config.fault_type.value,
            call_info,
            cat_info,
            status_str,
            exit_str,
            r.diagnosis
        )

    console.print(table)

    if report.passed:
        console.print(Panel(
            f"[bold green]✓ Código Defensivo y Robusto[/bold green]\n"
            f"• Escenarios probados: {report.total_scenarios_tested}\n"
            f"• Ningún fallo de memoria o I/O provocó un Segmentation Fault.",
            title="[bold green]VASQUEZ Robustness Passed[/bold green]"
        ))
    else:
        console.print(Panel(
            f"[bold red]❌ Fallo de Robustez Detectado[/bold red]\n"
            f"• Escenarios que crashearon: {report.crashed_scenarios_count}/{report.total_scenarios_tested}\n"
            f"• El programa desreferenció punteros nulos o abortó sin limpiar recursos.",
            title="[bold red]VASQUEZ Robustness Failed[/bold red]"
        ))
        raise typer.Exit(code=1)


@app.command("plan")
def plan_cmd(
    fuentes: List[Path] = typer.Argument(..., help=AYUDA_FUENTES, exists=True, dir_okay=False),
    incluir: Optional[List[Path]] = typer.Option(None, "-I", "--include", help=AYUDA_INCLUDE),
    cflags: str = typer.Option("", "--cflags", help=AYUDA_CFLAGS),
    salida: Path = typer.Option(Path("fallos.yaml"), "--output", "-o", help="Archivo del plan (lo lee `vasquez inject --plan`)."),
    max_llamadas: int = typer.Option(10, "--max-llamadas", min=1, help="Cuántas llamadas de cada función hacer fallar, como máximo."),
    estatico: bool = typer.Option(False, "--estatico", help="Contar los sitios de llamada en el fuente en vez de ejecutar el programa (lo que se hace con una biblioteca sin main)."),
    sin_fugas: bool = typer.Option(False, "--sin-fugas", help="No pedir la verificación de fugas en los caminos de error."),
    input_data: str = typer.Option("", "--input", "-i", help="Entrada estándar para la ejecución que cuenta las llamadas."),
    json_output: bool = typer.Option(False, "--json", help="Emitir el plan y los conteos en JSON."),
) -> None:
    """Genera un plan de fallos (fallos.yaml): cada llamada a malloc, calloc, realloc, strdup, fopen,
    fread, fwrite y fclose que hace el programa, con sus causas (errno), para `vasquez inject --plan`.

    Las llamadas se cuentan ejecutando el programa una vez sin fallos (con la entrada de --input); en
    una biblioteca sin main, o con --estatico, se cuentan los sitios de llamada en el fuente.
    """
    from vasquez.core.plan import (contar_en_fuentes, contar_en_traza, escribir_plan, generar_plan,
                                   tiene_main)

    fuentes_c = [f for f in fuentes if f.suffix == ".c"]
    dinamico = not estatico and (fuentes[0].suffix != ".c" or tiene_main(fuentes_c))
    if dinamico:
        base = FaultConfig(fault_type=FaultType.MALLOC_FAIL, fail_at_invocation=-1, enable_trace=True)
        report = _evaluar(fuentes, [base], input_data, incluir, cflags)
        conteo = contar_en_traza(report.results[0].trace_log)
        origen = (f"llamadas contadas al ejecutar {fuentes[0].name} sin fallos"
                  + (" (con la entrada de --input)" if input_data else ""))
    else:
        if not fuentes_c:
            err_console.print("[bold red]Error:[/bold red] --estatico necesita los fuentes .c.")
            raise typer.Exit(code=SALIDA_NO_EVALUABLE)
        conteo = contar_en_fuentes(fuentes_c)
        origen = f"sitios de llamada en {', '.join(f.name for f in fuentes_c)} (análisis del fuente, sin ejecutar)"
    plan = generar_plan(conteo, max_llamadas=max_llamadas, fugas=not sin_fugas)
    encabezado = [f"Plan de fallos generado por vasquez plan ({origen}).",
                  "Conteo: " + (", ".join(f"{fn} {n}" for fn, n in conteo.items()) or "ninguna llamada interceptable"),
                  f"Usalo con: vasquez inject {' '.join(f.name for f in fuentes)} --plan {salida.name}"]
    escribir_plan(plan, salida, encabezado)
    if json_output:
        print(json.dumps({"schema_version": "1.0.0", "plan": str(salida), "origen": origen, "conteo": conteo,
                          **plan}, indent=2, ensure_ascii=False))
        return
    if not plan["escenarios"]:
        console.print(f"[yellow]El programa no llama a ninguna función que vasquez pueda hacer fallar ({origen}): "
                      f"{salida} quedó sin escenarios.[/yellow]")
        return
    tabla = Table(title=f"Plan de fallos para {fuentes[0].name}", header_style="bold cyan")
    tabla.add_column("Función")
    tabla.add_column("Llamadas", justify="right")
    tabla.add_column("Escenarios", justify="right")
    for fn, n in conteo.items():
        tipos = (fn, "fread_corto") if fn == "fread" else (fn,)
        tabla.add_row(fn, str(n), str(sum(1 for e in plan["escenarios"] if e["tipo"] in tipos)))
    console.print(tabla)
    console.print(f"[green]✓ {len(plan['escenarios'])} escenarios en {salida}[/green] [dim]({origen})[/dim]")
    console.print(f"[dim]Probalo con: vasquez inject {' '.join(f.name for f in fuentes)} --plan {salida}[/dim]")


@app.command("stress")
def stress_cmd(
    fuentes: List[Path] = typer.Argument(..., help=AYUDA_FUENTES, exists=True, dir_okay=False),
    incluir: Optional[List[Path]] = typer.Option(None, "-I", "--include", help=AYUDA_INCLUDE),
    cflags: str = typer.Option("", "--cflags", help=AYUDA_CFLAGS),
    iterations: int = typer.Option(10, "--iterations", "-n", help="Cantidad de corridas bajo inyección aleatoria."),
    prob: float = typer.Option(0.25, "--prob", "-p", help="Probabilidad de fallo por llamada a malloc (0.0 a 1.0)."),
    json_output: bool = typer.Option(False, "--json", help="Emitir salida en formato JSON.")
):
    """Ejecuta una prueba de estrés repetitiva con fallos probabilísticos de asignación."""
    scenarios = [
        FaultConfig(fault_type=FaultType.PROBABILISTIC, fail_probability=prob)
        for _ in range(iterations)
    ]
    report = _evaluar(fuentes, scenarios, incluir=incluir, cflags=cflags)

    if json_output:
        print(json.dumps(report.model_dump(), indent=2, ensure_ascii=False))
        raise typer.Exit(code=0 if report.passed else 1)

    console.print(f"[bold cyan]Prueba de Estrés Probabilístico ({iterations} corridas con p={prob}):[/bold cyan]")
    console.print(f"• Corridas exitosas / manejadas: [green]{report.passed_scenarios_count}/{iterations}[/green]")
    console.print(f"• Caídas / Crashes: [red]{report.crashed_scenarios_count}/{iterations}[/red]")

    if report.passed:
        console.print("[bold green]✓ El programa resistió todas las iteraciones de estrés sin crashear.[/bold green]")
        raise typer.Exit(code=0)
    else:
        console.print("[bold red]❌ El programa falló bajo estrés probabilístico.[/bold red]")
        raise typer.Exit(code=1)


@app.command("doctor")
def doctor_cmd(
    json_output: bool = typer.Option(False, "--json", help="Emitir diagnóstico en formato JSON."),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="Mostrar detalle completo.")
):
    """Audita el entorno y verifica la disponibilidad del compilador y la librería de inyección."""
    rep = ejecutar_diagnostico_doctor()
    if json_output:
        datos = rep.model_dump()
        # Sobre común de `doctor --json` (N-ECO-04) + el modelo completo.
        informe = {
            "schema_version": "1.0.0",
            "herramienta": "vasquez",
            "version": __version__,
            "ok": rep.all_ok,
            "chequeos": [
                {"nombre": c.name, "requerido": c.required, "ok": c.status == "OK",
                 "detalle": c.version or c.detail}
                for c in rep.checks
            ],
            **{k: v for k, v in datos.items() if k not in ("schema_version", "ok")},
        }
        print(json.dumps(informe, indent=2, ensure_ascii=False))
        raise typer.Exit(code=0 if rep.all_ok else 1)

    table = Table(title="Diagnóstico del Entorno (VASQUEZ Doctor)", show_header=True, header_style="bold red")
    table.add_column("Componente", style="bold")
    table.add_column("Categoría", style="dim")
    table.add_column("Tipo", style="yellow")
    table.add_column("Estado", style="bold")
    table.add_column("Detalle", style="white")

    for c in rep.checks:
        st_color = "green" if c.status == "OK" else ("yellow" if c.status in ("INFO", "WARNING") else "red")
        req_s = "Requerido" if c.required else "Opcional"
        det = c.version if c.version else c.detail
        table.add_row(c.name, c.category, req_s, f"[{st_color}]{c.status}[/{st_color}]", det)

    console.print(table)
    if rep.all_ok:
        console.print("[bold green]✓ Todos los componentes requeridos por VASQUEZ están disponibles.[/bold green]")
        raise typer.Exit(code=0)
    else:
        console.print("[bold red]❌ Faltan componentes críticos para el funcionamiento de VASQUEZ.[/bold red]")
        raise typer.Exit(code=1)


@app.command("report")
def report_cmd(
    fuentes: List[Path] = typer.Argument(..., help=AYUDA_FUENTES, exists=True, dir_okay=False),
    incluir: Optional[List[Path]] = typer.Option(None, "-I", "--include", help=AYUDA_INCLUDE),
    cflags: str = typer.Option("", "--cflags", help=AYUDA_CFLAGS),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Ruta de destino del archivo Markdown."),
    faults_str: Optional[str] = typer.Option(None, "--faults", "-f", help="Especificación de fallos (e.g. 'malloc:1,fopen:2,write:ENOSPC')."),
    input_data: str = typer.Option("", "--input", "-i", help="Entrada estándar."),
):
    """Genera directamente la sección de reporte Markdown de VASQUEZ para Dredd."""
    scenarios = parse_fault_spec(faults_str) if faults_str else None

    report = _evaluar(fuentes, scenarios, input_data, incluir, cflags)
    md_content = generar_seccion_markdown(report)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(md_content, encoding="utf-8")
        console.print(f"[bold green]✓ Reporte Markdown generado en:[/bold green] {output}")
    else:
        print(md_content)

    if not report.passed:
        raise typer.Exit(code=1)
    raise typer.Exit(code=0)


@app.command()
def version():
    """Muestra la versión de VASQUEZ."""
    console.print(f"[bold cyan]VASQUEZ[/bold cyan] versión [green]{__version__}[/green]")


if __name__ == "__main__":
    app()
