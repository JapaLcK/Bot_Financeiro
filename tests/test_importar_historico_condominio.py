"""PR 4a da conta de condomínio: importa o histórico mensal da planilha da administradora. Banco real,
fixture xlsx pequena gerada aqui (a planilha real é dado de cliente e não entra no repositório)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import openpyxl
import pytest

import db
from conftest import _cleanup_user
from core.services import importar_historico_condominio as imp
from scripts.ativar_conta_condominio import ativar
from scripts.importar_historico_condominio import main

MESES = [datetime(2026, 1, 1), datetime(2026, 2, 1), datetime(2026, 3, 1)]
# (classificação, nome, valores por mês). Receita negativa, despesa positiva; None = célula vazia.
CONTAS = [
    ("3.10.01.01.1 - 4001", "MENSALIDADES-CONDOMINIOS", [-1000, -1000, -1000]),
    ("3.10.01.01.1 - 4001", "RECEB. AGUA - CONDOMINIOS", [-100, None, -100]),
    ("3.10.01.01.1 - 4001", "AMORTIZ ANTECIP. DE RECEITAS", [0, 0, 70]),
    ("3.13.01.02.1 - 3185", "UTILIDADES (ENERGIA ELETRICA)", [300, 300, 300]),
]
LIQUIDO = Decimal("2230")  # -(soma da planilha)
ABERTURA = Decimal("1000")
FINAL = ABERTURA + LIQUIDO


def _xlsx(tmp_path, contas=CONTAS, total_extra=0):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["264", "CONDOMINIO"])
    ws.append([])
    ws.append([])
    ws.append(["Classificação - Conta", "Nome da Conta", *MESES, "TOTAL"])
    ws.append([])
    ws.append(["3", "RESULTADO DO PERIODO", *[sum(c[2][i] or 0 for c in contas) for i in range(3)], None])
    ws.append(["3.13.01.01", "SUBTOTAL", 1, 2, 3, None])  # grupo: ignorado
    ws.append(["Ç"])  # linha lixo
    for i, (cl, nome, v) in enumerate(contas):
        ws.append([cl, nome, *v, sum(x or 0 for x in v) + (total_extra if i == 0 else 0)])
    ws.append([None, "DEMONSTRATIVO DOS SALDOS"])
    ws.append([None, "SUPERAVIT ANOS ANTERIORES", None, None, 2000.5])
    ws.append([None, "RESULTADO NO EXERCICIO", None, None, 1230])
    ws.append([None, "SALDO BANCARIO - EM 31.03.2026", None, None, 3230.5])
    p = tmp_path / "r.xlsx"
    wb.save(p)
    return str(p)


def _q(sql, params=()):
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall() if cur.description else None
        conn.commit()
    return rows


def _estado(uid):
    return (_q("select count(*) n from launches where user_id=%s", (uid,))[0]["n"], db.get_balance(uid))


def _novo(condominio=True, saldo=ABERTURA):
    uid = int(uuid.uuid4().int % 10_000_000_000)
    db.ensure_user(uid)
    if condominio:
        ativar(uid)
    _q("update accounts set balance=%s where user_id=%s", (saldo, uid))
    return uid


@pytest.fixture()
def condo():
    uid = _novo()
    yield uid
    _cleanup_user(uid)


@pytest.fixture()
def pessoal():
    uid = _novo(condominio=False)
    yield uid
    _cleanup_user(uid)


def _plano(uid, caminho):
    pl = imp.ler_planilha(caminho)
    return imp.planejar(imp.mapear_contas(uid, pl["linhas"])), pl


def test_leitura_ignora_grupo_e_lixo_e_casa_as_4001(condo, tmp_path):
    pl = imp.ler_planilha(_xlsx(tmp_path))
    assert [l["codigo"] for l in pl["linhas"]] == ["4001", "4001", "4001", "3185"]
    assert imp.validar(pl) == []
    assert pl["saldos"]["saldo"] == Decimal("3230.5")
    cats = [l["categoria"] for l in imp.mapear_contas(condo, pl["linhas"])]
    assert cats == ["mensalidades", "receb. rateio", "amortiz. antecip. de receitas", "energia elétrica"]


def test_aplica_sinal_data_e_saldo_final(condo, tmp_path):
    itens, _ = _plano(condo, _xlsx(tmp_path))
    assert imp.saldo_liquido(itens) == LIQUIDO
    r = imp.aplicar(condo, itens, FINAL)
    assert r["gravados"] == 9 and r["saldo"] == FINAL and db.get_balance(condo) == FINAL
    rows = {(x["categoria"], x["criado_em"].month): x for x in _q(
        "select categoria, tipo, valor, nota, criado_em, source from launches where user_id=%s", (condo,))}
    assert rows[("amortiz. antecip. de receitas", 3)]["tipo"] == "despesa"  # positiva na planilha
    assert rows[("amortiz. antecip. de receitas", 3)]["valor"] == 70
    assert rows[("mensalidades", 1)]["tipo"] == "receita"
    assert ("receb. rateio", 2) not in rows  # célula vazia = 0 = sem lançamento
    x = rows[("energia elétrica", 2)]
    assert (x["criado_em"].day, x["criado_em"].hour, x["nota"], x["source"]) == (28, 12, None, imp.SOURCE)


def test_idempotente_e_isolado(condo, tmp_path):
    outro = _novo(saldo=Decimal("77"))
    try:
        itens, _ = _plano(condo, _xlsx(tmp_path))
        antes_outro = _estado(outro)
        imp.aplicar(condo, itens, FINAL)
        depois = _estado(condo)
        r = imp.aplicar(condo, itens, FINAL)
        assert r["gravados"] == 0 and r["ja_importados"] == 9
        assert _estado(condo) == depois
        assert _estado(outro) == antes_outro
    finally:
        _cleanup_user(outro)


def test_total_divergente_nao_grava_nada(condo, tmp_path):
    arq = _xlsx(tmp_path, total_extra=5)
    assert any("TOTAL" in e for e in imp.validar(imp.ler_planilha(arq)))
    antes = _estado(condo)
    with pytest.raises(SystemExit):
        main(["--user-id", str(condo), "--arquivo", arq, "--aplicar"])
    assert _estado(condo) == antes


def test_saldo_errado_faz_rollback(condo, tmp_path):
    itens, _ = _plano(condo, _xlsx(tmp_path))
    antes = _estado(condo)
    with pytest.raises(imp.ImportacaoErro, match="saldo final"):
        imp.aplicar(condo, itens, FINAL + 1)
    assert _estado(condo) == antes == (0, ABERTURA)


def test_conta_pessoal_recusada(pessoal, tmp_path):
    pl = imp.ler_planilha(_xlsx(tmp_path))
    with pytest.raises(imp.ImportacaoErro):
        imp.mapear_contas(pessoal, pl["linhas"])
    itens = [{"categoria": "mensalidades", "tipo": "receita", "valor": Decimal(1),
              "criado_em": datetime(2026, 1, 31, 12), "chave": "x"}]
    with pytest.raises(imp.ImportacaoErro):
        imp.aplicar(pessoal, itens, ABERTURA + 1)
    assert _estado(pessoal) == (0, ABERTURA)


def test_codigo_desconhecido_recusado(condo, tmp_path):
    arq = _xlsx(tmp_path, CONTAS + [("3.13.01.02.1 - 9999", "CONTA NOVA", [1, 1, 1])])
    with pytest.raises(imp.ImportacaoErro, match="9999"):
        imp.mapear_contas(condo, imp.ler_planilha(arq)["linhas"])


def test_lancamento_real_no_periodo_exige_forcar(condo, tmp_path):
    itens, _ = _plano(condo, _xlsx(tmp_path))
    db.add_launch_and_update_balance(condo, "despesa", 10, None, "real", "outros",
                                     datetime(2026, 2, 10, 9, tzinfo=itens[0]["criado_em"].tzinfo))
    antes = _estado(condo)
    with pytest.raises(imp.ImportacaoErro, match="forcar"):
        imp.aplicar(condo, itens, FINAL - 10)
    assert _estado(condo) == antes
    assert imp.aplicar(condo, itens, FINAL - 10, forcar=True)["gravados"] == 9


# ---- rodada de correções do Tester ----
def _edita(arq, fn):
    wb = openpyxl.load_workbook(arq)
    fn(wb.active)
    wb.save(arq)
    return arq


def _linha(ws, nome):
    return next(r for r in ws.iter_rows() if r[1].value == nome or r[0].value == nome)


def test_conta_sem_codigo_parseavel_e_erro(tmp_path):
    for ruim in ("3.13.01.02.1", "3.13.01.02.1 3185", "3.13.01.02.1 - ABC"):
        arq = _edita(_xlsx(tmp_path), lambda ws, r=ruim: _linha(ws, "UTILIDADES (ENERGIA ELETRICA)")[0].__setattr__("value", r))
        with pytest.raises(imp.ImportacaoErro, match="parece conta"):
            imp.ler_planilha(arq)


def test_hifen_sem_espacos_e_aceito_e_grupo_segue_ignorado(tmp_path):
    arq = _edita(_xlsx(tmp_path), lambda ws: _linha(ws, "UTILIDADES (ENERGIA ELETRICA)")[0].__setattr__("value", "3.13.01.02.1-3185"))
    assert [l["codigo"] for l in imp.ler_planilha(arq)["linhas"]] == ["4001", "4001", "4001", "3185"]


def test_linha_resultado_numero_conta_e_ausente_e_erro(tmp_path):
    arq = _edita(_xlsx(tmp_path), lambda ws: _linha(ws, "RESULTADO DO PERIODO")[0].__setattr__("value", 3))
    assert imp.ler_planilha(arq)["resultado"] is not None
    # conferência viva com a linha 3 numérica: conta alterada sem mexer no TOTAL nem na linha 3
    def quebra(ws):
        r = _linha(ws, "UTILIDADES (ENERGIA ELETRICA)")
        r[2].value, r[5].value = 301, 301 + 300 + 300  # TOTAL acompanha, linha 3 não
    arq = _edita(arq, quebra)
    assert any("linha '3'" in e for e in imp.validar(imp.ler_planilha(arq)))
    arq2 = _edita(_xlsx(tmp_path), lambda ws: ws.delete_rows(_linha(ws, "RESULTADO DO PERIODO")[0].row))
    with pytest.raises(imp.ImportacaoErro, match="resultado"):
        imp.ler_planilha(arq2)


def test_decimal_de_float_do_openpyxl(tmp_path):
    arq = _edita(_xlsx(tmp_path), lambda ws: _linha(ws, "UTILIDADES (ENERGIA ELETRICA)")[2].__setattr__("value", 0.1 + 0.2))
    assert imp.ler_planilha(arq)["linhas"][3]["valores"][datetime(2026, 1, 1).date()] == Decimal("0.3")


def test_mais_de_duas_casas_e_texto_em_celula_numerica(tmp_path):
    with pytest.raises(imp.ImportacaoErro, match="casas"):
        imp.ler_planilha(_edita(_xlsx(tmp_path), lambda ws: _linha(ws, "UTILIDADES (ENERGIA ELETRICA)")[2].__setattr__("value", 10.005)))
    with pytest.raises(imp.ImportacaoErro, match="não numérico"):
        imp.ler_planilha(_edita(_xlsx(tmp_path), lambda ws: _linha(ws, "UTILIDADES (ENERGIA ELETRICA)")[2].__setattr__("value", "abc")))


def test_demonstrativo_incompleto_vira_erro(tmp_path):
    with pytest.raises(imp.ImportacaoErro, match="SALDO BANCARIO"):
        imp.ler_planilha(_edita(_xlsx(tmp_path), lambda ws: ws.delete_rows(_linha(ws, "SALDO BANCARIO - EM 31.03.2026")[0].row)))
    with pytest.raises(imp.ImportacaoErro, match="sem valor"):
        imp.ler_planilha(_edita(_xlsx(tmp_path), lambda ws: _linha(ws, "SALDO BANCARIO - EM 31.03.2026")[4].__setattr__("value", None)))
    with pytest.raises(imp.ImportacaoErro, match="superavit"):
        imp.ler_planilha(_edita(_xlsx(tmp_path), lambda ws: _linha(ws, "SUPERAVIT ANOS ANTERIORES")[4].__setattr__("value", None)))


def test_duas_linhas_na_mesma_categoria_recusadas(condo, tmp_path):
    arq = _xlsx(tmp_path, CONTAS + [("3.10.01.01.1 - 4001", "MENSALIDADES-CONDOMINIOS", [-1, -1, -1])])
    with pytest.raises(imp.ImportacaoErro, match="caem em"):
        imp.mapear_contas(condo, imp.ler_planilha(arq)["linhas"])


def test_reexecucao_com_valor_diferente_recusada(condo, tmp_path):
    itens, _ = _plano(condo, _xlsx(tmp_path))
    imp.aplicar(condo, itens, FINAL)
    antes = _estado(condo)
    itens2 = [dict(i, valor=i["valor"] + 1) if i["chave"] == itens[0]["chave"] else i for i in itens]
    with pytest.raises(imp.ImportacaoErro, match="valor diferente") as e:
        imp.aplicar(condo, itens2, FINAL)
    assert itens[0]["chave"] in e.value.problemas[1]
    assert _estado(condo) == antes


def test_reexecucao_com_valor_que_virou_zero_recusada(condo, tmp_path):
    """Codex #1643: valor já importado que vira zero/vazio na planilha corrigida não pode passar em silêncio."""
    itens, _ = _plano(condo, _xlsx(tmp_path))
    imp.aplicar(condo, itens, FINAL)
    antes = _estado(condo)
    with pytest.raises(imp.ImportacaoErro, match="valor diferente") as e:
        imp.aplicar(condo, itens[1:], FINAL)
    assert any(itens[0]["chave"] in p and "zero ou ausente" in p for p in e.value.problemas)
    assert _estado(condo) == antes
    assert imp.aplicar(condo, itens, FINAL)["gravados"] == 0  # positivo: a mesma planilha segue passando


