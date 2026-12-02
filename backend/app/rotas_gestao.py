"""Entrada de acervo, direitos por fundo, localização física, estações/saúde do site, auditoria."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from . import auth
from . import backup as bk
from .config import settings
from .db import connect
from .log_tecnico import LOG_FILE, ler_logs
from .publicador import TIPO_ENTRADA

router = APIRouter(prefix="/api", tags=["gestao"])


def _evento(con, entidade, codigo, tipo, ator, detalhe=None):
    con.execute("INSERT INTO evento (entidade, codigo, tipo, ator, detalhe) VALUES (?,?,?,?,?)",
                (entidade, str(codigo), tipo, ator, json.dumps(detalhe, ensure_ascii=False) if detalhe else None))


def _cfg(con, chave, padrao=""):
    r = con.execute("SELECT valor FROM configuracao WHERE chave=?", (chave,)).fetchone()
    return r[0] if r and r[0] else padrao



# ---------------- busca global ----------------
def _norm(v) -> str:
    """Sem acento e sem caixa: 'Tarumã' casa com 'taruma' (ninguém digita acento numa busca rápida)."""
    import unicodedata
    return unicodedata.normalize("NFKD", str(v or "")).encode("ascii", "ignore").decode().lower()


def _busca_protocolo(con, prot: dict, admin: bool) -> list[dict]:
    """Resultados da busca global por protocolo. Inscrições e downloads têm dados pessoais: só para admin e master."""
    from . import entrega, protocolo as pr
    out: list[dict] = []
    if prot["tipo"] in ("site", "painel"):
        if prot["tipo"] == "site":
            ids = [r[0] for r in con.execute("SELECT destino_id FROM pedido_site WHERE destino='solicitacao' AND site_id=?", (prot["id"],))]
        else:
            ids = [r[0] for r in con.execute("""SELECT id FROM solicitacao WHERE id=? AND id NOT IN
                                                (SELECT destino_id FROM pedido_site WHERE destino='solicitacao' AND destino_id IS NOT NULL)""", (prot["id"],))]
        prots = entrega.protocolos_pedidos(con, ids)
        for r in con.execute(f"SELECT id, solicitante, situacao, recebida_em FROM solicitacao WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", ids):
            out.append({"tipo": "pedido", "codigo": prots.get(r["id"]), "titulo": r["solicitante"] or "(sem nome)",
                        "subtitulo": "Pedido de alta resolução · " + str(r["situacao"] or "").replace("_", " "), "rota": "solicitacoes", "abrir": r["id"]})
    if prot["tipo"] == "site" and admin:
        for r in con.execute("SELECT id, site_id, tipo, nome, curso, protocolo, criado_no_site, importado_em FROM inscricao WHERE site_id=?", (prot["id"],)):
            pt = pr.do_site(r["protocolo"], r["site_id"], r["criado_no_site"] or r["importado_em"])
            out.append({"tipo": "avise-me" if r["tipo"] == "interesse" else "inscrição", "codigo": pt, "titulo": r["nome"] or "(sem nome)",
                        "subtitulo": r["curso"] or "", "rota": "inscricoes", "filtro": pt, "ins_tipo": r["tipo"], "abrir_inscricao": r["id"]})
    if prot["tipo"] == "download" and admin:
        for r in con.execute("SELECT id, origem_id, nome, material_codigo, recebida_em, importada_em FROM uso_download WHERE origem_id=? AND apagada=0", (prot["id"],)):
            pt = pr.download(r["origem_id"], r["recebida_em"] or r["importada_em"])
            out.append({"tipo": "download", "codigo": pt, "titulo": r["nome"] or "(dados apagados)", "subtitulo": "Cadastro de download" + (f" · {r['material_codigo']}" if r["material_codigo"] else ""),
                        "rota": "uso", "filtro": pt, "abrir_uso": r["id"]})
    return out


@router.get("/busca")
def busca_global(q: str, limite: int = 20, fundo: str | None = None, so: str | None = None, u: dict = Depends(auth.exige("leitura"))) -> dict:
    """`fundo` (opcional): só projetos desse fundo (ex.: escolher o destino de "É de outro projeto…", que não pode ser de outro fundo).
    `so=projeto` (CAMP-153, opcional): só projetos, achados também pelo nome do arquiteto (fundo ou agente do fundo): o campo de busca
    que substitui "digite o código" em mover, mesclar e Nova lista."""
    termo = (q or "").strip()
    if not termo:
        return {"q": termo, "resultados": []}
    limite = max(5, min(limite, 40))
    from . import protocolo as _pr
    prot = _pr.ler(termo) if not so and not fundo else None
    if prot:                     # 02/11/2026: protocolo (CAMP-AAAA-NNNNNN, -DNNNNNN, -PNNNNNN) leva direto ao pedido, inscrição ou download
        con = connect()
        try:
            return {"q": termo, "resultados": _busca_protocolo(con, prot, auth.PAPEIS.get(u["papel"], 0) >= auth.PAPEIS["admin"])}
        finally:
            con.close()
    like = f"%{termo}%"
    nt = _norm(termo)
    nl = f"%{nt}%"
    con = connect()
    con.create_function("norm", 1, _norm)
    resultados = []

    if so == "projeto":
        for r in con.execute("""SELECT p.codigo, p.titulo, p.fundo_codigo, p.cidade, f.titulo AS fundo_titulo
                                  FROM projeto p JOIN fundo f ON f.codigo=p.fundo_codigo
                                 WHERE p.mesclado_em IS NULL AND p.descartado_em IS NULL AND (? IS NULL OR p.fundo_codigo=?)
                                   AND (p.codigo LIKE ? OR norm(p.titulo) LIKE ? OR norm(p.cidade) LIKE ? OR norm(f.titulo) LIKE ? OR f.sigla LIKE ?
                                        OR EXISTS (SELECT 1 FROM fundo_agente fa JOIN agente a ON a.id=fa.agente_id
                                                    WHERE fa.fundo_codigo=p.fundo_codigo AND norm(a.forma_autorizada) LIKE ?))
                                 ORDER BY p.codigo LIMIT ?""", (fundo, fundo, like, nl, nl, nl, like, nl, limite)).fetchall():
            exato = str(r["codigo"]).upper() == termo.upper()
            no_nome = _norm(r["titulo"]).startswith(nt) or str(r["codigo"]).upper().startswith(termo.upper())
            resultados.append({"tipo": "projeto", "codigo": r["codigo"], "titulo": r["titulo"],
                               "subtitulo": " · ".join(x for x in (r["fundo_codigo"], r["fundo_titulo"], r["cidade"]) if x),
                               "rota": f"projeto/{r['codigo']}", "score": 0 if exato else 1 if no_nome else 2})
        con.close()
        resultados.sort(key=lambda x: (x["score"], x["titulo"].lower()))
        for x in resultados:
            x.pop("score", None)
        return {"q": termo, "resultados": resultados[:limite]}

    for r in ([] if fundo else con.execute("""SELECT codigo, sigla, titulo FROM fundo
                            WHERE ativo=1 AND (codigo LIKE ? OR sigla LIKE ? OR norm(titulo) LIKE ?)
                            LIMIT 10""", (like, like, nl)).fetchall()):
        exato = termo.upper() in (str(r["codigo"]).upper(), str(r["sigla"] or "").upper())
        prefixo = str(r["codigo"]).upper().startswith(termo.upper()) or _norm(r["titulo"]).startswith(nt)
        resultados.append({"tipo": "fundo", "codigo": r["codigo"], "titulo": r["titulo"],
                           "subtitulo": r["sigla"] or "", "rota": f"fundo/{r['codigo']}",
                           "score": 0 if exato else 1 if prefixo else 2})

    for r in con.execute("""SELECT p.codigo, p.titulo, p.fundo_codigo, p.cidade
                              FROM projeto p
                             WHERE (p.codigo LIKE ? OR norm(p.titulo) LIKE ? OR norm(p.cidade) LIKE ?) AND p.mesclado_em IS NULL AND p.descartado_em IS NULL
                               AND (? IS NULL OR p.fundo_codigo=?)
                             LIMIT 12""", (like, nl, nl, fundo, fundo)).fetchall():
        exato = str(r["codigo"]).upper() == termo.upper()
        prefixo = str(r["codigo"]).upper().startswith(termo.upper()) or _norm(r["titulo"]).startswith(nt)
        resultados.append({"tipo": "projeto", "codigo": r["codigo"], "titulo": r["titulo"],
                           "subtitulo": " · ".join(x for x in (r["fundo_codigo"], r["cidade"]) if x),
                           "rota": f"projeto/{r['codigo']}", "score": 0 if exato else 1 if prefixo else 2})

    for r in ([] if fundo else con.execute("""SELECT codigo, titulo, projeto_codigo, tipo_documento
                              FROM item
                             WHERE codigo LIKE ? OR norm(titulo) LIKE ?
                             LIMIT 10""", (like, nl)).fetchall()):
        exato = str(r["codigo"]).upper() == termo.upper()
        prefixo = str(r["codigo"]).upper().startswith(termo.upper())
        resultados.append({"tipo": "documento", "codigo": r["codigo"], "titulo": r["titulo"] or r["tipo_documento"] or "Documento",
                           "subtitulo": r["projeto_codigo"], "rota": f"item/{r['codigo']}",
                           "score": 0 if exato else 1 if prefixo else 2})

    for r in ([] if fundo else con.execute("""SELECT DISTINCT a.id, a.forma_autorizada, a.tipo
                              FROM agente a
                              LEFT JOIN agente_forma_variante v ON v.agente_id=a.id
                             WHERE norm(a.forma_autorizada) LIKE ? OR norm(v.forma) LIKE ?
                             LIMIT 10""", (nl, nl)).fetchall()):
        prefixo = _norm(r["forma_autorizada"]).startswith(nt)
        fundos = [x[0] for x in con.execute("SELECT fundo_codigo FROM fundo_agente WHERE agente_id=? ORDER BY fundo_codigo", (r["id"],))]
        resultados.append({"tipo": "arquiteto", "codigo": " · ".join(fundos) if fundos else "", "titulo": r["forma_autorizada"],
                           "subtitulo": str(r["tipo"]).replace("_", " "), "rota": "arquitetos", "agente_id": r["id"],
                           "filtro": r["forma_autorizada"], "score": 1 if prefixo else 2})

    con.close()
    ordem_tipo = {"fundo": 0, "projeto": 1, "documento": 2, "arquiteto": 3}
    resultados.sort(key=lambda x: (x["score"], ordem_tipo.get(x["tipo"], 9), x["titulo"].lower()))
    for x in resultados:
        x.pop("score", None)
    return {"q": termo, "resultados": resultados[:limite]}

# ---------------- entrada de acervo ----------------
class NovaEntrada(BaseModel):
    fundo_codigo: str
    tipo: str
    data: str | None = None
    entregue_por: str | None = None
    contato: str | None = None
    documento: str | None = None
    conteudo: str | None = None
    volumes: int | None = None
    estado_conservacao: str | None = None
    observacoes: str | None = None


@router.get("/fundos/{codigo}/entradas")
def entradas(codigo: str, u: dict = Depends(auth.exige("leitura"))) -> list[dict]:
    con = connect(); rows = con.execute("SELECT * FROM entrada_acervo WHERE fundo_codigo=? ORDER BY data DESC, id DESC", (codigo,)).fetchall(); con.close()
    return [dict(r) for r in rows]


@router.post("/entradas")
def criar_entrada(d: NovaEntrada, u: dict = Depends(auth.exige("operador"))) -> dict:
    if d.tipo not in ("doacao", "comodato", "deposito", "compra", "transferencia", "outro"):
        raise HTTPException(400, "Tipo inválido")
    if d.estado_conservacao and d.estado_conservacao not in ("bom", "regular", "ruim", "critico"):
        raise HTTPException(400, "Estado de conservação inválido")
    con = connect()
    if not con.execute("SELECT 1 FROM fundo WHERE codigo=?", (d.fundo_codigo,)).fetchone():
        con.close(); raise HTTPException(404, "Fundo não existe")
    eid = con.execute("""INSERT INTO entrada_acervo (fundo_codigo, tipo, data, entregue_por, contato, documento, conteudo, volumes, estado_conservacao, observacoes, registrado_por)
                         VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (d.fundo_codigo, d.tipo, d.data, d.entregue_por, d.contato, d.documento, d.conteudo, d.volumes, d.estado_conservacao, d.observacoes, u["email"])).lastrowid
    # procedência do fundo (ISAD 3.2.4) preenchida se estiver vazia
    con.execute("UPDATE fundo SET procedencia=COALESCE(NULLIF(procedencia,''), ?) WHERE codigo=?",
                (f"{TIPO_ENTRADA.get(d.tipo, d.tipo.capitalize())}{' de ' + d.entregue_por if d.entregue_por else ''}{' em ' + d.data if d.data else ''}", d.fundo_codigo))
    _evento(con, "fundo", d.fundo_codigo, "entrada_registrada", u["email"], {"tipo": d.tipo, "volumes": d.volumes})
    con.commit(); con.close()
    from .rotas_fundos import _descricao_no_site
    _descricao_no_site(d.fundo_codigo, u["email"])   # B1: a forma de entrada aparece no texto do fundo no site
    return {"id": eid}


