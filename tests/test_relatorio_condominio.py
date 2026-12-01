"""PR 4b: relatório gerencial do condomínio (matriz categoria x mês). Banco real.

O resultado de cada mês tem de fechar com `resumo_do_mes` (mesma regra de mês, interno fora, cartão pela fatura);
o saldo do último mês é o da conta; o leitor lê, mas categoria renomeada sai "Oculto"."""
import io
from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api.nativo.app as nativo
import db
import frontend.finance_bot_websocket_custom as dashboard
from _apoio_auth_app import sessao_de
from _apoio_leitura import leitor_de
from conftest import promote_to_pro
from db import relatorio_condominio as rel
from db.cards import add_credit_purchase, create_card
from db.resumo_mes import resumo_do_mes
from scripts.ativar_conta_condominio import ativar
from utils_date import _tz

HOJE = date.today()


def _mes_atras(n: int) -> date:
    t = HOJE.year * 12 + HOJE.month - 1 - n
    return date(t // 12, t % 12 + 1, 1)


def _em(m: date, dia: int = 10) -> datetime:
    return datetime(m.year, m.month, dia, 12, tzinfo=_tz())


def _lanca(uid, tipo, valor, cat, m, **kw):
    db.add_launch_and_update_balance(uid, tipo, valor, "x", "nota", cat, criado_em=_em(m), **kw)


def _mundo(uid):
    ativar(uid)
    m0, m1, m2 = _mes_atras(0), _mes_atras(1), _mes_atras(2)
    _lanca(uid, "receita", 1000, "mensalidades", m2)
    _lanca(uid, "receita", 1200, "mensalidades", m1)
    _lanca(uid, "receita", 300, "receb. rateio", m1)
    _lanca(uid, "despesa", 400, "salários", m2)
    _lanca(uid, "despesa", 150, "água", m1)
    _lanca(uid, "despesa", 50, "energia elétrica", m1)
    _lanca(uid, "despesa", 70, "tarifas bancárias", m0)
    _lanca(uid, "despesa", 999, "salários", m1, is_internal_movement=True)  # interno: fora do relatório
    _lanca(uid, "despesa", 33, "categoria que ninguém conhece", m1)  # fora do plano: não some
    _lanca(uid, "receita", 20, "categoria que ninguém conhece", m1)
    card = create_card(uid, "Cartão do condomínio", 5, 15)
    add_credit_purchase(uid, card, 80.0, "água", "cartão", HOJE)
    return m2, m1, m0


def _linha(dados, grupo, nome):
    g = next(x for x in dados["grupos"] if x["grupo"] == grupo)
    return next(c for c in g["contas"] if c["categoria"] == nome)


def test_matriz_fecha_com_o_resumo_do_mes(user_id):
    promote_to_pro(user_id, plan="pro_max")  # sem plano a janela de histórico corta os meses antigos do resumo
    m2, m1, m0 = _mundo(user_id)
    d = rel.matriz(user_id, m2, m0)
    assert d["meses"] == [m.strftime("%Y-%m") for m in (m2, m1, m0)]
    assert [g["grupo"] for g in d["grupos"]] == list(rel.GRUPOS_CONDOMINIO)
    assert _linha(d, "receitas", "mensalidades")["valores"][:2] == [1000, 1200]
    assert _linha(d, "receitas", "mensalidades")["total"] == 2200
    assert _linha(d, "pessoal", "salários")["valores"][:2] == [400, 0]  # o interno de 999 não entra
    assert _linha(d, "funcionais", "água")["codigo"] == "3184"
    assert _linha(d, "funcionais", "água")["valores"][1] == 150
    rec = next(g for g in d["grupos"] if g["grupo"] == "receitas")
    assert rec["subtotal"][:2] == [1000, 1520]  # 1200 + 300 + 20 (receita fora do plano, na linha "Sem categoria/Outros")
    assert _linha(d, "receitas", rel.SEM_CATEGORIA)["valores"][1] == 20
    assert _linha(d, "outras", rel.SEM_CATEGORIA)["valores"][1] == 33
    assert _linha(d, "outras", "tarifas bancárias")["valores"][2] == 70
    for i, m in enumerate((m2, m1, m0)):
        r = resumo_do_mes(user_id, m.year, m.month)
        assert d["resultado"][i] == r["entrou"] - r["saiu"], m
    assert sum(g["subtotal"][1] for g in d["grupos"][1:]) == Decimal(150 + 50 + 33) + (80 if _compra_no_mes(user_id, m1) else 0)


def _compra_no_mes(uid, m):
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute("select count(*) n from credit_transactions ct join credit_bills b on b.id = ct.bill_id "
                    "where ct.user_id = %s and date_trunc('month', b.period_end)::date = %s", (uid, m))
        return cur.fetchone()["n"] > 0


def test_saldo_do_ultimo_mes_e_o_da_conta(user_id):
    promote_to_pro(user_id, plan="pro_max")  # sem plano o saldo dos meses cortados sai None
    m2, m1, m0 = _mundo(user_id)
    d = rel.matriz(user_id, m2, m0)
    assert d["saldo"][-1] == db.get_balance(user_id)
    # fim de m1 = saldo atual menos o que se moveu em m0 (a tarifa de 70)
    assert d["saldo"][1] == db.get_balance(user_id) + 70
    assert d["saldo"][0] == d["saldo"][1] - (1200 + 300 + 20 - 150 - 50 - 999 - 33)  # o interno MOVE o saldo, só não é gasto


def test_isolamento_entre_usuarios(user_id):
    m2, m1, m0 = _mundo(user_id)
    outro = (user_id + 7) % 10_000_000_000 or 5
    db.ensure_user(outro)
    try:
        ativar(outro)
        _lanca(outro, "despesa", 7777, "salários", m0)
        assert _linha(rel.matriz(outro, m0, m0), "pessoal", "salários")["valores"] == [7777]  # controle negativo: a query o enxerga
        meu = rel.matriz(user_id, m0, m0)
        assert _linha(meu, "pessoal", "salários")["valores"] == [0]
        assert meu["saldo"][-1] == db.get_balance(user_id) != db.get_balance(outro)
    finally:
        from conftest import _cleanup_user
        _cleanup_user(outro)


def test_plano_de_historico_limitado_nao_ve_o_mes_antigo(user_id):
    """Codex: o relatório não aplicava o corte do plano e divergia do /resumo-do-mes. Plano ilimitado (controle positivo) vê tudo."""
    from core.services.plan_service import history_earliest_date
    from utils_date import now_tz

    m2, m1, m0 = _mundo(user_id)
    corte = history_earliest_date(user_id, now_tz())
    assert corte and corte >= m1, "o plano de teste tem de cortar m2 inteiro"
    d = rel.matriz(user_id, m2, m0)
    assert d["indisponiveis"][0] == m2.strftime("%Y-%m") and d["motivos"] == ["inicio_do_historico"]
    assert d["saldo"][0] is None
    assert _linha(d, "receitas", "mensalidades")["valores"][0] == 0  # o lançamento de m2 (1000) não aparece
    assert d["resultado"][0] == 0
    assert resumo_do_mes(user_id, m2.year, m2.month)["entrou"] == 0  # o mesmo que o resumo diz
    promote_to_pro(user_id, plan="pro_max")
    d = rel.matriz(user_id, m2, m0)
    assert d["indisponiveis"] == [] and d["motivos"] == [] and None not in d["saldo"]
    assert _linha(d, "receitas", "mensalidades")["valores"][0] == 1000


def test_janela_de_um_mes_so(user_id):
    m2, m1, m0 = _mundo(user_id)
    d = rel.matriz(user_id, m1, m1)
    assert len(d["meses"]) == 1 and len(d["resultado"]) == 1 and len(d["saldo"]) == 1


# ---- API ----

@pytest.fixture
def mundo(monkeypatch, user_id):
    promote_to_pro(user_id, plan="pro_max")
    _mundo(user_id)  # antes da chave v2: com ela o cartão manual é recusado
    monkeypatch.setenv("DASHBOARD_V2_BETA_USER_IDS", str(user_id))
    monkeypatch.setattr(nativo, "exigir_onboarding", lambda uid: None)
    return {"uid": user_id, "c": TestClient(dashboard.app), "dono": {"Authorization": f"Bearer {sessao_de(user_id)['access']}"},
            "leitor": leitor_de(user_id)["bearer"]}


@pytest.mark.parametrize("ns", ["v2", "app"])
def test_rota_json_do_dono(mundo, ns):
    r = mundo["c"].get(f"/api/{ns}/relatorio-condominio", headers=mundo["dono"])
    assert r.status_code == 200, r.text
    j = r.json()
    assert len(j["meses"]) == 12 and j["meses"][-1] == HOJE.strftime("%Y-%m")  # padrão: 12 meses até o corrente
    assert isinstance(j["resultado"][0], str) and isinstance(j["saldo"][-1], str)  # dinheiro como texto
    assert j["saldo"][-1] == str(db.get_balance(mundo["uid"]))


def test_conta_pessoal_e_404(monkeypatch, user_id):
    promote_to_pro(user_id, plan="pro_max")
    monkeypatch.setenv("DASHBOARD_V2_BETA_USER_IDS", str(user_id))
    h = {"Authorization": f"Bearer {sessao_de(user_id)['access']}"}
    c = TestClient(dashboard.app)
    for rota in ("relatorio-condominio", "relatorio-condominio.xlsx"):
        r = c.get(f"/api/v2/{rota}", headers=h)
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert c.get("/api/v2/me", headers=h).json()["conta_condominio"] is False


def test_me_diz_se_a_conta_e_condominio(mundo):
    assert mundo["c"].get("/api/v2/me", headers=mundo["dono"]).json()["conta_condominio"] is True
    assert mundo["c"].get("/api/v2/me", headers=mundo["leitor"]).json()["conta_condominio"] is True


@pytest.mark.parametrize("q", ["de=2020-01&ate=2026-11", f"de={_mes_atras(1):%Y-%m}&ate={_mes_atras(3):%Y-%m}",
                               "ate=2999-01", "de=2026-13"])
def test_janela_invalida_e_422(mundo, q):
    r = mundo["c"].get(f"/api/v2/relatorio-condominio?{q}", headers=mundo["dono"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


def test_janela_de_60_meses_passa(mundo):
    r = mundo["c"].get(f"/api/v2/relatorio-condominio?de={_mes_atras(59):%Y-%m}", headers=mundo["dono"])
    assert r.status_code == 200 and len(r.json()["meses"]) == 60


def _renomeia(uid, de, para):
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute("update user_categories set name=%s where user_id=%s and name=%s", (para, uid, de))
        cur.execute("update launches set categoria=%s where user_id=%s and categoria=%s", (para, uid, de))
        conn.commit()


def test_leitor_le_mas_nome_proprio_sai_oculto(mundo):
    _renomeia(mundo["uid"], "água", "Maria faxineira")
    url = "/api/v2/relatorio-condominio"
    dono = mundo["c"].get(url, headers=mundo["dono"])
    leitor = mundo["c"].get(url, headers=mundo["leitor"])
    assert dono.status_code == leitor.status_code == 200
    assert "Maria faxineira" in dono.text  # controle positivo: o dono vê o nome
    assert "Maria" not in leitor.text and "Oculto" in leitor.text
    assert "energia elétrica" in leitor.text  # nome do plano original segue visível
    # o xlsx do leitor também
    x = mundo["c"].get(url + ".xlsx", headers=mundo["leitor"])
    assert x.status_code == 200 and b"Maria" not in _celulas(x.content).encode()
    assert "Maria faxineira" in _celulas(mundo["c"].get(url + ".xlsx", headers=mundo["dono"]).content)


def _celulas(conteudo: bytes) -> str:
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(conteudo)).active
    return "\n".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)


def test_xlsx_abre_e_o_total_bate_com_o_json(mundo):
    q = f"?de={_mes_atras(2):%Y-%m}&ate={_mes_atras(0):%Y-%m}"
    j = mundo["c"].get("/api/v2/relatorio-condominio" + q, headers=mundo["dono"]).json()
    r = mundo["c"].get("/api/v2/relatorio-condominio.xlsx" + q, headers=mundo["dono"])
    assert r.status_code == 200
    assert r.headers["content-disposition"].startswith('attachment; filename="relatorio-condominio-')
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(r.content)).active
    linhas = {row[1].value: row for row in ws.iter_rows(min_row=2)}
    rec = next(g for g in j["grupos"] if g["grupo"] == "receitas")
    assert Decimal(str(linhas["Subtotal Receitas"][-1].value)) == Decimal(rec["total"])
    assert Decimal(str(linhas["Resultado (receitas - despesas)"][-1].value)) == Decimal(j["resultado_total"])
    assert Decimal(str(linhas["Saldo ao fim do mês"][-1].value)) == Decimal(j["saldo"][-1])
    assert ws.cell(row=1, column=3).value == _mes_atras(2).strftime("%m/%Y")


def test_xlsx_com_caractere_de_controle_no_nome_da_categoria(mundo):
    """Tester do 4b: nome do plano com \\x01 derrubava o .xlsx com 500 (IllegalCharacterError)."""
    uid = mundo["uid"]
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute("insert into user_categories (user_id, name, grupo) values (%s, %s, 'outras')", (uid, "ab\x01cd"))
        conn.commit()
    _lanca(uid, "despesa", 7, "ab\x01cd", _mes_atras(0))
    q = f"?de={_mes_atras(0):%Y-%m}&ate={_mes_atras(0):%Y-%m}"
    r = mundo["c"].get("/api/v2/relatorio-condominio.xlsx" + q, headers=mundo["dono"])
    assert r.status_code == 200


def test_xlsx_deixa_em_branco_o_mes_cortado(user_id):
    from api.v2 import relatorio_condominio as api
    m2, m1, m0 = _mundo(user_id)
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(api._xlsx(rel.matriz(user_id, m2, m0)))).active
    tar = next(r for r in ws.iter_rows(min_row=2) if r[1].value == "tarifas bancárias")
    assert tar[2].value is None and tar[4].value == 70  # m2 em branco, m0 (o mês corrente nunca é cortado) com número
