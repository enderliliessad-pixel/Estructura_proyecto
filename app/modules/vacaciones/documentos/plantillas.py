"""Emite un ejemplar de un DOCX del ITQ. El original se abre solo para lectura."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
import re
from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from fastapi import HTTPException


DIRECTORIO = Path(__file__).with_name("plantillas")
VACACIONES = {"VACACIONES": {"SOL-TH-004", "SOL-TH-005"},
              "ANTICIPADAS": {"SOL-TH-008", "SOL-TH-009"}}


def numero(valor: Decimal) -> str:
    entero, _, fraccion = format(valor, "f").partition(".")
    return (entero + "," + fraccion.rstrip("0")).rstrip(",")


def fecha(valor):
    return valor.strftime("%d/%m/%Y")


def anotar(parrafo, valor):
    # Muchos campos vacíos del DOCX tienen la tipografía en la marca del párrafo.
    run = parrafo.add_run(valor)
    estilos = parrafo._p.xpath("./w:pPr/w:rPr")
    if estilos:
        run._r.insert(0, deepcopy(estilos[0]))


def cabecera(doc, campos, ficha):
    valores = [campos.nombres_completos, campos.cedula, ficha["cargo"], fecha(ficha["fecha"])]
    for fila, valor in enumerate(valores):
        anotar(doc.tables[0].cell(fila, 1).paragraphs[0], valor)


def completar_lineas(parrafo, *valores):
    # Word divide una línea de guiones entre varios runs. Se conservan los estilos,
    # los saltos y las figuras del original, incluso en el párrafo del informe.
    nodos = parrafo._p.xpath("./w:r/w:t")
    texto = "".join(nodo.text or "" for nodo in nodos)
    marcas = list(re.finditer(r"_+", texto))
    if len(marcas) != len(valores):
        raise HTTPException(503, "La estructura del formulario institucional ha cambiado.")
    for marca, valor in reversed(list(zip(marcas, valores))):
        posicion = 0
        for nodo in nodos:
            actual = nodo.text or ""
            fin = posicion + len(actual)
            if posicion < marca.end() and fin > marca.start():
                izquierda = max(0, marca.start() - posicion)
                derecha = min(len(actual), marca.end() - posicion)
                nuevo = valor if posicion <= marca.start() else ""
                nodo.text = actual[:izquierda] + nuevo + actual[derecha:]
                nodo.set(qn("xml:space"), "preserve")
            posicion = fin


def guardar_word(doc):
    salida = BytesIO()
    doc.save(salida)
    return salida.getvalue()


def documento_original(codigo):
    ruta = DIRECTORIO / (codigo + ".docx")
    if not ruta.is_file():
        raise HTTPException(503, "Falta el archivo del formulario institucional.")
    return Document(ruta)


def vacaciones(campos, ficha, tramo, fuentes):
    codigo = ficha["formulario"]
    if codigo not in VACACIONES[tramo["tipo"]]:
        raise HTTPException(409, "La ruta asignada al tramo no identifica un SOL-TH compatible.")
    doc = documento_original(codigo)
    cabecera(doc, campos, ficha)
    lineas = doc.tables[1].cell(0, 0).paragraphs
    inicio, fin = fecha(tramo["inicio"]), fecha(tramo["fin"])
    if tramo["fraccion_inicio"]:
        inicio += " (desde la fracción " + numero(tramo["fraccion_inicio"]) + ")"
    if tramo["fraccion_fin"] != 1:
        fin += " (hasta la fracción " + numero(tramo["fraccion_fin"]) + ")"
    periodos = []
    for fuente in fuentes:
        if fuente["acreditacion"]:
            periodo = fecha(fuente["fecha_origen"]) + " al " + fecha(fuente["acreditacion"] - timedelta(days=1))
        else:
            periodo = "Compensatorio del " + fecha(fuente["fecha_origen"])
        periodos.append(periodo + " (" + numero(fuente["tomados"]) + " d)")
    completar_lineas(lineas[1], numero(tramo["dias"]))
    completar_lineas(lineas[2], inicio, fin)
    completar_lineas(lineas[3], ", ".join(periodos))
    completar_lineas(lineas[4], fecha(campos.fecha_reincorporacion))
    completar_lineas(lineas[5], numero(tramo["utilizados_tramo"]))
    completar_lineas(lineas[6], numero(tramo["disponibles_tramo"]))
    cuadro = "Cuadro de texto 1" if campos.informe_entregado else "Cuadro de texto 3"
    for run in lineas[7].runs:
        if cuadro in run._r.xpath(".//wp:docPr/@name"):
            for p in run._r.xpath(".//w:txbxContent/w:p"):
                Paragraph(p, lineas[7]._parent).add_run("X")
    completar_lineas(lineas[8], campos.reemplazo)
    return guardar_word(doc)


def escribir_horario(tabla, desde, hasta):
    for i, instante in enumerate((desde, hasta)):
        anotar(tabla.cell(i, 1).paragraphs[0], fecha(instante))
        anotar(tabla.cell(i, 3).paragraphs[0], instante.strftime("%H:%M"))


def permiso(campos, ficha, datos, total_minutos):
    doc = documento_original("TTHH.002")
    cabecera(doc, campos, ficha)
    escribir_horario(doc.tables[1], datos.desde, datos.hasta)
    anotar(doc.tables[2].cell(1, 0).paragraphs[0], datos.motivo)
    fila = 2  # Permiso personal por hora.
    if datos.modalidad == "MEDICO":
        fila = 0
    elif campos.calamidad_domestica:
        fila = 1
    anotar(doc.tables[3].cell(fila, 0).paragraphs[0], "X")
    horas, minutos = divmod(total_minutos, 60)
    anotar(doc.tables[3].cell(2, 3).paragraphs[0], f"{horas} h {minutos:02d} min")
    if datos.modalidad != "MEDICO":
        columna = 1 if datos.modalidad == "RECUPERABLE" else 2
        anotar(doc.tables[4].cell(0, columna).paragraphs[0], "  [X]")
    if campos.recuperacion:
        escribir_horario(doc.tables[5], campos.recuperacion.desde, campos.recuperacion.hasta)
    if campos.observacion:
        anotar(doc.tables[5].cell(2, 0).paragraphs[0], " " + campos.observacion)
    return guardar_word(doc)
