"""Presentación local desde el ZIP de borrador y los PDF revisados."""
import argparse
import json
import re
from pathlib import Path
from tkinter import Tk, filedialog, messagebox
from zipfile import BadZipFile, ZipFile

import httpx

API = "http://127.0.0.1:8000/api/v2/vacaciones"
ETIQUETAS = {
    "VACACIONES": "Vacaciones normales",
    "ANTICIPADAS": "Vacaciones anticipadas",
    "PERMISO": "Permiso por horas",
}


def leer_borrador(ruta, *, edicion=False):
    with ZipFile(ruta) as paquete:
        entrada = paquete.getinfo("presentacion.json")
        if entrada.file_size > 1024 * 1024:
            raise ValueError("El JSON del borrador excede el tamaño esperado.")
        datos = json.loads(paquete.read(entrada))
    if not isinstance(datos, dict):
        raise ValueError("El borrador debe contener un objeto JSON.")
    if edicion:
        if {"id_empleado", "sustituye", "modalidad", "variante_documental"} & datos.keys():
            raise ValueError("Seleccione el ZIP de edición generado con sustituye.")
        tramos(datos, edicion=True)
        return datos
    if type(datos.get("id_empleado")) is not int:
        raise ValueError("Seleccione el ZIP de un borrador de alta con id_empleado.")
    if datos["id_empleado"] <= 0:
        raise ValueError("Identificador de empleado inválido.")
    return datos


def tramos(datos, *, edicion=False):
    if "documentos" in datos and "sha256_formulario" not in datos:
        documentos = datos["documentos"]
        if isinstance(documentos, dict) and documentos and all(
            tipo in ("VACACIONES", "ANTICIPADAS") and isinstance(documento, dict)
            and "sha256" in documento for tipo, documento in documentos.items()
        ):
            return list(documentos)
    elif "sha256_formulario" in datos and ("modalidad" in datos or (edicion and "desde" in datos and "hasta" in datos)):
        return ["PERMISO"]
    raise ValueError("El archivo no corresponde a un borrador reconocido.")


def respuesta(r):
    if not r.is_success:
        raise ValueError(f"HTTP {r.status_code}\n{r.text}")
    return r.json()


def cargar_pdf(sesion, url, ruta):
    with ruta.open("rb") as pdf:
        r = sesion.post(url, files={"archivo": ("formulario.pdf", pdf, "application/pdf")}, timeout=90)
    carga = respuesta(r)
    huella = carga.get("sha256")
    if not isinstance(huella, str) or not re.fullmatch(r"[a-f0-9]{64}", huella):
        raise ValueError("La carga del PDF no devolvió una huella válida.")
    return carga


def consultar_observacion(sesion, documento):
    estado = respuesta(sesion.get(f"{API}/documentos/{documento}", timeout=30))
    versiones = estado["versiones"]
    if estado["efecto"] == "PENDIENTE" and not estado["decision_documental"] and versiones:
        vigente = versiones[-1]
        intervenciones = vigente["intervenciones"]
        if intervenciones and intervenciones[-1]["decision"] == "OBSERVADA":
            return estado, vigente
    raise ValueError("El documento requiere una observación en su versión vigente para enviar una corrección.")


def registrar_correccion(sesion, documento, version, ruta):
    url = f"{API}/documentos/{documento}/versiones"
    carga = cargar_pdf(sesion, f"{url}/{version}/pdf", ruta)
    if carga.get("id_documento") != documento or carga.get("id_version") != version:
        raise ValueError("La respuesta de carga corresponde a otro documento o versión.")
    try:
        r = sesion.post(url, json={"id_version_observada": version, "sha256": carga["sha256"]}, timeout=90)
    except httpx.RequestError as error:
        raise ValueError("Se perdió la respuesta. Consulte las versiones del documento antes de repetir.") from error
    return respuesta(r)["versiones"][-1]


