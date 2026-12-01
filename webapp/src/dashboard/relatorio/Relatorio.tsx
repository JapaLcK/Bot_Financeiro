// Relatório gerencial do condomínio (`GET /api/v2/relatorio-condominio`): categoria x mês, como o da administradora.
// Dinheiro é texto (moneyText). A primeira coluna fica fixa e a tabela rola na horizontal; o .xlsx sai do mesmo período.
import { queryOptions, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { moneyText } from "../lib/format.js";
import { ErroApi, apiGet, mesAtual, urlDe } from "../lib/v2";
import type { RelatorioCondominio } from "../lib/api-v2.gen";

const PERIODOS = [["12", "Últimos 12 meses"], ["6", "Últimos 6 meses"], ["3", "Últimos 3 meses"], ["ano", "Este ano"], ["24", "Últimos 24 meses"]] as const;
const MES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];

// `ate` é sempre o mês corrente NO FUSO DO APP (o servidor não aceita futuro; o relógio do aparelho pode estar um mês
// à frente na virada); `de` volta N-1 meses, ou janeiro no "Este ano".
export function janela(p: string, hoje = new Date()) {
  const ate = mesAtual(hoje), [a, m] = ate.split("-").map(Number);
  return { de: p === "ano" ? `${a}-01` : mesAtual(new Date(Date.UTC(a, m - Number(p), 15))), ate };
}
const rotuloMes = (m: string) => `${MES[Number(m.slice(5)) - 1]}/${m.slice(2, 4)}`;

const relatorioQuery = (de: string, ate: string) => queryOptions({
  queryKey: ["relatorio-condominio", de, ate],
  queryFn: ({ signal }) => apiGet("/relatorio-condominio", signal, { de, ate }),
  staleTime: 0, refetchOnWindowFocus: true, networkMode: "always", gcTime: 0, // dado privado: sem tela olhando, sai do cache
  retry: (n, e) => n < 2 && e instanceof ErroApi && (e.status === 0 || e.status >= 500),
});

// `v` null ou `semDado`: mês antes do corte do plano, sem número ("—").
const Valor = ({ v, forte, semDado }: { v: string | null; forte?: boolean; semDado?: boolean }) => (
  v === null || semDado ? <td className="num rel-v faint" title="Fora do histórico do seu plano">—</td>
    : <td className={`num rel-v${forte ? " rel-forte" : ""}${v.startsWith("-") ? " warn" : ""}`}>{moneyText(v)}</td>
);

function Tabela({ d }: { d: RelatorioCondominio }) {
  const sem = (j: number) => d.indisponiveis.includes(d.meses[j]);
  return (
    <div className="rel-rolagem" role="region" tabIndex={0} aria-label="Relatório do condomínio por categoria e mês">
      <table className="rel-tabela">
        <thead>
          <tr><th scope="col">Conta</th>{d.meses.map((m) => <th scope="col" key={m} className="num">{rotuloMes(m)}</th>)}<th scope="col" className="num">Total</th></tr>
        </thead>
        {d.grupos.map((g) => (
          <tbody key={g.grupo}>
            <tr className="rel-grupo"><th scope="rowgroup">{g.rotulo}</th><td colSpan={d.meses.length + 1} /></tr>
            {g.contas.map((c, i) => (
              <tr key={`${c.categoria}#${i}`}>
                <th scope="row">{c.codigo && <span className="rel-cod num">{c.codigo}</span>}{c.categoria}</th>
                {c.valores.map((v, j) => <Valor key={j} v={v} semDado={sem(j)} />)}
                <Valor v={c.total} forte />
              </tr>
            ))}
            <tr className="rel-sub">
              <th scope="row">Subtotal {g.rotulo.toLowerCase()}</th>
              {g.subtotal.map((v, j) => <Valor key={j} v={v} forte semDado={sem(j)} />)}
              <Valor v={g.total} forte />
            </tr>
          </tbody>
        ))}
        <tfoot>
          <tr className="rel-res"><th scope="row">Resultado</th>{d.resultado.map((v, j) => <Valor key={j} v={v} forte semDado={sem(j)} />)}<Valor v={d.resultado_total} forte /></tr>
          <tr className="rel-res"><th scope="row">Saldo no fim do mês</th>{d.saldo.map((v, j) => <Valor key={j} v={v} forte semDado={sem(j)} />)}<td /></tr>
        </tfoot>
      </table>
    </div>
  );
}

export function Relatorio() {
  const [p, setP] = useState<string>("12");
  const { de, ate } = janela(p);
  const q = useQuery(relatorioQuery(de, ate));
  const xlsx = urlDe(`/relatorio-condominio.xlsx?de=${de}&ate=${ate}`);
  return (
    <section className="panel span-12 rel">
      <div className="rel-topo">
        <label className="rel-periodo">
          <span className="faint">Período</span>
          <select className="field" value={p} onChange={(e) => setP(e.target.value)}>
            {PERIODOS.map(([v, r]) => <option key={v} value={v}>{r}</option>)}
          </select>
        </label>
        <a className="btn btn-ghost" href={xlsx} download><i className="ph ph-download-simple" aria-hidden="true" />Baixar .xlsx</a>
      </div>
      {q.isPending ? <p role="status" className="faint">Carregando…</p>
        : q.isError ? (
          <div className="empty" role="alert">
            <p>Não deu para carregar o relatório.</p>
            <button type="button" className="btn btn-ghost retry" onClick={() => q.refetch()}>Tentar de novo</button>
          </div>
        ) : <>
          {q.data.motivos.includes("inicio_do_historico") && <p className="faint">Parte do período fica fora do histórico do seu plano (meses sem número aparecem com —).</p>}
          <Tabela d={q.data} />
        </>}
    </section>
  );
}
