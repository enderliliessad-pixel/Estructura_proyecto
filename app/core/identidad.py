from fastapi import HTTPException, Request


def obtener_actor(request: Request) -> int:
    # Core podrá entregar aquí la identidad ya verificada por el servidor.
    actor = getattr(request.state, "id_empleado_autenticado", None)
    if actor is None and request.client and request.client.host in {"127.0.0.1", "::1"}:
        actor = getattr(request.app.state, "actor_vacaciones_local", None)
    if actor is None:
        raise HTTPException(401, "Se requiere la identidad del empleado que realiza la operación.")
    return actor