def corregir_documento(documento):
    with httpx.Client(trust_env=False) as sesion:
        estado, vigente = consultar_observacion(sesion, documento)
        motivo = vigente["intervenciones"][-1]["observacion"]
        ruta = filedialog.askopenfilename(title=f"PDF corregido del documento {documento}",
                                          filetypes=[("Documento PDF", "*.pdf")])
        if not ruta:
            return
        archivo = Path(ruta)
        resumen = (f"Documento {documento} · {estado['tipo']} · empleado {estado['id_empleado']}\n"
                   f"Observación de la versión {vigente['numero']}: {motivo}\n\n"
                   f"PDF corregido: {archivo.name}\n\n¿Registrar la corrección y reiniciar la revisión?")
        if messagebox.askyesno("Enviar corrección", resumen):
            nueva = registrar_correccion(sesion, documento, vigente["id"], archivo)
            messagebox.showinfo("Corrección registrada",
                                f"Documento {documento} · versión {nueva['numero']} (ID {nueva['id']})")


def presentar(sesion, datos, archivos, *, sustituye=None, titular=None):
    tipos = tramos(datos, edicion=sustituye is not None)
    empleado = datos["id_empleado"] if sustituye is None else titular
    if type(empleado) is not int or empleado <= 0:
        raise ValueError("Se requiere el titular del trámite.")
    if set(archivos) != set(tipos):
        raise ValueError("Falta asociar un PDF a cada tramo.")
    # Se trabaja sobre el JSON en memoria. El ZIP conserva su contenido original.
    huellas = set()
    for tipo in tipos:
        url = f"{API}/documentos/empleados/{empleado}/pdf"
        huella = cargar_pdf(sesion, url, archivos[tipo])["sha256"]
        if huella in huellas:
            raise ValueError("Se seleccionó el mismo contenido para los dos tramos.")
        huellas.add(huella)
        if tipo == "PERMISO":
            datos["sha256_formulario"] = huella
        else:
            datos["documentos"][tipo]["sha256"] = huella
    recurso = "permisos" if tipos == ["PERMISO"] else "solicitudes"
    try:
        if sustituye is None:
            r = sesion.post(f"{API}/{recurso}", json=datos, timeout=90)
        else:
            r = sesion.put(f"{API}/{recurso}/{sustituye}", json=datos, timeout=90)
    except httpx.RequestError as error:
        raise ValueError("Se perdió la respuesta de presentación. Consulte los trámites del empleado antes de repetir.") from error
    return respuesta(r)


def adjuntar_justificativo(permiso):
    with httpx.Client(trust_env=False) as sesion:
        url = f"{API}/permisos/{permiso}"
        detalle = respuesta(sesion.get(url, timeout=30))
        empleado = detalle["id_empleado"]
        ruta = filedialog.askopenfilename(title=f"Justificativo del permiso {permiso}",
                                          filetypes=[("Documento PDF", "*.pdf")])
        if not ruta:
            return
        archivo = Path(ruta)
        resumen = (f"Permiso {permiso} · {detalle['modalidad']} · empleado {empleado}\n"
                   f"{detalle['desde']} a {detalle['hasta']}\n\n"
                   f"¿Adjuntar {archivo.name} para revisión de Talento Humano?")
        if not messagebox.askyesno("Adjuntar justificativo", resumen):
            return
        carga = cargar_pdf(sesion, f"{API}/documentos/empleados/{empleado}/pdf", archivo)
        try:
            r = sesion.post(f"{url}/respaldos", json={"sha256": carga["sha256"]}, timeout=90)
        except httpx.RequestError as error:
            raise ValueError("Consulte los respaldos del permiso antes de repetir: "
                             "se perdió la respuesta de registro.") from error
        actualizado = respuesta(r)
        for respaldo in actualizado["respaldos"]:
            if respaldo["sha256"] == carga["sha256"]:
                messagebox.showinfo("Justificativo adjunto",
                                    f"Permiso {permiso} · archivo {respaldo['id_archivo']}")
                return
        raise ValueError("Consulte el permiso: la respuesta no confirma el justificativo.")


