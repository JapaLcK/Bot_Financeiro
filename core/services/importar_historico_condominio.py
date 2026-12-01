"""Importa o histórico mensal (totais por conta) do relatório gerencial da administradora para uma conta
de CONDOMÍNIO: um lançamento por conta x mês, no último dia do mês, 12:00 (fuso do app).

Sinal da planilha: receita NEGATIVA, despesa POSITIVA. Valor < 0 vira receita; valor > 0 vira despesa
(amortização positiva = despesa, antecipação negativa = receita, como na administradora). O saldo se move
por -(soma da planilha); a abertura NÃO é lançamento: é o saldo da conta antes do import, e `aplicar` só
confirma se o saldo final bater com o da planilha (senão desfaz tudo).

Efeitos colaterais: usa só `add_launch_and_update_balance(cur=...)`. Notificação, aprendizado de regra,
orçamento e conciliação ficam em `core.services.carteira.lancar` / handlers, que aqui NÃO são chamados.
O trigger `pb_aviso_escrita` faz `pg_notify` por linha, mas o Postgres funde NOTIFY idêntico dentro da
mesma transação (1 aviso por commit).
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal

import db
from db.accounts import add_launch_and_update_balance
from db.categories import categoria_no_plano, plano_da_conta
from db.categorias_condominio import CATEGORIAS_CONDOMINIO
from db.users import ensure_user_tx, is_conta_condominio
from utils_date import _tz
from utils_text import normalize_text

SOURCE = "historico_condominio"
TOLERANCIA = Decimal("0.01")
# O nome da planilha que `categoria_no_plano` não resolve (casa por token com a despesa "água"). Só vale para
# o código 4001, que as quatro receitas dividem.
_ALIAS_4001 = {"receb. agua - condominios": "receb. rateio"}
_CONTA = re.compile(r"^\d+(?:\.\d+)+\s*-\s*(\d+)$")  # "3.13.01.02.1 - 3185" ou "3.13.01.02.1-3185"
_PARECE_CONTA = re.compile(r"^\d+(?:\.\d+){4,}|[-\u2013]\s*\d+$")  # analítica (5+ níveis) ou código no fim


class ImportacaoErro(ValueError):
    """`.args[0]` é a lista de problemas (str)."""

    def __init__(self, problemas: list[str]):
        super().__init__(problemas)
        self.problemas = problemas


def _dec(v, onde: str) -> Decimal:
    try:
        x = round(float(v), 2)
    except (TypeError, ValueError):
        raise ImportacaoErro([f"{onde}: valor não numérico ({v!r})"]) from None
    if abs(float(v) * 100 - round(float(v) * 100)) > 1e-3:
        raise ImportacaoErro([f"{onde}: valor com mais de 2 casas ({v!r})"])
    return Decimal(str(x))


def ler_planilha(caminho: str) -> dict:
    """{'linhas': [{codigo, nome, linha, valores: {date: Decimal}, total}], 'resultado': {date: Decimal}|None,
    'saldos': {'superavit', 'resultado', 'saldo'}|None}. Célula vazia vira 0; `validar` confere o TOTAL."""
    import openpyxl
    ws = openpyxl.load_workbook(caminho, data_only=True, read_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    ih = next((i for i, r in enumerate(rows) if r and r[0] == "Classificação - Conta"), None)
    if ih is None:
        raise ImportacaoErro(["cabeçalho 'Classificação - Conta' não encontrado"])
    cab = rows[ih]
    cols = {j: date(c.year, c.month, 1) for j, c in enumerate(cab) if isinstance(c, datetime)}
    itotal = next((j for j, c in enumerate(cab) if c == "TOTAL"), None)
    if not cols or len(set(cols.values())) != len(cols):
        raise ImportacaoErro(["colunas de mês ausentes ou repetidas no cabeçalho"])

    def numeros(r, onde):
        return {m: _dec(r[j] or 0, f"{onde} {m:%Y-%m}") for j, m in cols.items() if j < len(r)}

    out = {"linhas": [], "resultado": None, "saldos": None}
    nomes, problemas = {}, []
    for i, r in enumerate(rows[ih + 1:], ih + 2):
        a, b = (r[0] if r else None), (r[1] if len(r) > 1 else None)
        a = a.strip() if isinstance(a, str) else a
        m = _CONTA.match(a) if isinstance(a, str) else None
        if isinstance(a, str) and not m and _PARECE_CONTA.search(a):
            problemas.append(f"linha {i} ({a!r}): parece conta mas o código não foi reconhecido")
        elif m:
            codigo = m.group(1)
            total = r[itotal] if itotal is not None and itotal < len(r) else None
            out["linhas"].append({
                "codigo": codigo, "nome": str(b or "").strip(), "linha": i, "valores": numeros(r, f"linha {i}"),
                "total": None if total is None else _dec(total, f"linha {i} TOTAL")})
        elif a in (3, "3"):
            out["resultado"] = numeros(r, f"linha {i}")
        elif isinstance(b, str) and b.strip() in ("SUPERAVIT ANOS ANTERIORES", "RESULTADO NO EXERCICIO") \
                or isinstance(b, str) and b.startswith("SALDO BANCARIO"):
            nomes[b.split(" - ")[0].strip()] = r
    if out["resultado"] is None:
        problemas.append("linha de resultado '3' não encontrada")
    if problemas:
        raise ImportacaoErro(problemas)
    if nomes:
        falta = {"SALDO BANCARIO", "SUPERAVIT ANOS ANTERIORES", "RESULTADO NO EXERCICIO"} - nomes.keys()
        if falta:
            raise ImportacaoErro([f"demonstrativo sem {sorted(falta)}"])
        # a planilha repete o demonstrativo por coluna; vale a última preenchida do saldo
        js = [j for j, v in enumerate(nomes["SALDO BANCARIO"]) if j in cols and isinstance(v, (int, float))]
        if not js:
            raise ImportacaoErro(["SALDO BANCARIO sem valor"])
        j = js[-1]

        def cel(nome):
            r = nomes[nome]
            return _dec(r[j] if j < len(r) else None, nome.lower())
        out["saldos"] = {"coluna": cab[j], "saldo": cel("SALDO BANCARIO"),
                         "superavit": cel("SUPERAVIT ANOS ANTERIORES"), "resultado": cel("RESULTADO NO EXERCICIO")}
    return out


def validar(planilha: dict) -> list[str]:
    """Divergências (lista vazia = íntegra): soma dos meses = TOTAL por conta, soma das contas = linha '3'
    por mês (quando existe) e superávit + resultado = saldo do demonstrativo."""
    erros = []
    for l in planilha["linhas"]:
        if l["total"] is None:
            erros.append(f"linha {l['linha']} ({l['nome']}): sem TOTAL")
        elif abs(sum(l["valores"].values()) - l["total"]) > TOLERANCIA:
            erros.append(f"linha {l['linha']} ({l['nome']}): meses somam {sum(l['valores'].values())}, TOTAL {l['total']}")
    for m, esperado in (planilha["resultado"] or {}).items():
        soma = sum(l["valores"].get(m, 0) for l in planilha["linhas"])
        if abs(soma - esperado) > TOLERANCIA:
            erros.append(f"{m:%Y-%m}: contas somam {soma}, linha '3' {esperado}")
    s = planilha["saldos"]
    if s and abs(s["superavit"] + s["resultado"] - s["saldo"]) > TOLERANCIA:
        erros.append(f"demonstrativo: {s['superavit']} + {s['resultado']} != {s['saldo']}")
    return erros


def mapear_contas(user_id: int, linhas: list[dict]) -> list[dict]:
    """Acrescenta `categoria` a cada linha. Casa pelo código contábil do catálogo; código dividido (4001)
    desempata pelo nome. Sem casamento único no plano DESTE usuário é erro, nunca "outros"."""
    plano = plano_da_conta(user_id)
    if plano is None:
        raise ImportacaoErro([f"user {user_id} não é conta de condomínio"])
    nomes_plano = {n for n, _ in plano}
    problemas, usadas = [], {}
    for l in linhas:
        cands = [c[0] for c in CATEGORIAS_CONDOMINIO if c[4] == l["codigo"]]
        if len(cands) > 1:
            nome = normalize_text(l["nome"])
            alvo = categoria_no_plano(plano, l["nome"])
            cands = [alvo] if alvo in cands else [_ALIAS_4001[k] for k in _ALIAS_4001 if normalize_text(k) == nome]
        if len(cands) != 1 or cands[0] not in nomes_plano:
            problemas.append(f"linha {l['linha']} ({l['codigo']} {l['nome']}): sem categoria única no plano")
            continue
        if cands[0] in usadas:
            problemas.append(f"linha {l['linha']} ({l['nome']}) e linha {usadas[cands[0]]} caem em '{cands[0]}'")
        usadas[cands[0]] = l["linha"]
        l["categoria"] = cands[0]
    if problemas:
        raise ImportacaoErro(problemas)
    return linhas


def planejar(linhas: list[dict]) -> list[dict]:
    """Um item por conta x mês com valor != 0, ordenado por data. A nota fica vazia (nunca texto de pessoa)."""
    itens = []
    for l in linhas:
        for m, v in l["valores"].items():
            if v == 0:
                continue
            dia = datetime(m.year, m.month, calendar.monthrange(m.year, m.month)[1], 12, tzinfo=_tz())
            itens.append({"categoria": l["categoria"], "tipo": "receita" if v < 0 else "despesa", "valor": abs(v),
                          "criado_em": dia, "chave": f"{l['categoria']}:{m:%Y-%m}"})
    return sorted(itens, key=lambda i: (i["criado_em"], i["categoria"]))


def saldo_liquido(itens: list[dict]) -> Decimal:
    return sum((i["valor"] if i["tipo"] == "receita" else -i["valor"] for i in itens), Decimal(0))


def aplicar(user_id: int, itens: list[dict], saldo_final: Decimal, forcar: bool = False) -> dict:
    """Grava `itens` numa transação só. Idempotente por (user_id, source, external_id): o que já foi importado
    é pulado. Se algo novo entrou e o saldo não termina em `saldo_final`, desfaz tudo e levanta."""
    if not is_conta_condominio(user_id):
        raise ImportacaoErro([f"user {user_id} não é conta de condomínio"])
    if not itens:
        return {"gravados": 0, "ja_importados": 0, "saldo": db.get_balance(user_id)}
    saldo_final = Decimal(saldo_final)
    with db.get_conn() as conn, conn.cursor() as cur:
        ensure_user_tx(cur, user_id)
        cur.execute("select balance from accounts where user_id=%s for update", (user_id,))
        cur.execute("select external_id, tipo, valor from launches where user_id=%s and source=%s", (user_id, SOURCE))
        feitos = {r["external_id"]: (r["tipo"], Decimal(str(r["valor"]))) for r in cur.fetchall()}
        diverge = [f"{i['chave']}: gravado {feitos[i['chave']]}, planilha {(i['tipo'], i['valor'])}"
                   for i in itens if i["chave"] in feitos and feitos[i["chave"]] != (i["tipo"], i["valor"])]
        # o que já foi importado e sumiu da planilha (valor virou zero ou vazio) também diverge: nunca fica o antigo
        planejadas = {i["chave"] for i in itens}
        diverge += [f"{k}: gravado {v}, planilha zero ou ausente" for k, v in sorted(feitos.items()) if k not in planejadas]
        if diverge:
            conn.rollback()
            raise ImportacaoErro(["já importado com valor diferente (nada foi alterado)", *diverge])
        novos = [i for i in itens if i["chave"] not in feitos]
        if novos and not forcar:
            cur.execute(
                "select count(*) n from launches where user_id=%s and source<>%s and criado_em >= %s and criado_em < %s",
                (user_id, SOURCE, min(i["criado_em"] for i in novos).replace(day=1, hour=0, minute=0),
                 (max(i["criado_em"] for i in novos).replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)))
            if cur.fetchone()["n"]:
                conn.rollback()
                raise ImportacaoErro(["já há lançamento real no período; use --forcar para importar assim mesmo"])
        for i in novos:
            lid, _seq, _bal = add_launch_and_update_balance(
                user_id, i["tipo"], i["valor"], None, None, i["categoria"], i["criado_em"], False, cur=cur)
            cur.execute("update launches set source=%s, external_id=%s where id=%s and user_id=%s",
                        (SOURCE, i["chave"], lid, user_id))
        cur.execute("select balance from accounts where user_id=%s", (user_id,))
        saldo = cur.fetchone()["balance"]
        if novos and saldo != saldo_final:
            conn.rollback()
            raise ImportacaoErro([f"saldo final seria {saldo}, esperado {saldo_final}; nada foi gravado"])
        conn.commit()
    return {"gravados": len(novos), "ja_importados": len(itens) - len(novos), "saldo": saldo}


def avisos(user_id: int, itens: list[dict]) -> list[str]:
    """Não bloqueiam: o plano da conta corta o histórico; lançamento com data futura."""
    from core.services.plan_service import history_earliest_date
    if not itens:
        return []
    out = []
    corte = history_earliest_date(user_id)
    primeiro = min(i["criado_em"] for i in itens).date()
    if corte and corte > primeiro:
        out.append(f"o plano da conta só mostra histórico a partir de {corte}; o import começa em {primeiro}")
    if max(i["criado_em"] for i in itens) > datetime.now(_tz()):
        out.append("o último mês importado é o mês corrente: há lançamento com data futura (fim do mês)")
    return out