# ---------------- direitos ----------------
class Direitos(BaseModel):
    situacao: str
    titular: str | None = None
    documento_autorizacao: str | None = None
    data_autorizacao: str | None = None
    validade: str | None = None
    resolucao_max: str = "jpg_3000"
    credito_exigido: str | None = None
    licenca: str | None = None
    restricoes: str | None = None


@router.get("/fundos/{codigo}/direitos")
def direitos(codigo: str, u: dict = Depends(auth.exige("leitura"))) -> dict:
    con = connect()
    r = con.execute("SELECT * FROM direitos_fundo WHERE fundo_codigo=?", (codigo,)).fetchone()
    f = con.execute("SELECT titulo FROM fundo WHERE codigo=?", (codigo,)).fetchone()
    con.close()
    d = dict(r) if r else {"fundo_codigo": codigo, "situacao": "nao_definida", "resolucao_max": "jpg_3000"}
    nome = f["titulo"] if f else codigo
    # Modelo operacional derivado do Termo de Doação padrão CAMP.
    # Não muda a situação jurídica: só é autorizado se houver termo/documento registrado.
    d["modelo_padrao"] = {
        "nome": "Termo de Doação de Acervo — CAMP",
        "propriedade_fisica_digital": True,
        "preservacao_higienizacao_catalogacao": True,
        "digitalizacao": True,
        "restauracao_quando_necessaria": True,
        "consulta_publica": True,
        "pesquisa": True,
        "exposicoes": True,
        "publicacoes": True,
        "redes_sociais_plataformas_digitais": True,
        "uso_educativo_cientifico": True,
        "uso_editorial": True,
        "uso_comercial_reproducoes": True,
        "licenciamento_cultural": True,
        "identificacao_doador_autor": True,
        "irrevogavel_irretratavel": True,
        "sem_contrapartida_financeira": True,
        "credito_sugerido": f"Acervo {nome} / CAMP",
        "validade_padrao": "sem prazo",
    }
    con = connect()
    try:
        t = con.execute("SELECT nome, tamanho, enviado_por, enviado_em FROM termo_direitos WHERE fundo_codigo=?", (codigo,)).fetchone()
    finally:
        con.close()
    d["termo"] = dict(t) if t else None
    return d