def presentar_desde_zip(sesion, sustituye):
    zip_elegido = filedialog.askopenfilename(title="Seleccione el ZIP del borrador",
                                             filetypes=[("Borrador ZIP", "*.zip")])
    if not zip_elegido:
        return
    edicion = sustituye is not None
    datos = leer_borrador(zip_elegido, edicion=edicion)
    tipos = tramos(datos, edicion=edicion)
    permiso = tipos == ["PERMISO"]
    clave = "id_permiso" if permiso else "id_solicitud"
    if edicion:
        recurso = f"permisos/{sustituye}" if permiso else f"solicitudes/{sustituye}/resultado"
        anterior = respuesta(sesion.get(f"{API}/{recurso}", timeout=30))
        if anterior[clave] != sustituye:
            raise ValueError("La consulta corresponde a otro trámite.")
        titular = anterior["id_empleado"]
    else:
        titular = datos["id_empleado"]
    archivos = {}
    for tipo in tipos:
        ruta = filedialog.askopenfilename(title=f"Seleccione el PDF de {ETIQUETAS[tipo]}",
                                          filetypes=[("Documento PDF", "*.pdf")])
        if not ruta:
            return
        archivos[tipo] = Path(ruta)
    resumen = [f"Empleado {titular}", datos["motivo"]]
    if edicion:
        inicio, fin = ("desde", "hasta") if permiso else ("fecha_inicio", "fecha_fin")
        resumen.insert(0, f"Se sustituirá {clave} = {sustituye}\n"
                          f"Trámite original: {anterior[inicio]} a {anterior[fin]}")
    for tipo, ruta in archivos.items():
        tramo = datos if tipo == "PERMISO" else datos["documentos"][tipo]
        inicio, fin = ("desde", "hasta") if tipo == "PERMISO" else ("inicio", "fin")
        resumen.append(f"{ETIQUETAS[tipo]} ({tramo[inicio]} a {tramo[fin]})\n{ruta.name}")
    if not messagebox.askyesno("Presentar trámite", "\n\n".join(resumen) + "\n\n¿Confirma la presentación?"):
        return
    resultado = presentar(sesion, datos, archivos, sustituye=sustituye, titular=titular)
    messagebox.showinfo("Trámite registrado", f"{clave} = {resultado[clave]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    acciones = parser.add_mutually_exclusive_group()
    acciones.add_argument("--editar", type=int, metavar="ID_TRAMITE",
                          help="Presentar el ZIP de edición de una solicitud o permiso pendiente")
    acciones.add_argument("--justificativo", type=int, metavar="ID_PERMISO",
                          help="Adjuntar un PDF a un permiso ya registrado")
    acciones.add_argument("--corregir", type=int, metavar="ID_DOCUMENTO",
                        help="Seleccionar el PDF corregido de un documento observado")
    args = parser.parse_args()
    if args.corregir is not None and args.corregir <= 0:
        parser.error("El ID del documento debe ser positivo.")
    if args.justificativo is not None and args.justificativo <= 0:
        parser.error("El ID del permiso debe ser positivo.")
    if args.editar is not None and args.editar <= 0:
        parser.error("El ID del trámite debe ser positivo.")
    ventana = Tk()
    ventana.withdraw()
    try:
        if args.justificativo is not None:
            adjuntar_justificativo(args.justificativo)
            return
        if args.corregir is not None:
            corregir_documento(args.corregir)
            return
        with httpx.Client(trust_env=False) as sesion:
            presentar_desde_zip(sesion, args.editar)
    except (ValueError, OSError, BadZipFile, KeyError, httpx.RequestError) as error:
        messagebox.showerror("Presentación documental", str(error))
    finally:
        ventana.destroy()


if __name__ == "__main__":
    main()
