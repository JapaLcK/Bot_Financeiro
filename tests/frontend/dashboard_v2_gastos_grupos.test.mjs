/**
 * "Para onde vai" da conta condomínio (GastosCategorias): se alguma categoria de /api/v2/gastos tem `grupo`, a lista vira
 * blocos na ordem do plano (receitas, pessoal, funcionais, manutencao, tributarias, outras) com subtotal em centavos
 * exatos, e o que não tem grupo vai num bloco final "Sem grupo". Sem nenhum grupo (conta pessoal) não há cabeçalho.
 *
 * Rodar:  npm run test:frontend   (mudou webapp/src, rode `npm --prefix webapp run build`)
 */
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { RESPOSTAS, abrirPainel, exigeArtefatoEmDia } from "./_painel.mjs";

let browser;
before(async () => { exigeArtefatoEmDia(); browser = await chromium.launch(); });
after(() => browser?.close());

const cat = (chave, valor, grupo) => ({ ...RESPOSTAS.gastos.padrao.categorias[0], chave, nome: chave, valor, valor_ate_corte: valor, anterior_ate_corte: null, ...(grupo === undefined ? {} : { grupo }) });

async function ler(width, categorias) {
  const { ctx, page, ir, erros } = await abrirPainel(browser, { espera: "#w-categorias", width });
  const g = structuredClone(RESPOSTAS.gastos.padrao);
  g.categorias = categorias;
  await ctx.route((u) => u.pathname === "/api/v2/gastos", (r) => r.fulfill({ json: g }));
  await ir("/gastos");
  await page.locator("#w-categorias .cat").first().waitFor();
  const r = await page.evaluate(() => {
    const e = document.documentElement;
    return {
      x: e.scrollWidth <= e.clientWidth,
      // a ordem do DOM: cabeçalhos (texto) e linhas (nome da categoria)
      ordem: [...document.querySelectorAll("#w-categorias .cats > li")].map((li) => (li.classList.contains("cat-grupo") ? `# ${li.textContent}` : li.querySelector(".cat-nome").textContent)),
      transborda: [...document.querySelectorAll("#w-categorias .cat-grupo")].filter((h) => h.scrollWidth > h.clientWidth).length,
    };
  });
  await ctx.close();
  return { ...r, erros };
}

const norm = (t) => t.replace(/\s+/g, " ").replace(/ /g, " ");

for (const width of [1280, 390]) {
  test(`${width}px: com grupo, cabeçalhos na ordem do plano com subtotal exato e "Sem grupo" no fim`, async () => {
    const r = await ler(width, [
      cat("pessoal-a", "100.10", "pessoal"), cat("agua", "40.05", "funcionais"), cat("luz", "0.10", "funcionais"),
      cat("fundo", "7.00", null), cat("juros", "9.99", "outro-grupo-desconhecido"), cat("elevador", "50.00", "manutencao"),
    ]);
    assert.deepEqual(r.erros, []);
    assert.ok(r.x, "rolagem lateral");
    assert.equal(r.transborda, 0, "cabeçalho de grupo corta o texto");
    assert.deepEqual(r.ordem.map(norm), [
      "# PessoalR$ 100,10", "pessoal-a",
      "# Despesas funcionaisR$ 40,15", "agua", "luz", // 40,05 + 0,10: centavos exatos
      "# ManutençãoR$ 50,00", "elevador",
      "# Sem grupoR$ 16,99", "fundo", "juros", // sem grupo + grupo fora do plano
    ]);
  });

  test(`${width}px: controle, sem nenhum grupo (conta pessoal) a lista fica plana, sem cabeçalho`, async () => {
    const r = await ler(width, [cat("a", "10.00"), cat("b", "5.00", null)]);
    assert.deepEqual(r.erros, []);
    assert.deepEqual(r.ordem, ["a", "b"]);
  });
}
