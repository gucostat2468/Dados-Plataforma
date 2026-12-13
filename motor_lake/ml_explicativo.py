"""LEGADO PROIBIDO — não usar.

Este módulo fazia split embaralhado, escolhia modelo no teste e dava
veredito verde sem margem contra baseline: furava todo o protocolo de
validação. O caminho oficial é ``motor_lake.machine_learning``.
Mantido só como registro; importar levanta erro nomeado.
"""


def __getattr__(nome):
    raise RuntimeError(
        "motor_lake.ml_explicativo é legado proibido (validação furada); "
        "use motor_lake.machine_learning")
