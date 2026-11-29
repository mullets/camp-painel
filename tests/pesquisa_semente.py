"""Respostas FALSAS da pesquisa de público, só para testes e prints (CAMP-PESQUISA). Nunca roda em produção.

gerar(n, hoje) devolve itens no formato de GET /wp-json/camp/v1/painel/pesquisas (site 1.55.0): campos como o webhook do Tally
manda (rótulo com número, escala como número, matriz como {linha: coluna}, múltipla como lista de textos), sem e-mail.
"""
from __future__ import annotations

import json
import pathlib
import random
from datetime import date, datetime, timedelta, timezone

MAPA = json.loads((pathlib.Path(__file__).resolve().parents[1] / "backend" / "app" / "pesquisa_mapa_padrao.json").read_text(encoding="utf-8"))["campos"]
COL5 = ["1 · Muito ruim", "2 · Ruim", "3 · Regular", "4 · Bom", "5 · Excelente"]
CONC = ["1 · Discordo totalmente", "2 · Discordo", "3 · Neutro", "4 · Concordo", "5 · Concordo totalmente"]
CIDADES = [("São Paulo", "SP", 40), ("Campinas", "SP", 8), ("Santos", "SP", 5), ("Rio de Janeiro", "RJ", 6), ("Belo Horizonte", "MG", 4),
           ("Curitiba", "PR", 3), ("Porto Alegre", "RS", 2), ("São José dos Campos", "SP", 3), ("Lisboa", "", 1)]
FRASES4 = ["A luz natural entrando pela sala e a relação da casa com o jardim.", "A explicação sobre a estrutura e os materiais originais.",
           "Ver os desenhos originais do projeto e comparar com a casa construída.", "A mediadora explicou muito bem a história da residência.",
           "A integração entre os espaços internos e externos.", "O cuidado com a preservação dos detalhes de marcenaria."]
FRASES20 = ["Poderia haver mais tempo livre para fotografar.", "Seria bom ter sinalização melhor para chegar até a casa.",
            "Gostaria de visitas temáticas sobre paisagismo.", "Mais lugares para sentar durante a explicação.",
            "Oferecer a visita também em inglês.", "Um material impresso com a planta da casa ajudaria."]


def _rot(k):
    return MAPA[k]["label"]


def _op(k):
    return list(MAPA[k].get("opcoes", {}).keys())


def _peso(rnd, itens):
    tot = sum(p for *_x, p in itens)
    r = rnd.uniform(0, tot)
    for *x, p in itens:
        r -= p
        if r <= 0:
            return x
    return itens[-1][:-1]