LIMITE_TERMO = 15 * 1024 * 1024


@router.put("/fundos/{codigo}/direitos/termo")
async def enviar_termo(codigo: str, request: Request, u: dict = Depends(auth.exige("admin"))) -> dict:
    """H14: o PDF do termo assinado (corpo cru, como a foto de perfil). Substitui o anterior."""
    from urllib.parse import unquote
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > LIMITE_TERMO:
        raise HTTPException(413, "Arquivo grande demais (máximo 15 MB).")
    dados = await request.body()
    if len(dados) > LIMITE_TERMO:
        raise HTTPException(413, "Arquivo grande demais (máximo 15 MB).")
    if not dados.startswith(b"%PDF-"):
        raise HTTPException(400, "Envie o termo em PDF.")
    nome = unquote(request.headers.get("x-nome-arquivo") or "")[:120] or f"termo-{codigo}.pdf"
    con = connect()
    try:
        if not con.execute("SELECT 1 FROM fundo WHERE codigo=?", (codigo,)).fetchone():
            raise HTTPException(404, "Fundo não existe")
        con.execute("""INSERT INTO termo_direitos (fundo_codigo, arquivo, nome, tamanho, enviado_por, enviado_em) VALUES (?,?,?,?,?,datetime('now'))
                       ON CONFLICT(fundo_codigo) DO UPDATE SET arquivo=excluded.arquivo, nome=excluded.nome, tamanho=excluded.tamanho,
                       enviado_por=excluded.enviado_por, enviado_em=datetime('now')""", (codigo, dados, nome, len(dados), u["email"]))
        _evento(con, "fundo", codigo, "termo_direitos", u["email"], {"nome": nome, "bytes": len(dados)})
        con.commit()
    finally:
        con.close()
    return {"ok": True, "nome": nome, "tamanho": len(dados)}


@router.get("/fundos/{codigo}/direitos/termo")
def ver_termo(codigo: str, u: dict = Depends(auth.exige("admin"))) -> Response:
    con = connect()
    try:
        r = con.execute("SELECT arquivo, nome FROM termo_direitos WHERE fundo_codigo=?", (codigo,)).fetchone()
    finally:
        con.close()
    if not r:
        raise HTTPException(404, "Nenhum termo anexado")
    from urllib.parse import quote
    return Response(bytes(r["arquivo"]), media_type="application/pdf",
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                             "Content-Disposition": f"inline; filename*=UTF-8''{quote(r['nome'] or 'termo.pdf')}"})


@router.put("/fundos/{codigo}/direitos")
def salvar_direitos(codigo: str, d: Direitos, u: dict = Depends(auth.exige("admin"))) -> dict:
    if d.situacao not in ("nao_definida", "autorizado", "restrito", "nao_autorizado"):
        raise HTTPException(400, "Situação inválida")
    if d.resolucao_max not in ("tif", "jpg_3000", "jpg_1200"):
        raise HTTPException(400, "Resolução inválida")
    con = connect()
    tem_pdf = bool(con.execute("SELECT 1 FROM termo_direitos WHERE fundo_codigo=?", (codigo,)).fetchone())
    if d.situacao == "autorizado" and not (d.documento_autorizacao or "").strip() and not tem_pdf:
        con.close(); raise HTTPException(400, "Para marcar como autorizado, anexe o PDF do termo ou informe o documento/e-mail que autoriza")
    if not con.execute("SELECT 1 FROM fundo WHERE codigo=?", (codigo,)).fetchone():
        con.close(); raise HTTPException(404, "Fundo não existe")
    con.execute("""INSERT INTO direitos_fundo (fundo_codigo, situacao, titular, documento_autorizacao, data_autorizacao, validade, resolucao_max, credito_exigido, licenca, restricoes, atualizado_por, atualizado_em)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
                   ON CONFLICT(fundo_codigo) DO UPDATE SET situacao=excluded.situacao, titular=excluded.titular, documento_autorizacao=excluded.documento_autorizacao,
                   data_autorizacao=excluded.data_autorizacao, validade=excluded.validade, resolucao_max=excluded.resolucao_max, credito_exigido=excluded.credito_exigido,
                   licenca=excluded.licenca, restricoes=excluded.restricoes, atualizado_por=excluded.atualizado_por, atualizado_em=datetime('now')""",
                (codigo, d.situacao, d.titular, d.documento_autorizacao, d.data_autorizacao, d.validade, d.resolucao_max, d.credito_exigido, d.licenca, d.restricoes, u["email"]))
    if d.credito_exigido:
        con.execute("UPDATE fundo SET condicoes_reproducao=COALESCE(NULLIF(condicoes_reproducao,''),?) WHERE codigo=?", (d.credito_exigido, codigo))
    _evento(con, "fundo", codigo, "direitos", u["email"], {"situacao": d.situacao, "resolucao_max": d.resolucao_max})
    con.commit(); con.close()
    from .rotas_fundos import _descricao_no_site
    _descricao_no_site(codigo, u["email"])   # B1: licença, restrições e crédito entram nas condições de reprodução do site
    return {"ok": True}


def direitos_permitem_publicar(con, fundo_codigo: str) -> str | None:
    """None se pode; senão a mensagem do porquê não."""
    r = con.execute("SELECT situacao FROM direitos_fundo WHERE fundo_codigo=?", (fundo_codigo,)).fetchone()
    s = r[0] if r else "nao_definida"
    if s == "autorizado":
        return None
    if s == "nao_definida":      # direitos NÃO PREENCHIDOS não é decisão de ninguém: só bloqueia se a configuração exigir o preenchimento de todos os fundos
        v = con.execute("SELECT valor FROM configuracao WHERE chave='publicacao.exige_direitos'").fetchone()
        if not (v and v[0] == "1"):
            return None
    return {"nao_definida": "Direitos do fundo não definidos — registre a autorização em Fundo → Direitos antes de publicar",
            "restrito": "Fundo com direitos restritos — publicação só com liberação registrada",
            "nao_autorizado": "Fundo sem autorização de publicação"}[s]


# ---------------- localização física ----------------
class NovaLocalizacao(BaseModel):
    tipo: str
    identificador: str
    fundo_codigo: str | None = None
    descricao: str | None = None


class Alocacao(BaseModel):
    localizacao_id: int
    codigos: list[str] = []           # folhas; ou
    projeto_codigo: str | None = None  # todas as folhas do projeto


