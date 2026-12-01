"""`GET /api/v2/relatorio-condominio?de=AAAA-MM&ate=AAAA-MM`: o relatório gerencial do condomínio, matriz
categoria x mês (`db/relatorio_condominio.py`), e `.xlsx` com o mesmo parâmetro e os mesmos números.

Só conta de condomínio (outra = 404 `not_found`). Sem `de`/`ate`: os últimos 12 meses até o corrente; `ate` no
futuro, `de` depois de `ate` ou janela de mais de 60 meses = 422. Dinheiro `Decimal` sai como texto. O rótulo da
linha é o nome da categoria: para o leitor, categoria renomeada ou própria sai "Oculto" (`rotulos_de_categoria`).
"""
import io
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel

from api.v2.resumo_mes import PADRAO_MES, mes_pedido
from api.v2.sessao import usuario_atual
from core.services.leitura_mascara import rotulos_de_categoria
from core.services.xlsx_estilo import BRAND, FORMATO_BRL, NEG, POS, ZEBRA, texto_seguro
from db import relatorio_condominio as rel
from db.users import is_conta_condominio

router = APIRouter()
router_arquivo = APIRouter(include_in_schema=False)  # arquivo, não JSON: fora do contrato TS
JANELA_MAX = 60
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ContaRelatorio(BaseModel):
    categoria: str
    codigo: str | None
    valores: list[Decimal]
    total: Decimal


class GrupoRelatorio(BaseModel):
    grupo: str
    rotulo: str
    contas: list[ContaRelatorio]
    subtotal: list[Decimal]
    total: Decimal


class RelatorioCondominio(BaseModel):
    meses: list[str]
    grupos: list[GrupoRelatorio]
    resultado: list[Decimal]
    resultado_total: Decimal
    saldo: list[Decimal | None]
    indisponiveis: list[str]  # meses inteiros antes do corte do plano: a tela e o .xlsx mostram "—"
    motivos: list[Literal["inicio_do_historico"]]


class Arquivo(BaseModel):  # só para o portão de `response_model`; a resposta é o arquivo, que não passa por ele
    pass


def _janela(de: str | None, ate: str | None) -> tuple[date, date]:
    a, m, _ = mes_pedido(ate)
    fim = date(a, m, 1)
    ini = date(int(de[:4]), int(de[5:]), 1) if de else date(a - (m < 12), (m % 12) + 1, 1)  # 12 meses terminando em `fim`
    n = (fim.year - ini.year) * 12 + fim.month - ini.month + 1
    if n < 1 or n > JANELA_MAX:
        raise RequestValidationError([{"loc": ("query", "de"), "msg": f"Período de 1 a {JANELA_MAX} meses.",
                                       "type": "value_error"}])
    return ini, fim


def _montar(uid: int, request: Request, de: str | None, ate: str | None) -> dict:
    if not is_conta_condominio(uid):
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    dados = rel.matriz(uid, *_janela(de, ate))
    rot = rotulos_de_categoria(uid, request, [c["categoria"] for g in dados["grupos"] for c in g["contas"]
                                              if c["categoria"] != rel.SEM_CATEGORIA])
    for g in dados["grupos"]:
        for c in g["contas"]:
            c["categoria"] = rot.get(c["categoria"], c["categoria"])
    return dados


@router.get("/relatorio-condominio", response_model=RelatorioCondominio)
def relatorio(request: Request, de: str | None = Query(None, pattern=PADRAO_MES),
              ate: str | None = Query(None, pattern=PADRAO_MES), uid: int = Depends(usuario_atual)) -> RelatorioCondominio:
    return RelatorioCondominio(**_montar(uid, request, de, ate))


def _xlsx(d: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Relatório"
    meses = [f"{m[5:]}/{m[:4]}" for m in d["meses"]]
    ws.append(["Código", "Conta", *meses, "Total"])
    for c in ws[1]:
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=BRAND), Alignment(horizontal="center")

    def linha(cod, nome, valores, total, negrito=False, cor=None, fundo=None):
        ws.append([cod, texto_seguro(nome), *[None if m in d["indisponiveis"] or v is None else float(v)
                                              for m, v in zip(d["meses"], valores)], None if total is None else float(total)])
        for c in ws[ws.max_row]:
            if negrito or cor:
                c.font = Font(bold=negrito, color=cor)
            if fundo:
                c.fill = PatternFill("solid", fgColor=fundo)
            if c.column > 2:
                c.number_format = FORMATO_BRL

    for g in d["grupos"]:
        ws.append([None, g["rotulo"]])
        ws.cell(row=ws.max_row, column=2).font = Font(bold=True, color=BRAND)
        for c in g["contas"]:
            linha(c["codigo"], c["categoria"], c["valores"], c["total"])
        linha(None, f"Subtotal {g['rotulo']}", g["subtotal"], g["total"], negrito=True, fundo=ZEBRA)
    linha(None, "Resultado (receitas - despesas)", d["resultado"], d["resultado_total"], negrito=True,
          cor=POS if d["resultado_total"] >= 0 else NEG)
    linha(None, "Saldo ao fim do mês", d["saldo"], d["saldo"][-1], negrito=True)  # o último mês nunca é cortado
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 10, 34
    for i in range(3, len(meses) + 4):
        ws.column_dimensions[get_column_letter(i)].width = 16
    ws.freeze_panes = "C2"
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


@router_arquivo.get("/relatorio-condominio.xlsx", response_model=Arquivo)
def relatorio_xlsx(request: Request, de: str | None = Query(None, pattern=PADRAO_MES),
                   ate: str | None = Query(None, pattern=PADRAO_MES), uid: int = Depends(usuario_atual)) -> Response:
    d = _montar(uid, request, de, ate)
    nome = f"relatorio-condominio-{d['meses'][0]}_{d['meses'][-1]}.xlsx"
    return Response(_xlsx(d), media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{nome}"'})
