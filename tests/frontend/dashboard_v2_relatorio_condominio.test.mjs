/**
 * Relatório do condomínio no /painel (PR 4b): tabela categoria x mês com a 1ª coluna fixa e rolagem horizontal, subtotais, Resultado e Saldo,
 * seletor de período e "Baixar .xlsx". Só a conta de condomínio (`conta_condominio: true` no /me) tem o item e a tela; o leitor também.
 * A API é mock (o dado real é provado em tests/test_relatorio_condominio.py); o mock devolve os meses do `de`/`ate` pedidos.
 *
 * Controle NEGATIVO (medido): `useCondominio` sempre true → o grupo "conta pessoal" fica vermelho e o do condomínio segue verde; tirar o
 * `position: sticky` do relatorio.css → só o teste da 1ª coluna fixa.
 * Rodar: npm run test:frontend (abre o artefato commitado: mudou webapp/src, rode `npm --prefix webapp run build`).
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { abrir, navegador } from "./_guia.mjs";
import { RESPOSTAS, abrirPainel } from "./_painel.mjs";

const br = navegador();

const meses = (de, ate) => {
  const fora = [];
  let [a, m] = de.split("-").map(Number);
  const [fa, fm] = ate.split("-").map(Number);
  while (a < fa || (a === fa && m <= fm)) { fora.push(`${a}-${String(m).padStart(2, "0")}`); if (++m > 12) { m = 1; a++; } }
  return fora;
};
const linha = (n, v) => Array.from({ length: n }, (_, i) => String(v + i));
const corpo = (de, ate) => {
  const ms = meses(de, ate), n = ms.length, z = linha(n, 0).map(() => "0.00");
  const conta = (categoria, codigo, v) => ({ categoria, codigo, valores: linha(n, v).map((x) => `${x}.50`), total: `${v * n + 100}.50` });
  const grupo = (g, rotulo, contas) => ({ grupo: g, rotulo, contas, subtotal: linha(n, 1000), total: "12345.67" });
  return {
    meses: ms,
    grupos: [
      grupo("receitas", "Receitas", [conta("mensalidades", "4001", 9000), conta("receb. rateio", "4001", 300)]),
      grupo("pessoal", "Pessoal", [conta("salários", "3101", 4000), conta("fgts", "3107", 400)]),
      grupo("funcionais", "Despesas funcionais", [conta("água", "3184", 800), conta("energia elétrica", "3185", 700), conta("Oculto", null, 90)]),
      grupo("manutencao", "Manutenção", []),
      grupo("tributarias", "Tributárias", []),
      grupo("outras", "Outras", [conta("Sem categoria/Outros", null, 33)]),
    ],
    resultado: linha(n, -200).map((x) => `${x}.00`), resultado_total: "-1234.56", saldo: z.map((_, i) => `${5000 + i}.25`),
    indisponiveis: [], motivos: [],
  };
};

// `condominio`/`leitor` ajustam o /me; `reqs` guarda as consultas ao relatório (a query string).
const cenario = ({ condominio, leitor = false }, reqs) => async (ctx) => {
  await ctx.route("**/api/v2/me", (r) => r.fulfill({ json: { ...RESPOSTAS.me.pro, conta_condominio: condominio, ...(leitor ? { somente_leitura: true } : {}) } }));
  await ctx.route("**/api/v2/relatorio-condominio?*", (r) => {
    const u = new URL(r.request().url());
    reqs.push(u.search);
    return r.fulfill({ json: corpo(u.searchParams.get("de"), u.searchParams.get("ate")) });
  });
};
const ir = async (page, rota) => {
  await page.evaluate((h) => { location.hash = h; }, `#${rota}`);
  await page.waitForFunction((h) => location.hash === h, `#${rota}`);
  await page.locator("#page-title").waitFor();
};