@router.get("/localizacoes")
def localizacoes(u: dict = Depends(auth.exige("leitura"))) -> list[dict]:
    con = connect()
    rows = con.execute("""SELECT l.*, f.titulo AS fundo, (SELECT COUNT(*) FROM item_localizacao il WHERE il.localizacao_id=l.id) AS itens,
                                 (SELECT GROUP_CONCAT(DISTINCT substr(il.item_codigo,1,10)) FROM item_localizacao il WHERE il.localizacao_id=l.id) AS projetos
                          FROM localizacao_fisica l LEFT JOIN fundo f ON f.codigo=l.fundo_codigo ORDER BY l.fundo_codigo, l.tipo, l.identificador""").fetchall()
    con.close()
    return [dict(r) for r in rows]


@router.post("/localizacoes")
def criar_localizacao(d: NovaLocalizacao, u: dict = Depends(auth.exige("operador"))) -> dict:
    if d.tipo not in ("caixa", "gaveta", "tubo", "mapoteca", "estante"):
        raise HTTPException(400, "Tipo inválido")
    ident = d.identificador.strip().upper()
    if not ident:
        raise HTTPException(400, "Informe o identificador (ex.: CX07, MAP-02-G3)")
    con = connect()
    if con.execute("SELECT 1 FROM localizacao_fisica WHERE identificador=? AND COALESCE(fundo_codigo,'')=COALESCE(?,'')", (ident, d.fundo_codigo)).fetchone():
        con.close(); raise HTTPException(409, f"Já existe {ident} neste fundo")
    lid = con.execute("INSERT INTO localizacao_fisica (fundo_codigo, tipo, identificador, descricao) VALUES (?,?,?,?)", (d.fundo_codigo, d.tipo, ident, d.descricao)).lastrowid
    _evento(con, "localizacao", lid, "criada", u["email"], {"identificador": ident, "fundo": d.fundo_codigo})
    con.commit(); con.close()
    return {"id": lid, "identificador": ident}


@router.get("/localizacoes/{lid}/itens")
def itens_da_localizacao(lid: int, u: dict = Depends(auth.exige("leitura"))) -> list[dict]:
    con = connect()
    rows = con.execute("""SELECT i.codigo, i.titulo, i.serie_codigo, i.folha, p.titulo AS projeto FROM item_localizacao il JOIN item i ON i.codigo=il.item_codigo
                          JOIN projeto p ON p.codigo=i.projeto_codigo WHERE il.localizacao_id=? ORDER BY i.codigo""", (lid,)).fetchall()
    con.close()
    return [dict(r) for r in rows]


@router.post("/localizacoes/alocar")
def alocar(d: Alocacao, u: dict = Depends(auth.exige("operador"))) -> dict:
    con = connect()
    if not con.execute("SELECT 1 FROM localizacao_fisica WHERE id=?", (d.localizacao_id,)).fetchone():
        con.close(); raise HTTPException(404, "Localização não existe")
    cods = [c.strip().upper() for c in d.codigos if c.strip()]
    if d.projeto_codigo and d.projeto_codigo.strip():
        pc = d.projeto_codigo.strip().upper()
        if not con.execute("SELECT 1 FROM projeto WHERE codigo=?", (pc,)).fetchone():
            con.close(); raise HTTPException(400, f"Projeto {pc} não existe")
        do_projeto = [r[0] for r in con.execute("SELECT codigo FROM item WHERE projeto_codigo=?", (pc,))]
        if not do_projeto and not cods:
            con.close(); raise HTTPException(400, f"{pc} não tem folhas no painel ainda")
        cods += do_projeto
    elif not cods:
        con.close(); raise HTTPException(400, "Informe o projeto inteiro ou ao menos um código de folha")
    ok, nao, projs = 0, [], {}
    for c in dict.fromkeys(cods):
        r = con.execute("SELECT i.projeto_codigo, p.titulo FROM item i JOIN projeto p ON p.codigo=i.projeto_codigo WHERE i.codigo=?", (c,)).fetchone()
        if r:
            con.execute("INSERT OR REPLACE INTO item_localizacao (item_codigo, localizacao_id) VALUES (?,?)", (c, d.localizacao_id)); ok += 1
            projs[r[0]] = r[1]
        else:
            nao.append(c)
    loc = con.execute("SELECT identificador FROM localizacao_fisica WHERE id=?", (d.localizacao_id,)).fetchone()[0]
    _evento(con, "localizacao", d.localizacao_id, "alocacao", u["email"], {"itens": ok})
    con.commit(); con.close()
    # H20 · o resultado diz o objeto: "6 folhas de Casa Tarumã alocadas em CX-001"
    de = f" de {next(iter(projs.values()))}" if len(projs) == 1 else (f" de {len(projs)} projetos" if projs else "")
    mensagem = (f"{ok} folha{'s' if ok != 1 else ''}{de} alocada{'s' if ok != 1 else ''} em {loc}" if ok else f"Nenhuma folha alocada em {loc}")
    return {"alocados": ok, "nao_encontrados": nao, "mensagem": mensagem, "localizacao": loc, "projetos": list(projs)}


@router.get("/localizacoes/resumo")
def resumo_localizacoes(u: dict = Depends(auth.exige("leitura"))) -> list[dict]:
    """H20 · Visão por fundo: "F026: 3 caixas, 2 tubos, 214 de 238 folhas localizadas"."""
    con = connect()
    tipos: dict[str, dict] = {}
    for r in con.execute("SELECT COALESCE(fundo_codigo,'') AS f, tipo, COUNT(*) AS n FROM localizacao_fisica GROUP BY 1, 2"):
        tipos.setdefault(r["f"], {})[r["tipo"]] = r["n"]
    rows = con.execute("""SELECT f.codigo, f.titulo, COUNT(i.codigo) AS folhas, COUNT(il.item_codigo) AS localizadas
                            FROM fundo f JOIN projeto p ON p.fundo_codigo=f.codigo AND p.mesclado_em IS NULL AND p.descartado_em IS NULL
                            JOIN item i ON i.projeto_codigo=p.codigo LEFT JOIN item_localizacao il ON il.item_codigo=i.codigo
                           GROUP BY f.codigo ORDER BY f.codigo""").fetchall()
    con.close()
    vistos, out = set(), []
    for r in rows:
        vistos.add(r["codigo"])
        out.append({"fundo_codigo": r["codigo"], "fundo": r["titulo"], "folhas": r["folhas"], "localizadas": r["localizadas"], "tipos": tipos.get(r["codigo"], {})})
    out += [{"fundo_codigo": f or None, "fundo": None, "folhas": 0, "localizadas": 0, "tipos": t} for f, t in tipos.items() if f not in vistos]
    return out


@router.get("/localizacoes/sem-lugar")
def sem_lugar(fundo: str, u: dict = Depends(auth.exige("leitura"))) -> list[dict]:
    """H20 · Projetos do fundo com folhas ainda sem localização (o link do resumo)."""
    con = connect()
    rows = con.execute("""SELECT p.codigo, p.titulo, COUNT(*) AS faltam FROM item i JOIN projeto p ON p.codigo=i.projeto_codigo
                           WHERE p.fundo_codigo=? AND p.mesclado_em IS NULL AND p.descartado_em IS NULL AND NOT EXISTS (SELECT 1 FROM item_localizacao il WHERE il.item_codigo=i.codigo)
                           GROUP BY p.codigo ORDER BY p.codigo""", (fundo.strip().upper(),)).fetchall()
    con.close()
    return [dict(r) for r in rows]


