"""O que as planilhas do PigBank têm em comum: a paleta e a proteção contra fórmula (o export de lançamentos e o
relatório do condomínio leem daqui, §0.7)."""

BRAND = "2563EB"   # azul PigBank (cabeçalho)
ZEBRA = "EFF6FF"   # azul bem claro
POS = "16A34A"     # verde = entrou
NEG = "DC2626"     # vermelho = saiu
FORMATO_BRL = '"R$" #,##0.00'


from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE  # noqa: E402


def texto_seguro(v) -> str:
    """Neutraliza formula injection em exports abertos no Excel/Sheets.

    Uma célula começando com = + - @ TAB ou CR é interpretada como fórmula;
    memos importados de banco (OFX) são texto de influência externa. Prefixa
    com apóstrofo pra forçar tratamento como texto.
    """
    # caractere de controle (ex.: \x01) derruba o openpyxl com IllegalCharacterError: sai
    s = ILLEGAL_CHARACTERS_RE.sub("", "" if v is None else str(v))
    if s[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s