def gerar(n: int = 150, hoje: date | None = None, semente: int = 7, dias: int = 120) -> list[dict]:
    rnd = random.Random(semente)
    hoje = hoje or date.today()
    out = []
    for i in range(n):
        d = hoje - timedelta(days=rnd.randint(0, dias))
        quando = datetime(d.year, d.month, d.day, rnd.choice([13, 15, 17, 19]), rnd.randint(0, 59), tzinfo=timezone.utc)
        boa = rnd.random() < 0.8
        q1 = rnd.choice([4, 5, 5, 5]) if boa else rnd.choice([2, 3, 3, 4])
        q3 = rnd.choice([9, 10, 10, 8]) if boa else rnd.choice([3, 5, 6, 7, 8])
        matriz2 = {}
        for k in [c for c in MAPA if c.startswith("q2_")]:
            if k == "q2_acesso" and rnd.random() < 0.15:
                matriz2[MAPA[k]["label"]] = "Não se aplica"
            else:
                matriz2[MAPA[k]["label"]] = COL5[min(4, max(0, q1 - 1 + rnd.choice([-1, 0, 0, 0, 1])))]
        matriz18 = {MAPA[k]["label"]: (CONC[min(4, max(0, rnd.choice([3, 4, 4, 3, 2])))] if rnd.random() > 0.07 else "Não sei avaliar")
                    for k in [c for c in MAPA if c.startswith("q18_")]}
        cid, uf = _peso(rnd, CIDADES)
        dif = _op("q5")
        q5 = ["Não"] if rnd.random() < 0.78 else rnd.sample(dif[1:5], rnd.choice([1, 1, 2]))
        sess = f"JM-{d.strftime('%Y%m%d')}-{rnd.choice(['1000', '1400', '1600'])}"
        campos = [
            {"key": "question_q1", "rotulo": _rot("q1"), "tipo": "LINEAR_SCALE", "valor": q1},
            {"key": "question_q2", "rotulo": MAPA["q2_recepcao"]["pergunta"], "tipo": "MATRIX", "valor": matriz2},
            {"key": "question_q3", "rotulo": _rot("q3"), "tipo": "LINEAR_SCALE", "valor": q3},
            {"key": "question_q4", "rotulo": _rot("q4"), "tipo": "TEXTAREA", "valor": rnd.choice(FRASES4) if rnd.random() < 0.6 else ""},
            {"key": "question_q5", "rotulo": _rot("q5"), "tipo": "CHECKBOXES", "valor": q5},
            {"key": "question_q5d", "rotulo": _rot("q5_detalhe"), "tipo": "TEXTAREA", "valor": "A rampa lateral estava fechada." if q5 != ["Não"] and rnd.random() < 0.5 else ""},
            {"key": "question_q6", "rotulo": _rot("q6"), "tipo": "MULTIPLE_CHOICE", "valor": [rnd.choice(_op("q6")[1:7])]},
            {"key": "question_q7m", "rotulo": _rot("q7_municipio"), "tipo": "INPUT_TEXT", "valor": cid},
            {"key": "question_q7e", "rotulo": _rot("q7_estado"), "tipo": "INPUT_TEXT", "valor": uf},
            {"key": "question_q7p", "rotulo": _rot("q7_pais"), "tipo": "INPUT_TEXT", "valor": "Portugal" if not uf else "Brasil"},
            {"key": "question_q8", "rotulo": _rot("q8"), "tipo": "MULTIPLE_CHOICE", "valor": [rnd.choice(_op("q8")[1:6])]},
            {"key": "question_q9", "rotulo": _rot("q9"), "tipo": "INPUT_TEXT", "valor": rnd.choice(["Arquitetura", "Engenharia civil", "Design", "Educação", "Direito", ""])},
            {"key": "question_q10", "rotulo": _rot("q10"), "tipo": "CHECKBOXES", "valor": rnd.sample(_op("q10")[:6], rnd.choice([1, 1, 2]))},
            {"key": "question_q11", "rotulo": _rot("q11"), "tipo": "MULTIPLE_CHOICE", "valor": [rnd.choice(_op("q11")[:4])]},
            {"key": "question_q12", "rotulo": _rot("q12"), "tipo": "MULTIPLE_CHOICE", "valor": [rnd.choice(["Sim", "Sim", "Não"])]},
            {"key": "question_q13", "rotulo": _rot("q13"), "tipo": "MULTIPLE_CHOICE", "valor": [rnd.choice(_op("q13")[:8])]},
            {"key": "question_q14", "rotulo": _rot("q14"), "tipo": "MULTIPLE_CHOICE", "valor": [rnd.choice(_op("q14")[:8])]},
            {"key": "question_q15", "rotulo": _rot("q15"), "tipo": "MULTIPLE_CHOICE", "valor": [rnd.choice(_op("q15")[:6])]},
            {"key": "question_q16", "rotulo": _rot("q16"), "tipo": "CHECKBOXES", "valor": rnd.sample(_op("q16")[:7], rnd.choice([1, 2, 3]))},
            {"key": "question_q17", "rotulo": _rot("q17"), "tipo": "CHECKBOXES", "valor": rnd.sample(_op("q17")[:4], rnd.choice([1, 2]))},
            {"key": "question_q18", "rotulo": MAPA["q18_conhecimento"]["pergunta"], "tipo": "MATRIX", "valor": matriz18},
            {"key": "question_q19", "rotulo": _rot("q19"), "tipo": "LINEAR_SCALE", "valor": rnd.choice([4, 5, 5]) if boa else rnd.choice([2, 3, 4])},
            {"key": "question_q20", "rotulo": _rot("q20"), "tipo": "TEXTAREA", "valor": rnd.choice(FRASES20) if rnd.random() < 0.5 else ""},
            {"key": "question_q21", "rotulo": _rot("q21"), "tipo": "MULTIPLE_CHOICE", "valor": [_op("q21")[0] if rnd.random() < 0.4 else "Não"]},
        ]
        out.append({"id": 100000 + semente * 1000 + i, "resposta_id": f"falsa-{semente}-{i}", "formulario": "jePYea", "recebida_em": quando.isoformat(), "respondida_em": quando.isoformat(),
                    "sessao": sess, "convite": "", "campos": campos, "optin": False, "email": "", "anonimizado": False, "alterado_em": quando.isoformat()})
    return out
