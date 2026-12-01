"""`GET /api/v2/me`: o que o v2 precisa saber do usuário da sessão. Sem PII e sem id."""
import logging
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from api.v2.sessao import usuario_atual
from db.affiliates import get_affiliate_by_user
from db.family_views import my_family
from db.users import is_conta_condominio
from core.services.plan_service import acesso_leitura, agents_ui_enabled, get_plan_tier, painel_chat_ia

router = APIRouter()


class FamiliaMe(BaseModel):
    papel: Literal["titular", "membro"]


class Me(BaseModel):
    plan_tier: Literal["free", "essencial", "plus", "pro"]
    agents_ui_enabled: bool  # o freio AGENTS_UI_ENABLED=0 (só a allowlist); o mesmo gate de /auth/me e de /agents
    chat_ia: bool  # o freio do chat com a IA no /painel: PAINEL_CHAT_IA_USER_IDS lista quem o vê (desligado por padrão)
    familia: FamiliaMe | None = None  # Plano Família: só o papel. Acréscimo: o app instalado não atualiza com o deploy
    afiliado: bool = False  # tem cadastro de afiliado, ativo ou desativado: mostra a área no /painel
    acesso_leitura: bool = False  # freio da tela "Acesso de visualização" (ACESSO_LEITURA_USER_IDS); sempre False para o leitor
    conta_condominio: bool = False  # conta de condomínio (`users.tipo_conta`): mostra a página Relatório no /painel. Acréscimo: o app instalado não atualiza com o deploy
    somente_leitura: bool = False  # sessão de leitor (claim `ro`): o front trata o 403 `somente_leitura` como aviso, não como sessão caída


def _familia(uid: int) -> FamiliaMe | None:
    v = my_family(uid)
    return FamiliaMe(papel="titular" if v["role"] == "owner" else "membro") if v else None


def _afiliado(uid: int) -> bool:
    """Falha aqui não derruba o /me, a entrada do painel de todo mundo: só esconde o item do menu."""
    try:
        return get_affiliate_by_user(uid) is not None
    except Exception as exc:
        logging.getLogger(__name__).warning("afiliado do /me falhou causa=%s", type(exc).__name__, extra={"user_id": uid})
        return False


@router.get("/me", response_model=Me)
def me(request: Request, uid: int = Depends(usuario_atual)) -> Me:
    # Leitor (credencial de visualização): sem papel de família nem área de afiliado do dono.
    leitor = bool(getattr(request.state, "somente_leitura", False))
    return Me(plan_tier=get_plan_tier(uid), agents_ui_enabled=agents_ui_enabled(uid),
              chat_ia=painel_chat_ia(uid), familia=None if leitor else _familia(uid),
              afiliado=False if leitor else _afiliado(uid), somente_leitura=leitor, conta_condominio=is_conta_condominio(uid),
              acesso_leitura=False if leitor else acesso_leitura(uid))
