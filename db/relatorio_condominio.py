"""db/relatorio_condominio.py: relatório gerencial do condomínio: matriz categoria x mês (PR 4b).

Mesma regra de mês do `resumo_do_mes` (`db/resumo_mes.py`): lançamentos NÃO internos por `criado_em` + compras de
cartão pelo `period_end` da fatura, as MESMAS pernas e os mesmos parâmetros de `TOTAIS_SQL` (§0.7). Por isso
`resultado[mês]` = `entrou - saiu` do resumo daquele mês: nada some, o que não casa com uma conta do plano vai para
"Sem categoria/Outros" (despesa em `outras`, receita em `receitas`).

Janela do plano (`history_earliest_date`): mês inteiro antes do corte sai em `indisponiveis` (sem número, saldo
None); o mês que o corte atravessa soma só a partir dele; qualquer corte põe `inicio_do_historico` em `motivos`.

`saldo[mês]` = saldo atual da carteira (`accounts.balance`) menos o efeito (`efeitos.delta_conta`) dos lançamentos
dos meses seguintes. Limite: é a carteira do Piggy; saldo de conta bancária do Open Finance não tem histórico aqui.
"""
from datetime import date
from decimal import Decimal

from .categorias_condominio import _CONTAS, GRUPOS_CONDOMINIO
from .connection import CAT_VAZIA_LABEL, TIPO_CANON_SQL, cat_key, cat_key_sql, get_conn
from .resumo_mes import MES_CARTAO_SQL, MES_LANCAMENTOS_SQL, totais_params

SEM_CATEGORIA = "Sem categoria/Outros"
ROTULOS = {"receitas": "Receitas", "pessoal": "Pessoal", "funcionais": "Despesas funcionais",
           "manutencao": "Manutenção", "tributarias": "Tributárias", "outras": "Outras"}
_CODIGO = {cat_key(n): c for n, _, _, c in _CONTAS}
_ORDEM = {cat_key(n): i for i, (n, *_) in enumerate(_CONTAS)}

_CELULAS_SQL = f"""
    select mes, tipo, {cat_key_sql("categoria")} as chave, sum(valor) as total
      from (select date_trunc('month', criado_em)::date as mes, {TIPO_CANON_SQL} as tipo, valor,
                   coalesce(nullif(categoria, ''), '{CAT_VAZIA_LABEL}') as categoria
              from launches
             where {MES_LANCAMENTOS_SQL} and is_internal_movement = false
            union all
            select date_trunc('month', b.period_end)::date, 'despesa', ct.valor,
                   coalesce(nullif(ct.categoria, ''), '{CAT_VAZIA_LABEL}')
              from {MES_CARTAO_SQL}) x
     group by 1, 2, 3
"""
_SALDO_SQL = """
    select date_trunc('month', criado_em)::date as mes,
           sum(coalesce((efeitos ->> 'delta_conta')::numeric, 0)) as delta
      from launches where user_id = %s and criado_em >= %s group by 1
"""


def _meses(de: date, ate: date) -> list[date]:
    m, fim, saida = de.replace(day=1), ate.replace(day=1), []
    while m <= fim:
        saida.append(m)
        m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    return saida


def matriz(user_id: int, de: date, ate: date) -> dict:
    meses = _meses(de, ate)
    n, ate_excl = len(meses), date(meses[-1].year + (meses[-1].month == 12), meses[-1].month % 12 + 1, 1)
    from core.services.plan_service import history_earliest_date
    from utils_date import now_tz

    corte = history_earliest_date(user_id, now_tz())  # a janela do plano, como `resumo_do_mes`
    inicio = max(meses[0], corte) if corte else meses[0]
    indisp = [m for m in meses if corte and date(m.year + (m.month == 12), m.month % 12 + 1, 1) <= corte]
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("set transaction isolation level repeatable read, read only")
        cur.execute(_CELULAS_SQL, totais_params(user_id, inicio, ate_excl))
        celulas = cur.fetchall()
        cur.execute("select name, grupo, is_archived from user_categories where user_id = %s and grupo is not null",
                    (user_id,))
        plano = [(r["name"], r["grupo"], r["is_archived"]) for r in cur.fetchall()]
        cur.execute("select balance from accounts where user_id = %s", (user_id,))
        row = cur.fetchone()
        saldo_atual = row["balance"] if row else Decimal(0)
        cur.execute(_SALDO_SQL, (user_id, meses[0]))
        deltas = {r["mes"]: r["delta"] for r in cur.fetchall()}
        conn.rollback()

    # linhas: (grupo, chave) -> {"categoria", "codigo", "valores"}; só as não arquivadas ou com valor aparecem
    linhas = {(g, cat_key(nome)): {"categoria": nome, "codigo": _CODIGO.get(cat_key(nome)), "arquivada": arq,
                                   "valores": [Decimal(0)] * n}
              for nome, g, arq in plano if g in GRUPOS_CONDOMINIO}
    do_plano = {k: g for g, k in linhas}
    for r in celulas:
        receita = r["tipo"] == "receita"
        g = do_plano.get(r["chave"])
        if g is None or (g == "receitas") != receita:  # fora do plano, ou sinal contrário ao do grupo: nunca some
            g, k, nome = ("receitas" if receita else "outras"), SEM_CATEGORIA, SEM_CATEGORIA
            linhas.setdefault((g, k), {"categoria": nome, "codigo": None, "arquivada": False, "valores": [Decimal(0)] * n})
        else:
            k = r["chave"]
        linhas[(g, k)]["valores"][meses.index(r["mes"])] += r["total"]

    grupos = []
    for g in GRUPOS_CONDOMINIO:
        contas = [{"categoria": v["categoria"], "codigo": v["codigo"], "valores": v["valores"], "total": sum(v["valores"], Decimal(0))}
                  for (gg, k), v in sorted(linhas.items(), key=lambda kv: (_ORDEM.get(kv[0][1], 999), kv[0][1] == SEM_CATEGORIA, kv[0][1]))
                  if gg == g and (not v["arquivada"] or any(v["valores"]))]
        sub = [sum((c["valores"][i] for c in contas), Decimal(0)) for i in range(n)]
        grupos.append({"grupo": g, "rotulo": ROTULOS[g], "contas": contas, "subtotal": sub, "total": sum(sub, Decimal(0))})

    receitas = grupos[0]["subtotal"]
    despesas = [sum((g["subtotal"][i] for g in grupos[1:]), Decimal(0)) for i in range(n)]
    resultado = [r - d for r, d in zip(receitas, despesas)]
    saldo = [None if mes in indisp else saldo_atual - sum((d for m, d in deltas.items() if m > mes), Decimal(0))
             for mes in meses]
    return {"meses": [m.strftime("%Y-%m") for m in meses], "grupos": grupos, "resultado": resultado,
            "resultado_total": sum(resultado, Decimal(0)), "saldo": saldo,
            "indisponiveis": [m.strftime("%Y-%m") for m in indisp],  # inteiros antes do corte: sem número
            "motivos": ["inicio_do_historico"] if corte and corte > meses[0] else []}
