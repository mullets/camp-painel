"""CAMP-PROJ guiado: semente do teste de navegador (tests/navegador_projetos_guiado.js). Banco de TESTE (nunca o real): o projeto do PRONAC
2613864 criado a partir do Financeiro e completado com a proposta do SALIC, no estado em que a CAMP está (captação, prazos ainda vazios,
nenhum patrocinador na lista). Uso: CAMP_DB_PATH=/dev/shm/x/n.db PYTHONPATH=backend python3 tests/semente_projetos_guiado.py
(depois de tests/semear_banco_teste.py)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.db import connect  # noqa: E402
from app import projetos_camp as pc  # noqa: E402

c = connect()
r = pc.semear_rouanet(c, True, "rafael@camp.arq.br")
c.commit()
print("ok", r.get("projeto_id"))