for (const [width, height] of [[1280, 800], [390, 844]]) {
  test(`${width}: condomínio: tabela com grupos, subtotais, Resultado e Saldo, sem rolagem na página, 1ª coluna fixa na rolagem`, async () => {
    const reqs = [];
    const { ctx, page, erros } = await abrir({ width, height, rota: "/", guia: "concluido", antes: cenario({ condominio: true }, reqs) });
    await ir(page, "/relatorio");
    await page.locator(".rel-tabela").waitFor();
    assert.equal((await page.locator("#page-title").textContent()).trim(), "Relatório do condomínio");
    // pedido padrão: 12 meses até o corrente
    assert.match(reqs[0], /^\?de=\d{4}-\d{2}&ate=\d{4}-\d{2}$/);
    assert.equal(await page.locator(".rel-tabela thead th").count(), 14);
    assert.equal(await page.locator(".rel-grupo").count(), 6);
    assert.equal(await page.locator(".rel-sub").count(), 6);
    assert.equal(await page.locator(".rel-sub").first().locator("th").textContent(), "Subtotal receitas");
    assert.equal(await page.locator(".rel-res th").nth(0).textContent(), "Resultado");
    assert.equal(await page.locator(".rel-res th").nth(1).textContent(), "Saldo no fim do mês");
    assert.match(await page.locator("tbody tr").nth(1).locator("th").textContent(), /4001.*mensalidades/);
    assert.match(await page.locator("tbody tr").nth(1).locator("td").first().textContent(), /^R\$ 9\.000,50$/);
    assert.equal(await page.locator(".rel-res").first().locator("td.warn").count(), 13); // resultado negativo em tom de aviso
    // a página nunca rola na horizontal: quem rola é a tabela
    const m = await page.evaluate(() => {
      const r = document.querySelector(".rel-rolagem");
      return { pagina: document.documentElement.scrollWidth <= document.documentElement.clientWidth, rola: r.scrollWidth > r.clientWidth, cabe: r.getBoundingClientRect().right <= innerWidth };
    });
    assert.equal(m.pagina, true);
    assert.equal(m.cabe, true);
    assert.equal(m.rola, true, "12 meses não cabem sem rolagem horizontal");
    // 1ª coluna fixa: depois de rolar a tabela, a célula da conta segue encostada na borda esquerda da região
    const pos = async () => page.evaluate(() => {
      const r = document.querySelector(".rel-rolagem"), th = document.querySelector(".rel-tabela tbody tr:nth-child(2) th");
      r.scrollLeft = r.scrollWidth;
      return { rolou: r.scrollLeft, dx: Math.round(th.getBoundingClientRect().left - r.getBoundingClientRect().left) };
    });
    await page.screenshot({ path: `${process.env.CAPTURAS ?? "/tmp"}/relatorio-${width}-inicio.png` });
    const p = await pos();
    assert.ok(p.rolou > 100, `a tabela rolou ${p.rolou}px`);
    assert.ok(Math.abs(p.dx) <= 1, `a 1ª coluna ficou a ${p.dx}px da borda`);
    assert.deepEqual(erros, []);
    await page.screenshot({ path: `${process.env.CAPTURAS ?? "/tmp"}/relatorio-${width}-rolado.png` });
    await ctx.close();
  });

  test(`${width}: condomínio: período muda a consulta e o .xlsx leva o mesmo período`, async () => {
    const reqs = [];
    const { ctx, page } = await abrir({ width, height, rota: "/", antes: cenario({ condominio: true }, reqs) });
    await ir(page, "/relatorio");
    await page.locator(".rel-tabela").waitFor();
    await page.locator(".rel select").selectOption("3");
    await page.waitForFunction(() => document.querySelectorAll(".rel-tabela thead th").length === 5);
    const q = new URLSearchParams(reqs.at(-1));
    assert.equal(meses(q.get("de"), q.get("ate")).length, 3);
    const href = new URL(await page.locator("a:has-text('Baixar .xlsx')").getAttribute("href"), "http://x");
    assert.equal(href.pathname, "/api/v2/relatorio-condominio.xlsx");
    assert.equal(href.searchParams.get("de"), q.get("de"));
    assert.equal(href.searchParams.get("ate"), q.get("ate"));
    await ctx.close();
  });

  test(`${width}: condomínio: o item está no menu`, async () => {
    const { ctx, page } = await abrir({ width, height, rota: "/", guia: "concluido", antes: cenario({ condominio: true }, []) });
    if (width < 800) await page.locator('.tabbar button[data-guia="nav.menu"]').click(); // no celular a lista inteira é o Menu
    await page.locator('.rail a[href="#/relatorio"], .menu-telas a[href="#/relatorio"]').filter({ visible: true }).first().waitFor();
    await ctx.close();
  });

  test(`${width}: conta pessoal: sem item no menu, a URL direta só explica e nada é pedido ao relatório`, async () => {
    const reqs = [];
    const { ctx, page } = await abrir({ width, height, rota: "/", antes: cenario({ condominio: false }, reqs) });
    assert.equal(await page.locator('a[href="#/relatorio"]').count(), 0);
    await ir(page, "/relatorio");
    assert.match(await page.locator(".page-lede").textContent(), /conta de condomínio/);
    assert.equal(await page.locator(".rel-tabela").count(), 0);
    assert.deepEqual(reqs, []);
    await ctx.close();
  });

  test(`${width}: leitor de condomínio também vê o relatório`, async () => {
    const { ctx, page } = await abrir({ width, height, rota: "/", antes: cenario({ condominio: true, leitor: true }, []) });
    await ir(page, "/relatorio");
    await page.locator(".rel-tabela").waitFor();
    assert.match(await page.locator(".rel-tabela").textContent(), /Oculto/);
    await ctx.close();
  });
}

