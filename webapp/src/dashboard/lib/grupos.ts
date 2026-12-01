// Grupos do plano de contas da conta condomínio, na ordem de `GRUPOS_CONDOMINIO` (db/categorias_condominio.py);
// tests/test_api_v2_grupo_categoria.py compara as chaves e a ordem com o Python. Conta pessoal não tem grupo.
export const GRUPOS: ReadonlyArray<readonly [string, string]> = [
  ["receitas", "Receitas"],
  ["pessoal", "Pessoal"],
  ["funcionais", "Despesas funcionais"],
  ["manutencao", "Manutenção"],
  ["tributarias", "Tributárias"],
  ["outras", "Outras"],
];
