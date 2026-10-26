"""`vasquez plan`: la matriz de escenarios de fallo a partir de las llamadas del programa (Ola 22)."""

import json
import shutil

import pytest
from typer.testing import CliRunner

from vasquez.cli import app
from vasquez.core.plan import cargar_plan, contar_en_fuentes, contar_en_traza, generar_plan, tiene_main

runner = CliRunner()
con_gcc = pytest.mark.skipif(not shutil.which("gcc"), reason="hace falta gcc")

PROGRAMA = """\
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(void)
{
    char *a = malloc(10);   /* malloc( en un comentario no cuenta */
    if (a == NULL) {
        return 1;
    }
    FILE *f = fopen("no-existe.txt", "r");
    if (f != NULL) {
        fclose(f);
    }
    char *b = calloc(4, 1);
    if (b == NULL) {
        free(a);
        return 1;
    }
    printf("fopen(\\"x\\") en una cadena tampoco\\n");
    free(a);
    free(b);
    return 0;
}
"""

BIBLIOTECA = """\
#include <stdlib.h>
#include "vector.h"

vector_t *vector_crear(size_t n)
{
    vector_t *v = malloc(sizeof(*v));
    if (v == NULL) {
        return NULL;
    }
    v->datos = calloc(n, sizeof(int));
    if (v->datos == NULL) {
        free(v);
        return NULL;
    }
    v->datos = realloc(v->datos, 2 * n * sizeof(int));
    return v;
}
"""


def test_contar_en_traza():
    traza = [
        "[VASQUEZ] Trace inicializado. PID: 1",
        "[VASQUEZ] malloc(10) -> 0x55 [#1]",
        "[VASQUEZ] strdup(...) -> 0x56 [#2]",
        "[VASQUEZ] malloc(8) -> 0x57 [#3]",
        '[VASQUEZ] fopen("a.txt", "r") -> 0x58 [#1]',
        "[VASQUEZ] fread(10 bytes) -> 10",
        "[VASQUEZ] fread lectura parcial: 1 de 4 elementos",
        "[VASQUEZ] fclose(0x58) -> 0",
        "[VASQUEZ] free(0x55)",
    ]
    assert contar_en_traza(traza) == {"malloc": 3, "strdup": 1, "fopen": 1, "fread": 1, "fclose": 1}


def test_contar_en_fuentes_ignora_comentarios_y_cadenas(tmp_path):
    fuente = tmp_path / "p.c"
    fuente.write_text(PROGRAMA, encoding="utf-8")
    assert contar_en_fuentes([fuente]) == {"malloc": 1, "calloc": 1, "fopen": 1, "fclose": 1}
    biblioteca = tmp_path / "vector.c"
    biblioteca.write_text(BIBLIOTECA, encoding="utf-8")
    assert not tiene_main([biblioteca]) and tiene_main([fuente])


def test_generar_plan_es_la_matriz_y_vasquez_la_lee(tmp_path):
    plan = generar_plan({"malloc": 15, "fopen": 2, "fread": 1, "fwrite": 3}, max_llamadas=3)
    tipos = [(e["tipo"], e.get("llamada"), e.get("errno")) for e in plan["escenarios"]]
    assert tipos == [
        ("malloc", 1, None), ("malloc", 2, None), ("malloc", 3, None),
        ("fopen", 1, "ENOENT"), ("fopen", 1, "EACCES"), ("fopen", 2, "ENOENT"), ("fopen", 2, "EACCES"),
        ("fread", 1, "EIO"), ("fread_corto", None, None), ("fwrite", None, "ENOSPC"),
    ]
    assert plan["opciones"] == {"fugas": True}
    ruta = tmp_path / "fallos.yaml"
    from vasquez.core.plan import escribir_plan
    escribir_plan(plan, ruta, ["generado para la prueba"])
    assert ruta.read_text(encoding="utf-8").startswith("# generado para la prueba\n")
    assert len(cargar_plan(ruta)) == 10


def test_cli_biblioteca_sin_main_es_estatico(tmp_path):
    fuente = tmp_path / "vector.c"
    fuente.write_text(BIBLIOTECA, encoding="utf-8")
    salida = tmp_path / "fallos.yaml"
    res = runner.invoke(app, ["plan", str(fuente), "-o", str(salida), "--json"])
    assert res.exit_code == 0, res.output
    datos = json.loads(res.stdout)
    assert datos["conteo"] == {"malloc": 1, "calloc": 1, "realloc": 1} and "sin ejecutar" in datos["origen"]
    assert len(cargar_plan(salida)) == 3


@con_gcc
def test_cli_cuenta_las_llamadas_ejecutando(tmp_path):
    fuente = tmp_path / "p.c"
    fuente.write_text(PROGRAMA, encoding="utf-8")
    salida = tmp_path / "fallos.yaml"
    res = runner.invoke(app, ["plan", str(fuente), "-o", str(salida), "--json"])
    assert res.exit_code == 0, res.output
    datos = json.loads(res.stdout)
    # malloc puede contar también reservas internas de la biblioteca de C (la de fopen, la de printf).
    assert datos["conteo"]["malloc"] >= 1 and datos["conteo"]["fopen"] == 1 and datos["conteo"]["calloc"] == 1
    assert "fclose" not in datos["conteo"]  # no-existe.txt no abre: esa rama no se ejecuta
    assert "al ejecutar p.c" in datos["origen"]
    res = runner.invoke(app, ["inject", str(fuente), "--plan", str(salida), "--json"])
    assert json.loads(res.stdout)["total_scenarios_tested"] == len(cargar_plan(salida))
