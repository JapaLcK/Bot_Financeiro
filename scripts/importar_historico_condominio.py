#!/usr/bin/env python3
"""Importa o histórico mensal do relatório gerencial da administradora numa conta de condomínio.

Padrão é seco: imprime mapeamento, divergências, abertura deduzida e nº de lançamentos, sem gravar.
`--aplicar` grava numa transação só e desfaz se o saldo final não bater. Idempotente (rodar 2x não duplica).
O saldo da conta antes do import tem de ser a abertura deduzida (a abertura não é lançamento).

Uso:
    .venv/bin/python -m scripts.importar_historico_condominio --user-id 123 --arquivo relatorio.xlsx
    ... [--saldo-final 32235.01] [--aplicar] [--forcar]
"""
from __future__ import annotations

import argparse
from decimal import Decimal

import db
from core.services import importar_historico_condominio as imp


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--user-id", type=int, required=True)
    ap.add_argument("--arquivo", required=True)
    ap.add_argument("--saldo-final", type=Decimal, help="padrão: o 'SALDO BANCARIO' da última coluna da planilha")
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--forcar", action="store_true", help="importa mesmo com lançamento real no período")
    a = ap.parse_args(argv)
    if not db.user_exists(a.user_id):
        ap.error(f"user {a.user_id} não existe")
    try:
        pl = imp.ler_planilha(a.arquivo)
        erros = imp.validar(pl)
        for e in erros:
            print("DIVERGENCIA:", e)
        linhas = imp.mapear_contas(a.user_id, pl["linhas"])
        for l in linhas:
            print(f"  {l['codigo']} {l['nome']} -> {l['categoria']}")
        itens = imp.planejar(linhas)
        saldo_final = a.saldo_final if a.saldo_final is not None else (pl["saldos"] or {}).get("saldo")
        if saldo_final is None:
            raise imp.ImportacaoErro(["sem saldo final: passe --saldo-final"])
        abertura = saldo_final - imp.saldo_liquido(itens)
        print(f"{len(linhas)} contas, {len(itens)} lançamentos, líquido {imp.saldo_liquido(itens)}")
        print(f"saldo final {saldo_final}; abertura deduzida {abertura}; saldo atual da conta {db.get_balance(a.user_id)}")
        for av in imp.avisos(a.user_id, itens):
            print("AVISO:", av)
        if erros:
            raise imp.ImportacaoErro(["planilha com divergência: nada gravado"])
        if a.aplicar:
            print(imp.aplicar(a.user_id, itens, saldo_final, forcar=a.forcar))
        else:
            print("modo seco: nada gravado (use --aplicar)")
    except imp.ImportacaoErro as exc:
        for p in exc.problemas:
            print("ERRO:", p)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