def test_idempotencia_filtra_por_usuario(condo, tmp_path):
    outro = _novo()
    try:
        itens, _ = _plano(condo, _xlsx(tmp_path))
        imp.aplicar(condo, itens, FINAL)
        assert imp.aplicar(outro, itens, FINAL)["gravados"] == 9
        assert _estado(outro) == (9, FINAL)
    finally:
        _cleanup_user(outro)


def test_lancamento_real_em_23h59_do_ultimo_dia_exige_forcar(condo, tmp_path):
    itens, _ = _plano(condo, _xlsx(tmp_path))
    db.add_launch_and_update_balance(condo, "despesa", 10, None, "real", "outros",
                                     datetime(2026, 3, 31, 23, 59, 30, tzinfo=itens[0]["criado_em"].tzinfo))
    with pytest.raises(imp.ImportacaoErro, match="forcar"):
        imp.aplicar(condo, itens, FINAL - 10)


def test_avisos_plano_corta_e_data_futura(condo, monkeypatch, tmp_path):
    itens, _ = _plano(condo, _xlsx(tmp_path))
    monkeypatch.setattr("core.services.plan_service.history_earliest_date", lambda uid, now=None: datetime(2026, 2, 1).date())
    assert any("plano" in a for a in imp.avisos(condo, itens))
    monkeypatch.setattr("core.services.plan_service.history_earliest_date", lambda uid, now=None: None)
    assert not any("futura" in a for a in imp.avisos(condo, itens[:1]))
    futuro = dict(itens[0], criado_em=datetime.now(itens[0]["criado_em"].tzinfo) + timedelta(days=3))
    assert any("futura" in a for a in imp.avisos(condo, [futuro]))
