"""PR 3c: `grupo` (conta condomínio) em `GET /api/v2/categorias` e em `categorias[]` de `GET /api/v2/gastos`.
Fonte: `user_categories.grupo` da linha do catálogo, sempre `WHERE user_id`. Conta pessoal = null.
Controle negativo: tirar `grupo` do `CAT_META_SQL` (db/connection.py) deixa o arquivo vermelho."""
from __future__ import annotations

import db
from conftest import usuario_pagante
from db.categories import ensure_user_categories_seeded
from tests.test_api_v2_gastos import _l
from tests.test_api_v2_lancamentos import pede
from tests.test_api_v2_resumo_mes import libera  # noqa: F401 (fixture)
from tests.test_resumo_mes_regra import INICIO

M = f"{INICIO:%Y-%m}"
DIA = INICIO.replace(day=5)


def _grupo(uid, nome, grupo):
    ensure_user_categories_seeded(uid)
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute("update user_categories set grupo = %s where user_id = %s and name = %s", (grupo, uid, nome))
        assert cur.rowcount == 1
        conn.commit()


def test_grupo_nas_duas_rotas_pessoal_null_e_sem_vazar_entre_usuarios(libera):
    a, b = usuario_pagante(), usuario_pagante()
    _grupo(a, "mercado", "funcionais")
    ensure_user_categories_seeded(b)  # b: mesma categoria, sem grupo
    for u in (a, b):
        _l(u, 30, DIA, categoria="mercado", hora=10)
    libera(a, b)

    def por_chave(uid):
        cats = {c["chave"]: c for c in pede(uid, "/api/v2/categorias").json()["categorias"]}
        gastos = {c["chave"]: c for c in pede(uid, "/api/v2/gastos", mes=M).json()["categorias"]}
        return cats, gastos

    cats_a, gastos_a = por_chave(a)
    assert cats_a["mercado"]["grupo"] == gastos_a["mercado"]["grupo"] == "funcionais"
    assert cats_a["lazer"]["grupo"] is None  # as outras do catálogo pessoal seguem sem grupo
    cats_b, gastos_b = por_chave(b)
    assert cats_b["mercado"]["grupo"] is None and gastos_b["mercado"]["grupo"] is None  # o grupo de a não vaza
    assert all(c["grupo"] is None for c in cats_b.values())


def test_grupos_do_painel_seguem_o_plano_do_python():
    """§0.7: `lib/grupos.ts` (chaves e ordem) é a cópia do `GRUPOS_CONDOMINIO`; os rótulos moram só lá."""
    import re
    from pathlib import Path

    from db.categorias_condominio import GRUPOS_CONDOMINIO

    ts = Path("webapp/src/dashboard/lib/grupos.ts").read_text(encoding="utf-8")
    pares = re.findall(r'\["(\w+)", "([^"]+)"\]', ts)
    assert tuple(c for c, _ in pares) == GRUPOS_CONDOMINIO
    assert [r for _, r in pares] == ["Receitas", "Pessoal", "Despesas funcionais", "Manutenção", "Tributárias", "Outras"]