@router.get("/itens/{codigo}/localizacao")
def localizacao_do_item(codigo: str, u: dict = Depends(auth.exige("leitura"))) -> dict | None:
    con = connect()
    r = con.execute("SELECT l.* FROM item_localizacao il JOIN localizacao_fisica l ON l.id=il.localizacao_id WHERE il.item_codigo=?", (codigo,)).fetchone()
    con.close()
    return dict(r) if r else None

@router.get("/projetos/{codigo}/volumes")
def volumes_do_projeto(codigo: str, u: dict = Depends(auth.exige("leitura"))) -> list[dict]:
    """Embalagens/localizações físicas de um projeto, com contagem real de documentos."""
    con = connect()
    rows = con.execute("""
        SELECT l.id, l.tipo, l.identificador, l.descricao,
               COUNT(DISTINCT il.item_codigo) AS quantidade_documentos
          FROM item_localizacao il
          JOIN item i ON i.codigo=il.item_codigo
          JOIN localizacao_fisica l ON l.id=il.localizacao_id
         WHERE i.projeto_codigo=?
         GROUP BY l.id, l.tipo, l.identificador, l.descricao
         ORDER BY l.id
    """, (codigo,)).fetchall()
    con.close()
    return [
        {**dict(r), "volume": n, "total_volumes": len(rows)}
        for n, r in enumerate(rows, 1)
    ]



# ---------------- estações e saúde do site ----------------
def _porta(ip: str, porta: int, timeout: float = 0.8) -> bool:
    if not ip:
        return False
    try:
        with socket.create_connection((ip, porta), timeout=timeout):
            return True
    except OSError:
        return False


