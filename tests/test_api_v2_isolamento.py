"""B não vê o que é de A na /api/v2: o usuário vem da sessão, nunca da requisição.

A tem tier `pro`, B tem `essencial`, e a única rota (`/me`) devolve o tier — então
qualquer vazamento aparece como o tier do outro.
"""
import uuid

import pytest

from conftest import promote_to_pro
from db import ensure_user
from test_api_v2_sessao import ME, get_com_cookie, sessao


@pytest.fixture
def a_e_b(monkeypatch, user_id):
    a = user_id
    b = int(uuid.uuid4().int % 10_000_000_000)  # o autouse do conftest apaga depois
    ensure_user(b)
    promote_to_pro(a, plan="pro_max")
    promote_to_pro(b, plan="essencial")
    monkeypatch.setenv("DASHBOARD_V2_BETA_EMAILS", "")
    monkeypatch.setenv("DASHBOARD_V2_BETA_USER_IDS", f"{a},{b}")
    monkeypatch.delenv("AGENTS_UI_ENABLED", raising=False)  # o `/me` também manda o freio dos agentes
    return a, b


def test_user_id_de_a_na_query_nao_troca_o_usuario_de_b(a_e_b):
    import frontend.finance_bot_websocket_custom as dashboard
    from fastapi.testclient import TestClient

    a, b = a_e_b
    client = TestClient(dashboard.app)
    client.cookies.set(dashboard.DASHBOARD_COOKIE_NAME, sessao(b)["dashboard"])
    r = client.get(ME, params={"user_id": a, "uid": a})
    assert r.status_code == 200, r.text
    assert r.json() == {"plan_tier": "essencial", "agents_ui_enabled": True, "chat_ia": False, "familia": None, "afiliado": False, "somente_leitura": False, "acesso_leitura": False, "conta_condominio": False}


def test_bearer_de_a_com_cookie_de_b_vale_o_bearer(a_e_b):
    """Fixa o comportamento atual de `resolve_dashboard_user_id`: o Bearer vence
    o cookie. Os dois são sessões válidas; não é escalada, é precedência."""
    a, b = a_e_b
    r = get_com_cookie(sessao(b)["dashboard"], Authorization=f"Bearer {sessao(a)['access']}")
    assert r.status_code == 200, r.text
    assert r.json() == {"plan_tier": "pro", "agents_ui_enabled": True, "chat_ia": False, "familia": None, "afiliado": False, "somente_leitura": False, "acesso_leitura": False, "conta_condominio": False}


def test_aviso_de_a_nao_chega_ao_stream_de_b(a_e_b):
    """B com stream aberto (e `?user_id=A` na query) não recebe o aviso de A; A recebe
    — o controle positivo que impede o grupo de passar num stream que não entrega nada."""
    import asyncio

    import frontend.finance_bot_websocket_custom as dashboard
    from _apoio_sse import Pedido
    from api.v2 import eventos

    a, b = a_e_b

    def pedido(uid, query=""):
        cookie = {dashboard.DASHBOARD_COOKIE_NAME: sessao(uid)["dashboard"]}
        return Pedido(dashboard.app, "/api/v2/eventos", cookies=cookie, query=query)

    async def cena():
        pa = await pedido(a).abrir()
        pb = await pedido(b, f"user_id={a}&uid={a}").abrir()
        eventos.avisar(a, "open_finance")
        de_a = await pa.ler()
        try:
            de_b = await pb.ler(prazo=0.5)
        except TimeoutError:
            de_b = None
        await pa.fechar()
        await pb.fechar()
        return pa.status, pb.status, de_a, de_b

    assert asyncio.run(cena()) == (200, 200, b'data: {"recurso":"open_finance"}\n\n', None)


def test_guia_de_a_b_nao_ve_nem_altera(a_e_b):
    """A grava o guia; B (com `?user_id=A`) lê o dele, vazio, e o POST de B não toca a
    linha de A. Controle positivo: A lê o que gravou."""
    from test_api_v2_guia import feito, ler, linha, post

    a, b = a_e_b
    feito(a, "gastos.categoria")
    assert post(a, "dispensar").status_code == 200
    de_b = ler(b, user_id=a, uid=a)
    assert (de_b["estado"], [p["feito"] for p in de_b["passos"]]) == ("indisponivel", [False] * 5)
    antes = linha(a)
    assert post(b, "feito", "piggy.pergunta", user_id=a, uid=a).status_code == 200
    assert post(b, "reabrir", user_id=a, uid=a).status_code == 200
    assert linha(a) == antes
    assert list(linha(b)["feitos"]) == ["piggy.pergunta"]
    de_a = ler(a)
    assert (de_a["estado"], [p["feito"] for p in de_a["passos"]]) == ("dispensado", [False, False, True, False, False])


def test_dica_de_a_b_nao_ve_nem_altera(a_e_b):
    """A marca a dica de Assinaturas como vista; o POST de B (com `?user_id=A`) grava só na
    linha de B. Controle positivo: A lê a dica vista."""
    from test_api_v2_guia import ler, linha
    from test_api_v2_guia_dica import ID, dica

    a, b = a_e_b
    assert dica(a).status_code == 200
    antes = linha(a)
    assert dica(b, user_id=a, uid=a).status_code == 200
    assert linha(a) == antes
    assert list(linha(b)["dicas"]) == [ID]
    assert [d["id"] for d in ler(a)["dicas"] if d["vista"]] == [ID]  # só a de A, e só a que ela marcou
