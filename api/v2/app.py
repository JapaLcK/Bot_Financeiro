"""Sub-app da /api/v2, montado pelo monólito em `/api/v2`.

Sub-app e não `include_router` para os tratadores de erro serem os DELE (o
envelope de `erros.py`) sem tocar nos globais do monólito. Rota nova vai num
router por assunto neste pacote, incluído aqui.
"""
import psycopg
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.nativo import rendimento  # o app nativo e a v2 servem o mesmo contrato; o módulo mora onde nasceu
from api.v2 import assinaturas, bancos, caixinhas, cartoes, categorias, comparacao, contas, contas_a_pagar, erros, eventos, familia, familia_casa, familia_dados, feedback, gastos, gastos_fixos, guia, insights, investido, lancamentos, leitura, me, metas, orcamento_domestico, orcamentos_categoria, patrimonio, perfil, previsao, progresso_milhao, relatorio_condominio, renda, resumo_mes, simulador


class _AppV2(FastAPI):
    # O `sem_reraise` por fora da pilha inteira (o `ServerErrorMiddleware` é a camada
    # mais externa dela). Pelo atributo do módulo: o controle negativo o troca.
    def build_middleware_stack(self):
        return erros.sem_reraise(super().build_middleware_stack())


# Documentação desligada como no app principal. `servers` deixa o `openapi()`
# (que o contrato do PR seguinte gera) com o prefixo do mount, e não relativo.
# `responses.default` põe o envelope de erro no contrato (os tipos TS saem daí).
def criar_app(prefixo: str, *, com_eventos: bool = True) -> FastAPI:
    """Mesmos contratos e motores; cada namespace escolhe sua dependência de sessão."""
    sub = _AppV2(openapi_url=None, docs_url=None, redoc_url=None,
                 servers=[{"url": prefixo}],
                 responses={"default": {"model": erros.ErroV2, "description": "Erro no envelope"}})
    # Inclui o 404/405 do router, que é a exceção do Starlette.
    sub.add_exception_handler(StarletteHTTPException, erros.http_erro)
    sub.add_exception_handler(RequestValidationError, erros.validacao_erro)
    sub.add_exception_handler(psycopg.errors.CheckViolation, erros.valor_finito_erro)
    sub.add_exception_handler(Exception, erros.erro_interno)
    for modulo in (me, eventos, perfil, contas, assinaturas, resumo_mes, lancamentos,
                   categorias, feedback, gastos, gastos_fixos, guia, previsao, investido, metas, bancos, simulador, orcamento_domestico,
                   orcamentos_categoria, progresso_milhao, contas_a_pagar, caixinhas, patrimonio, comparacao, cartoes, renda, insights, rendimento, familia, familia_dados, familia_casa, leitura, relatorio_condominio):
        if modulo is not eventos or com_eventos:
            sub.include_router(modulo.router)
    sub.include_router(relatorio_condominio.router_arquivo)
    return sub


app = criar_app("/api/v2")