def _ping(ip: str, timeout: float = 1.2) -> bool:
    """Saúde primária da máquina: responde na rede, sem exigir serviço específico."""
    if not ip:
        return False
    try:
        r = subprocess.run(
            ["ping", "-c", "1", "-W", str(max(1, int(timeout))), ip],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout + 0.8,
            check=False,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _estado_qnap(raiz: Path) -> tuple[bool, str | None]:
    """(montado, motivo). Montado de verdade = a pasta existe E é ponto de montagem ou tem conteúdo.
    Uma pasta VAZIA criada à mão não conta (era o falso "ok" de antes). motivo: nao_existe | vazia | None."""
    try:
        if not raiz.is_dir():
            return False, "nao_existe"
        if os.path.ismount(raiz):
            return True, None
        if any(True for _ in raiz.iterdir()):
            return True, None
        return False, "vazia"
    except OSError:
        return False, "nao_existe"


# ---- sondas de rede (ping, porta, site, estado do QNAP): em PARALELO, em SEGUNDO PLANO e servidas do cache ----
# UX-12 (26/10, logs: /api/estacoes alternava 20 ms e 3–10 s): o cache de 30 s já existia, mas quando vencia a requisição ESPERAVA
# o ping às estações desligadas (~2 s cada), a porta e o site (até 15 s). Agora a tela recebe na hora a última medição e, se ela
# venceu, uma nova roda em segundo plano (stale-while-revalidate). Só a primeira vez (nada medido ainda) espera um pouco
# (PRAZO_PRIMEIRA_S); o que não ficou pronto volta como "não medido" (None). ?fresco=1 (botão "Atualizar agora") mede e espera.
import concurrent.futures as _cf
import threading as _th
_SONDAS: dict = {}
_SONDAS_LOCK = _th.Lock()
_EM_CURSO: dict = {}
TTL_SONDA_S = 30.0
PRAZO_PRIMEIRA_S = 1.5
_SITE_ESTADOS: list = []
_POOL_SONDAS = _cf.ThreadPoolExecutor(max_workers=12, thread_name_prefix="sonda")


def _rodar_sonda(chave, fn):
    try:
        r = fn()
        with _SONDAS_LOCK:
            _SONDAS[chave] = (time.monotonic(), r)
        return r
    finally:
        with _SONDAS_LOCK:
            _EM_CURSO.pop(chave, None)


def _agendar_sonda(chave, fn):
    """Uma medição por chave de cada vez: se já há uma rodando, devolve a mesma (nada de 10 pings iguais em fila)."""
    with _SONDAS_LOCK:
        f = _EM_CURSO.get(chave)
        if f is None:
            f = _EM_CURSO[chave] = _POOL_SONDAS.submit(_rodar_sonda, chave, fn)
    return f


def _sonda(chave, fn, fresco: bool = False):
    """O valor em cache (vencido ou não) ou, quando não há nenhum (ou fresco), o Future da medição."""
    with _SONDAS_LOCK:
        v = _SONDAS.get(chave)
    if fresco or v is None:
        return _agendar_sonda(chave, fn)
    if time.monotonic() - v[0] >= TTL_SONDA_S:
        _agendar_sonda(chave, fn)          # renova em segundo plano; a tela fica com a última medição
    return v[1]


def _valor_sonda(x, ate: float | None, padrao=None):
    """Valor de _sonda: o próprio valor, ou espera o Future até o instante `ate` (None = o quanto precisar)."""
    if not isinstance(x, _cf.Future):
        return x
    try:
        return x.result(timeout=None if ate is None else max(0.0, ate - time.monotonic()))
    except _cf.TimeoutError:
        return padrao


def _qnap_estado_completo(raiz: Path, entrada: Path | None, prontos: Path) -> dict:
    """O que a tela mostra das pastas do QNAP. Mexe no SMB (montagem presa trava): por isso também é uma sonda em segundo plano."""
    montado, motivo = _estado_qnap(raiz)
    def existe(x: Path) -> bool:
        try:
            return x.exists()
        except OSError:
            return False
    return {"montado": montado, "motivo": motivo, "entrada_montada": existe(entrada) if entrada else None, "prontos_montada": existe(prontos)}


def _medir_site(url: str) -> dict:
    """Três estados: online (< 3 s), lento (3 a 15 s: o site responde, só demora) e sem_resposta (15 s sem resposta, erro de rede ou status 5xx).
    Só 'sem_resposta' DUAS medições seguidas vira alerta (o site lento não pode alternar entre online e offline).
    27/10 (investigação do site): o estado vem da PÁGINA PÚBLICA (`GET /`, o que o visitante recebe, servida do cache). Antes media o índice
    da API REST (`/wp-json/`, nunca em cache, ~3,4 s) e chamava isso de "site lento". A API continua medida à parte, em `api`
    (só informação: não muda o estado nem o alerta)."""
    import httpx
    t0 = time.time()
    try:
        r = httpx.get(url + "/", timeout=15, follow_redirects=True)
        ms = round((time.time() - t0) * 1000)
        estado = "sem_resposta" if r.status_code >= 500 else ("online" if ms < 3000 else "lento")
        res = {"status": r.status_code, "ms": ms, "ok": r.status_code == 200, "estado": estado, "medido": "pagina_publica"}
    except Exception as e:  # noqa: BLE001
        res = {"status": None, "ok": False, "erro": str(e)[:120], "estado": "sem_resposta", "medido": "pagina_publica"}
    from . import portao_site                                      # CAMP-SITE-CARGA: página pública sem resposta = site sobrecarregado: pausa os envios
    if res["estado"] == "sem_resposta":
        portao_site.registrar_falha("a página pública não respondeu" if res.get("status") is None else f"a página pública respondeu {res['status']}")
    res["envios_site"] = portao_site.estado()
    if res["envios_site"]["disjuntor_aberto"]:
        res["api"] = {"status": None, "pausado": True}             # não toca a API (não fica em cache, pesa no site) enquanto o disjuntor está aberto
    elif res["status"] is not None and res["status"] < 500:          # a API do site (o que o painel usa para publicar), só quando a página respondeu
        m0 = time.monotonic()
        try:
            ra = httpx.get(url + "/wp-json/", timeout=15, follow_redirects=True)
            res["api"] = {"status": ra.status_code, "ms": round((time.monotonic() - m0) * 1000)}
        except Exception as e:  # noqa: BLE001
            res["api"] = {"status": None, "erro": str(e)[:120]}
    from .contagens import agora_iso
    res["medido_em"] = agora_iso()                       # UX-05: a tela diz "medido há X" (Home e Máquinas mostram a MESMA medição)
    with _SONDAS_LOCK:
        _SITE_ESTADOS.append(res["estado"]); del _SITE_ESTADOS[:-2]
        res["alerta"] = len(_SITE_ESTADOS) == 2 and all(x == "sem_resposta" for x in _SITE_ESTADOS)
    return res



def site_em_cache(url: str) -> dict:
    """A última medição do site (a mesma de /api/estacoes), SEM ir à rede: para quem não pode esperar 15 s (faixa do painel inicial)."""
    with _SONDAS_LOCK:
        v = _SONDAS.get(("http", url))
    return dict(v[1]) if v else {}


@router.get("/estacoes")
def estacoes(fresco: int = 0, u: dict = Depends(auth.exige("leitura"))) -> dict:
    con = connect()
    raiz = Path(_cfg(con, "qnap.raiz", settings.CAMP_QNAP_ROOT))
    entrada_txt = _cfg(con, "qnap.entrada_captura", "")
    prontos_txt = _cfg(con, "qnap.prontos_raiz", "")
    entrada = Path(entrada_txt) if entrada_txt else None
    prontos = Path(prontos_txt) if prontos_txt else raiz

    fr = bool(fresco)
    ate = None if fr else time.monotonic() + PRAZO_PRIMEIRA_S
    f_qnap = _sonda(("qnap", str(raiz), entrada_txt, str(prontos)), lambda: _qnap_estado_completo(raiz, entrada, prontos), fr)
    out = {
        "qnap": {
            "raiz": str(raiz),
            "montado": None,
            "motivo": None,
            "entrada_captura": str(entrada) if entrada else None,
            "entrada_montada": None,
            "prontos_raiz": str(prontos),
            "prontos_montada": None,
        },
        "maquinas": [],
        "pipeline": {
            "entrada_bruta": 0,
            "prontos": 0,
            "aguardando_revisao": 0,
        },
        "site": {},
    }

    # espaço, entrada bruta e lotes prontos vêm da ÚLTIMA COLETA (qnap_coletor): varrer o QNAP por SMB a cada abertura
    # da tela era lento e travava o painel com a montagem presa.
    from .qnap_coletor import ultima
    snap = ultima(con)
    if snap:
        if snap["total_gb"]:
            out["qnap"].update({"total_gb": round(snap["total_gb"]), "livre_gb": round(snap["livre_gb"] or 0),
                                "uso_pct": round(100 * (snap["total_gb"] - (snap["livre_gb"] or 0)) / snap["total_gb"])})
        out["pipeline"]["entrada_bruta"] = snap["entrada_bruta"] or 0
        out["pipeline"]["prontos"] = snap["prontos"] or 0
        out["qnap"]["coletado_em"] = snap["coletado_em"]
        from .qnap_coletor import nivel_espaco
        nivel, pct = nivel_espaco(con, snap["total_gb"], snap["livre_gb"])
        out["qnap"].update({"nivel_espaco": nivel, "livre_pct": pct})
    else:
        out["qnap"]["coletando"] = True

    # UX-05: "lotes lidos esperando importar e conferir" = o material novo das contagens (o mesmo número do menu e da Home)
    from . import contagens as cg
    cont = cg.medir(con, usuario_id=u.get("id"))
    out["pipeline"]["aguardando_revisao"] = cont["material_novo"]
    out["contagens"] = cont

    heartbeats = {r["estacao_id"]: dict(r) for r in con.execute("""
        SELECT *,
               CAST((julianday('now') - julianday(atualizado_em)) * 86400 AS INTEGER) AS idade_segundos
          FROM estacao_heartbeat
    """).fetchall()}
    estacoes_cfg = [
        ("foto1", "Estação Foto 1", "estacao.foto1.ip", "foto",
         "Fotos, negativos, slides, transparências", None),
        ("foto2", "Estação Foto 2", "estacao.foto2.ip", "foto",
         "Fotos, negativos, slides, transparências", None),
        ("contex1", "Estação Contex 1", "estacao.contex1.ip", "contex",
         "Pranchas, croquis, desenhos e materiais grandes", None),
        ("contex2", "Estação Contex 2", "estacao.contex2.ip", "contex",
         "Pranchas, croquis, desenhos e materiais grandes", None),
        ("universal1", "Estação Universal 1", "estacao.universal1.ip", "universal",
         "Qualquer material; operador escolhe tipo e informa dados", None),
        ("universal2", "Estação Universal 2", "estacao.universal2.ip", "universal",
         "Qualquer material; operador escolhe tipo e informa dados", None),
        ("campvision2", "CAMP Vision 2", "campvision2.ip", "processamento",
         "Lê imagens, gera JSON/EXIF e organiza na pasta final", 22),
        (None, "QNAP TS-932PX", "qnap.ip", "armazenamento",
         "Entrada bruta e acervo final", 445),
    ]
    url = _cfg(con, "wp.url", settings.WP_BASE_URL)
    f_site = _sonda(("http", url), lambda: _medir_site(url), fr)
    sondas: dict = {}
    for _eid, _n, _ch, _t, _f, _porta_s in estacoes_cfg:
        _ip = _cfg(con, _ch)
        if _ip:
            sondas[_ch] = (_sonda(("ping", _ip), lambda ip=_ip: _ping(ip), fr),
                           _sonda(("porta", _ip, _porta_s), lambda ip=_ip, p=_porta_s: _porta(ip, p), fr) if _porta_s else None)
    out["qnap"].update(_valor_sonda(f_qnap, ate) or {})
    for estacao_id, nome, chave, tipo, funcao, porta_servico in estacoes_cfg:
        ip = _cfg(con, chave)
        online = _valor_sonda(sondas[chave][0], ate) if ip else None
        hb = heartbeats.get(estacao_id) if estacao_id else None
        app_online = bool(hb and hb["idade_segundos"] is not None and hb["idade_segundos"] <= 75)
        try:                                              # detalhe antigo ou quebrado nunca derruba a tela
            det_hb = json.loads(hb["detalhe"]) if hb and hb.get("detalhe") else {}
            det_hb = det_hb if isinstance(det_hb, dict) else {}
        except (ValueError, TypeError):
            det_hb = {}
        item = {
            "estacao_id": estacao_id,
            "config_chave": chave,
            "nome": nome,
            "tipo": tipo,
            "funcao": funcao,
            "ip": ip or None,
            "online": online,
            "metodo": "ping" if ip else None,
            "app_online": app_online if estacao_id else None,
            "app_estado": hb.get("estado") if hb else None,
            "app_versao": hb.get("versao") if hb else None,
            "app_hostname": hb.get("hostname") if hb else None,
            "app_ip_local": hb.get("ip_local") if hb else None,
            "app_operador": hb.get("operador") if hb else None,
            "app_fundo": hb.get("fundo_codigo") if hb else None,
            "app_projeto": hb.get("projeto_codigo") if hb else None,
            "app_detalhe": det_hb or None,
            "app_situacao": det_hb.get("situacao"),
            "app_alerta": det_hb.get("alerta") if isinstance(det_hb.get("alerta"), str) else None,
            "app_contrato": det_hb.get("contrato"),
            "aviso_contrato": __import__("app.contrato", fromlist=["aviso_contrato"]).aviso_contrato(det_hb.get("contrato")),
            "app_ultimo_erro": hb.get("ultimo_erro") if hb else None,
            "app_heartbeat_em": hb.get("atualizado_em") if hb else None,
            "app_heartbeat_idade_segundos": hb.get("idade_segundos") if hb else None,
        }
        if ip and porta_servico:
            item["servico"] = {
                "porta": porta_servico,
                "online": _valor_sonda(sondas[chave][1], ate) if sondas.get(chave) and sondas[chave][1] else None,
                "nome": "SSH" if porta_servico == 22 else "SMB",
            }
        out["maquinas"].append(item)


    from . import sincronizador as _sz
    s = con.execute("SELECT * FROM sincronizacao ORDER BY id DESC LIMIT 1").fetchone()
    out["site"] = {
        "ultima_sincronizacao": dict(s) if s else None,
        "divergencias": cont["site_divergencias"],
        "escritas_pendentes": con.execute("SELECT COUNT(*) FROM divergencia_site WHERE resolvida=0 AND campo LIKE 'pendente%'").fetchone()[0],
        # UX-40/UX-47: o que o botão "Enviar as N agora" manda (correções de folhas + escritas pendentes de fundo, projeto e arquiteto); prontas = podem sair já
        "correcoes_fila": __import__("app.fila_correcao_site", fromlist=["contar"]).contar(con),
        "rascunhos_no_site": con.execute("SELECT COUNT(*) FROM wp_item WHERE status='draft'").fetchone()[0],
        "publicados_sem_codigo": con.execute("SELECT COUNT(*) FROM wp_item WHERE status='publish' AND codigo_detectado IS NULL").fetchone()[0],
        "intervalo_sync_min": str(_sz.intervalo_min(con)),
        # 27/10: a conferência completa leva minutos; abaixo disso a tela recomenda (não muda a configuração de ninguém)
        "intervalo_sync_recomendado_min": _sz.INTERVALO_RECOMENDADO_MIN,
        "sincronizando": _sz._SYNC_LOCK.locked(),
    }
    out["site"]["http"] = _valor_sonda(f_site, ate)          # None = ainda não medido (a tela diz "Site sem medida")
    from .rede import negadas_por_token
    admin_ = u.get("papel") in ("admin", "master")
    out["estacoes_negadas"] = [{**n, "ip": n["ip"] if admin_ else None} for n in negadas_por_token(con)]   # IP só para admin
    try:
        out["backup"] = bk.estado_publico()
    except Exception as e:  # noqa: BLE001  (o painel nunca cai por causa do indicador de backup)
        out["backup"] = {"existe": False, "erro": str(e)[:120]}
    # UX-05: o resumo das estações e o estado do topo (o PIOR entre QNAP, site, CAMP Vision, cópias) saem daqui, uma regra só
    out["estacoes_resumo"] = cg.estacoes_ligadas(out["maquinas"])
    try:
        # a sentinela da réplica fica no QNAP (SMB): também é uma sonda em segundo plano (UX-12), nunca lida dentro da requisição
        from . import replica as _rp
        raiz_rp = _cfg(con, "replica.raiz", "")
        rp = (_valor_sonda(_sonda(("replica", raiz_rp), lambda: _rp.medir(raiz_rp), fr), ate, {"configurada": True, "nivel": None})
              if raiz_rp.strip() else _rp.estado_de(""))
        out["estado_geral"] = cg.estado_geral(con, qnap_montado=out["qnap"].get("montado"), site_http=out["site"]["http"], backup=out.get("backup"),
                                              maquinas=out["maquinas"], replica_estado=rp)
        # UX-02: o bloco "Preservação" (quantas cópias as imagens têm) e a data da última cópia válida (da mesma sonda)
        _rp.registrar_marca(con, rp)
        con.commit()
        out["preservacao"] = _rp.preservacao(con, {**rp, "destino_livre_pct": rp.get("destino_livre_pct")})
        q_ = (out["preservacao"].get("qnap") or {})
        if out.get("qnap", {}).get("total_gb") is not None:
            out["qnap"]["dias_ate_encher"] = q_.get("dias_ate_encher")
    finally:
        con.close()
    return out


@router.get("/backup")
def backup_estado(u: dict = Depends(auth.exige("admin"))) -> dict:
    return {**bk.estado(), "destino_extra": bk.destino_extra_configurado()}


@router.post("/backup/agora")
def backup_agora(tarefa: int = 0, u: dict = Depends(auth.exige("admin"))):
    """?tarefa=1 (H4): roda em segundo plano e devolve {tarefa_id}."""
    if not tarefa:
        return _backup_agora(u)
    from . import tarefas

    def rodar(p) -> dict:
        p.passo("Copiando o banco de dados")
        r = _backup_agora(u)
        extra = r.get("extra")
        b = r["tamanho_bytes"]
        from .formato import tamanho_br
        tam = tamanho_br(b / 1048576, "MB") if b >= 1048576 else f"{max(1, round(b / 1024))} KB"   # UX-33: "1.548,1 MB"
        return {**r, "mensagem": f"Backup feito: {tam}" + (" · a cópia extra FALHOU" if extra and not extra.get("ok") else "") + "."}
    return tarefas.iniciar("backup", "backup", u, rodar)


def _backup_agora(u: dict) -> dict:
    try:
        r = bk.fazer_backup(destino_extra=bk.destino_extra_configurado())
    except bk.BackupErro as e:
        raise HTTPException(500, f"O backup falhou: {e}")
    con = connect()
    try:
        con.execute("INSERT INTO evento (entidade, codigo, tipo, ator, detalhe) VALUES ('sistema','backup','backup_manual',?,?)",
                    (u["email"], json.dumps({"arquivo": r["arquivo"], "tamanho_bytes": r["tamanho_bytes"],
                                             "extra": r["extra"], "removidos": r["removidos"]}, ensure_ascii=False)))
        con.commit()
    finally:
        con.close()
    return {"ok": True, **r}



# ---------------- logs técnicos ----------------
@router.get("/logs")
def logs_tecnicos(nivel: str | None = None, q: str | None = None, limite: int = 200,
                  u: dict = Depends(auth.exige("admin"))) -> dict:
    """Últimos eventos técnicos. Nunca inclui corpo de requisição, senha, cookie ou token."""
    itens = ler_logs(limite=min(limite, 1000), nivel=nivel, q=q)
    resumo = {
        "total_retornado": len(itens),
        "erros": sum(1 for x in itens if x.get("nivel") == "ERROR"),
        "avisos": sum(1 for x in itens if x.get("nivel") == "WARNING"),
        "arquivo": str(LOG_FILE),
    }
    return {"resumo": resumo, "itens": itens}

# ---------------- auditoria ----------------
# H23 · filtros rápidos em linguagem ("Publicações", "Edições", "Pedidos", "Feito pelo CAMP Vision")
_GRUPOS_EVENTO = {
    "publicacoes": "(tipo LIKE '%publica%' OR tipo LIKE 'site\\_%' ESCAPE '\\' OR tipo IN ('fora_do_ar','status_site','autorizado_ao_publicar'))",
    "edicoes": "(tipo LIKE '%edit%' OR tipo IN ('direitos','autorizado_em_lote','autorizacao_em_lote','autoria_registrada','capa_escolhida','ordem_folhas','ordem_folhas_limpa','retrato_atualizado','retrato_removido','biografia_apagada','termo_direitos','giro','giro_manual','giro_no_site','giro_marcado','foto_atualizada','foto_removida','folha_retida','folha_liberada','projeto_mesclado','folha_movida','lote_movido','duplicata_marcada','duplicata_desmarcada','duplicatas_sugestao_dispensada','espelho','consenso_aplicado','ajuste_imagem','ajuste_desfeito','recorte_auto_recusado','recorte_auto_aceito'))",
    "pedidos": "(entidade IN ('solicitacao','uso') OR tipo LIKE 'uso\\_%' ESCAPE '\\')",
    "campvision": "(ator LIKE '%vision%' OR ator IN ('importacao','campvision','cv') OR tipo IN ('material_novo_pronto','material_adicionado_ao_existente','releitura_concluida','folhas_importadas_do_lote','importacao_folhas'))",
}


@router.get("/eventos")
def eventos(entidade: str | None = None, ator: str | None = None, tipo: str | None = None, q: str | None = None,
            desde: str | None = None, limite: int = 200, pagina: int = 1, por_pagina: int | None = None, grupo: str | None = None,
            incluir_reimportacoes_sem_novidade: bool = False, quem: str | None = None,
            u: dict = Depends(auth.exige("admin"))) -> dict:
    # paginação: pagina/por_pagina (máx. 1000). Sem por_pagina vale o antigo "limite" (compatibilidade).
    por = max(1, min(por_pagina if por_pagina else limite, 1000)); pagina = max(1, pagina)
    con = connect()
    sql = "SELECT * FROM evento WHERE 1=1"; p: list = []
    if not incluir_reimportacoes_sem_novidade:
        from .historico_importacao import SQL_EVENTOS_COM_ATIVIDADE
        sql += " AND " + SQL_EVENTOS_COM_ATIVIDADE
    if entidade: sql += " AND entidade=?"; p.append(entidade)
    if ator: sql += " AND ator LIKE ?"; p.append(f"%{ator}%")
    # UX-34: "quem" agrupado (Pessoas · Máquinas · Sistema) com nomes legíveis; a chave vira a lista de atores crus
    from . import quem_historico
    grupos_quem, mapa_quem = quem_historico.facetas(con)
    if quem:
        atores_q = mapa_quem.get(quem, [])
        sql += " AND ator IN (" + (",".join("?" * len(atores_q)) or "NULL") + ")"; p += atores_q
    if tipo: sql += " AND tipo LIKE ?"; p.append(f"%{tipo}%")
    if q: sql += " AND (codigo LIKE ? OR detalhe LIKE ?)"; p += [f"%{q}%", f"%{q}%"]
    if desde: sql += " AND quando >= ?"; p.append(desde)
    if grupo in _GRUPOS_EVENTO: sql += " AND " + _GRUPOS_EVENTO[grupo]
    total = con.execute(f"SELECT COUNT(*) FROM ({sql})", p).fetchone()[0]
    rows = con.execute(sql + " ORDER BY id DESC LIMIT ? OFFSET ?", [*p, por, (pagina - 1) * por]).fetchall()
    facetas = {"entidades": [r[0] for r in con.execute("SELECT DISTINCT entidade FROM evento ORDER BY 1")],
               "atores": [r[0] for r in con.execute("SELECT ator FROM evento GROUP BY ator ORDER BY COUNT(*) DESC LIMIT 20")],
               "tipos": [r[0] for r in con.execute("SELECT tipo FROM evento GROUP BY tipo ORDER BY COUNT(*) DESC LIMIT 40")],
               "quem": grupos_quem}
    con.close()
    return {"total": total, "pagina": pagina, "por_pagina": por, "eventos": [dict(r) for r in rows], "facetas": facetas}


# ---- CAMP-SITE-CARGA (26/11/2026): envios ao site em série, com pausa e disjuntor (portao_site.py) ----
def _gravar_pausa_manual(valor: str, quem: str) -> None:
    con = connect()
    try:
        con.execute("""INSERT INTO configuracao (chave, valor, descricao, sensivel) VALUES ('site.envios_pausados', ?, '1 = envios ao site pausados à mão', 0)
                       ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor""", (valor,))
        con.execute("INSERT INTO evento (entidade, codigo, tipo, ator, detalhe) VALUES ('site', 'envios', ?, ?, NULL)",
                    ("envios_site_pausados" if valor == "1" else "envios_site_retomados", quem))
        con.commit()
    finally:
        con.close()


@router.get("/site/envios")
def site_envios(u: dict = Depends(auth.exige("leitura"))) -> dict:
    """Fila dos envios ao site, disjuntor (pausado até HH:MM e por quê) e pausa manual."""
    from . import portao_site
    return portao_site.estado()


@router.post("/site/envios/pausar")
def site_envios_pausar(u: dict = Depends(auth.exige("admin"))) -> dict:
    """Pausar envios ao site: as escritas esperam até Retomar (as pendências ficam; leituras seguem)."""
    from . import portao_site
    _gravar_pausa_manual("1", u["email"])
    portao_site.esquecer_cfg()
    return portao_site.estado()


# ---- CAMP-SINC (02/12/2026): a rotina única de sincronização com o site (sincronizacao.py) ----
@router.get("/sincronizacao")
def sincronizacao_situacao(u: dict = Depends(auth.exige("leitura"))) -> dict:
    """Máquinas → Sincronização com o site: uma linha por tarefa (ritmo, última vez, resultado, duração, próxima) e o portão do site."""
    from . import sincronizacao
    return sincronizacao.situacao()


class _SincAgora(BaseModel):
    tarefa: str | None = None


@router.post("/sincronizacao/agora")
def sincronizacao_agora(body: _SincAgora | None = None, u: dict = Depends(auth.exige("admin"))) -> dict:
    """'Sincronizar tudo agora' (sem tarefa) ou 'Rodar agora' (uma tarefa): em segundo plano, depois da volta que estiver rodando."""
    from . import sincronizacao
    so = (body.tarefa if body else None) or None
    r = sincronizacao.disparar_em_segundo_plano(forcar=True, so=so)
    if r.get("erro"):
        raise HTTPException(400, "Tarefa desconhecida.")
    con = connect()
    try:
        con.execute("INSERT INTO evento (entidade, codigo, tipo, ator, detalhe) VALUES ('site', 'sincronizacao', 'sincronizacao_manual', ?, ?)",
                    (u["email"], so or "tudo"))
        con.commit()
    finally:
        con.close()
    return r


@router.post("/site/envios/retomar")
def site_envios_retomar(u: dict = Depends(auth.exige("admin"))) -> dict:
    """Retomar agora: desliga a pausa manual e fecha o disjuntor (o próximo envio vai na hora; se o site falhar de novo, ele reabre)."""
    from . import portao_site
    _gravar_pausa_manual("0", u["email"])
    portao_site.retomar()
    return portao_site.estado()