// Virada do mês: 2026-12-01T01:00Z é 30/11 22h em SP (o servidor ainda está em novembro) e 1/12 num aparelho em UTC.
// Pedir `ate=2026-12` leva 422 ("ate no futuro"): o `ate` tem de sair no mês de SP, não no relógio do aparelho.
// Controle NEGATIVO (medido): `janela` com `new Date().getMonth()` no lugar de `mesAtual` → `ate=2026-12` e este teste fica vermelho.
test("virada do mês: aparelho em UTC já em dezembro, o app em novembro: `ate` é o mês do app", async () => {
  const reqs = [];
  const { ctx, ir } = await abrirPainel(br(), { width: 1280, espera: ".rel-tabela", agora: "2026-12-01T01:00:00Z", tz: "UTC", relogio: "instalado" });
  await cenario({ condominio: true }, reqs)(ctx);
  await ir("/relatorio");
  assert.equal(reqs.length > 0, true);
  assert.equal(new URLSearchParams(reqs[0]).get("ate"), "2026-11");
  assert.equal(new URLSearchParams(reqs[0]).get("de"), "2025-12");
  await ctx.close();
});

// Mês antes do corte do plano: sem número ("—") em toda linha, subtotal, resultado e saldo; o aviso do corte aparece.
// Controle NEGATIVO (medido): ignorar `indisponiveis` em `Tabela` → o contagem de "—" fica 0 e o teste fica vermelho.
test("mês antes do corte do plano sai com —, e o mês seguinte segue com número", async () => {
  const { ctx, page, ir } = await abrirPainel(br(), { width: 1280, espera: ".rel-tabela", agora: "2026-10-02T15:00:00Z", relogio: "instalado" });
  await ctx.route("**/api/v2/relatorio-condominio?*", (r) => {
    const u = new URL(r.request().url());
    const d = corpo(u.searchParams.get("de"), u.searchParams.get("ate"));
    return r.fulfill({ json: { ...d, indisponiveis: [d.meses[0]], motivos: ["inicio_do_historico"], saldo: d.saldo.map((v, i) => (i ? v : null)) } });
  });
  await ctx.route("**/api/v2/me", (r) => r.fulfill({ json: { ...RESPOSTAS.me.pro, conta_condominio: true } }));
  await ir("/relatorio");
  const primeira = page.locator(".rel-tabela td.rel-v:nth-child(2)"), segunda = page.locator(".rel-tabela td.rel-v:nth-child(3)");
  const n = await primeira.count();
  assert.ok(n > 10, `${n} linhas com a 1ª coluna de meses`);
  assert.equal(await primeira.filter({ hasText: /^—$/ }).count(), n);
  assert.equal(await segunda.filter({ hasText: "—" }).count(), 0);
  assert.match(await page.locator(".rel").textContent(), /fora do histórico do seu plano/);
  await ctx.close();
});
